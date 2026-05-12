from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, DocumentInfo, FigureResponse
from app.services.vector_service import search_similar

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    results = search_similar(req.query, top_k=req.top_k, doc_id=req.doc_id)

    # Batch fetch figures for all unique (doc_id, page_number) pairs
    conn = get_connection()
    try:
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
    finally:
        conn.close()

    items = []
    for r in results:
        key = (r.doc_id, r.page_number)
        items.append(SearchResultItem(
            clause_id=r.clause_id,
            doc_id=r.doc_id,
            clause_number=r.clause_number,
            content=r.content,
            page_number=r.page_number,
            document=DocumentInfo(title=r.document_title, code=r.document_code),
            score=r.score,
            figures=fig_map.get(key, [])
        ))

    return SearchResponse(query=req.query, results=items, total=len(items))
