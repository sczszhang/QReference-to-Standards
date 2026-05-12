from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, DocumentInfo, FigureResponse, HighlightInfo
from app.models import SearchResult
from app.services.intent_service import classify, IntentType, extract_search_text
from app.services.typesense_service import search as typesense_search
from app.services.vector_service import search_similar

router = APIRouter(prefix="/api/search", tags=["search"])


def _fetch_figures(conn, results: list) -> dict:
    """Batch fetch figures for all unique (doc_id, page_number) pairs."""
    pairs = {(r.doc_id, r.page_number) for r in results if r.page_number}
    fig_map = {}
    if pairs:
        conditions = []
        params = {}
        for i, (did, pg) in enumerate(pairs):
            conditions.append(f"(doc_id = :doc_{i} AND page_number = :page_{i})")
            params[f"doc_{i}"] = did
            params[f"page_{i}"] = pg
        fig_rows = conn.execute(
            text(f"SELECT id, doc_id, page_number, caption, figure_type FROM figures WHERE {' OR '.join(conditions)}"),
            params
        ).fetchall()
        for f in fig_rows:
            key = (f.doc_id, f.page_number)
            fig_map.setdefault(key, []).append(
                FigureResponse(id=f.id, doc_id=f.doc_id, page_number=f.page_number,
                               caption=f.caption, figure_type=f.figure_type)
            )
    return fig_map


def _build_search_result(row) -> SearchResult:
    """Build a SearchResult from a MySQL row."""
    return SearchResult(
        clause_id=row.id,
        doc_id=row.doc_id,
        clause_number=row.clause_number,
        content=row.content,
        page_number=row.page_number,
        document_title=row.doc_title,
        document_code=row.doc_code,
        score=1.0,
    )


def _to_response_items(results: list, req, fig_map: dict, highlights: dict = None) -> list:
    """Convert search results to response items."""
    items = []
    for r in results:
        key = (r.doc_id, r.page_number)
        highlight_info = None
        if highlights:
            h = highlights.get(r.clause_id, {})
            if h.get("snippet"):
                highlight_info = HighlightInfo(
                    snippet=h["snippet"],
                    standard_number=h.get("standard_number"),
                    clause_number=h.get("clause_number"),
                )
        items.append(SearchResultItem(
            clause_id=r.clause_id,
            doc_id=r.doc_id,
            clause_number=r.clause_number,
            content=r.content,
            page_number=r.page_number,
            document=DocumentInfo(title=r.document_title, code=r.document_code),
            score=r.score,
            figures=fig_map.get(key, []),
            highlight=highlight_info,
        ))
    return items


def _code_query(code: str) -> SearchResponse:
    """Handle CODE_QUERY: look up document by standard code."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, title, code FROM documents WHERE code = :code LIMIT 1"),
            {"code": code}
        ).fetchone()
        if not row:
            return SearchResponse(query=code, results=[], total=0)
        return SearchResponse(query=code, results=[
            SearchResultItem(
                clause_id=0, doc_id=row.id,
                content=f"规范 {row.code} {row.title}",
                document=DocumentInfo(title=row.title, code=row.code),
                score=1.0,
            )
        ], total=1)
    finally:
        conn.close()


def _clause_query(clause_number: str) -> SearchResponse:
    """Handle CLAUSE_QUERY: look up clause by number."""
    conn = get_connection()
    try:
        rows = conn.execute(
            text("""SELECT c.id, c.doc_id, c.clause_number, c.content, c.page_number,
                           d.title AS doc_title, d.code AS doc_code
                    FROM clauses c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.clause_number = :num
                    LIMIT 20"""),
            {"num": clause_number}
        ).fetchall()
        if not rows:
            return SearchResponse(query=clause_number, results=[], total=0)
        results = [_build_search_result(r) for r in rows]
        fig_map = _fetch_figures(conn, results)
        items = _to_response_items(results, clause_number, fig_map)
        return SearchResponse(query=clause_number, results=items, total=len(items))
    finally:
        conn.close()


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    intent = classify(req.query)

    # ── Direct lookups ──
    if intent.type == IntentType.CODE_QUERY:
        return _code_query(intent.standard_code)

    if intent.type == IntentType.CLAUSE_QUERY:
        return _clause_query(intent.clause_number)

    # ── Typesense search ──
    resolved_doc_id = req.doc_id
    search_query = req.query

    if intent.type == IntentType.FILTERED_SEARCH:
        # Look up doc_id from standard code, strip code from query
        conn = get_connection()
        try:
            row = conn.execute(
                text("SELECT id FROM documents WHERE code LIKE :code LIMIT 1"),
                {"code": f"%{intent.standard_code}%"}
            ).fetchone()
            if row:
                resolved_doc_id = row.id
        finally:
            conn.close()
        search_query = extract_search_text(req.query, intent.standard_code)

    # Try Typesense, fall back to MySQL vector search
    ts_results = typesense_search(search_query, top_k=req.top_k, doc_id=resolved_doc_id)

    if ts_results is not None:
        # RichSearchResult includes highlight data — extract it
        results = ts_results
        highlights = {}
        for r in results:
            if r.highlight_snippet:
                highlights[r.clause_id] = {
                    "snippet": r.highlight_snippet,
                    "standard_number": r.highlight_standard,
                    "clause_number": r.highlight_clause,
                }
    else:
        results = search_similar(search_query, top_k=req.top_k, doc_id=resolved_doc_id)
        highlights = {}

    conn = get_connection()
    try:
        fig_map = _fetch_figures(conn, results)
    finally:
        conn.close()

    items = _to_response_items(results, req, fig_map, highlights)
    return SearchResponse(query=req.query, results=items, total=len(items))
