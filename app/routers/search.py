from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, AssetInfo
from app.services.document_indexer import DocumentIndexer

router = APIRouter(prefix="/api/search", tags=["search"])
indexer = DocumentIndexer()


def _fetch_assets(conn, doc_id: int, clause_number: str) -> list:
    """从 MySQL 查关联图表。"""
    # 简化：根据 clause_number 模糊匹配 local_id
    rows = conn.execute(
        text("""
            SELECT asset_type, local_id, caption, content
            FROM standard_assets
            WHERE doc_id = :doc_id
              AND (local_id LIKE :pattern OR caption LIKE :pattern)
        """),
        {"doc_id": doc_id, "pattern": f"%{clause_number}%"}
    ).fetchall()
    return [
        AssetInfo(type=r.asset_type, local_id=r.local_id, caption=r.caption, content=r.content)
        for r in rows
    ]


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    # QMD 混合搜索
    results = indexer.search(req.query, top_k=req.top_k, rerank=True)

    conn = get_connection()
    try:
        items = []
        for r in results:
            doc_code = r.metadata.get("code", r.document_id)
            # 查文档信息
            row = conn.execute(
                text("SELECT id, title FROM documents WHERE code_normalized = :code LIMIT 1"),
                {"code": doc_code}
            ).fetchone()

            doc_id = row.id if row else 0
            doc_title = row.title if row else r.document_id

            # 提取条款号
            clause_number = _extract_clause_number(r.text)

            # 查关联图表
            assets = _fetch_assets(conn, doc_id, clause_number) if doc_id else []

            items.append(SearchResultItem(
                doc_code=doc_code,
                doc_title=doc_title,
                clause_number=clause_number,
                content=r.text[:2000],
                score=round(r.score, 4),
                assets=assets,
            ))

        return SearchResponse(query=req.query, results=items, total=len(items))
    finally:
        conn.close()


def _extract_clause_number(text: str) -> str:
    import re
    match = re.search(r"^(?:#+\s+)?([\d.]+)", text.strip())
    return match.group(1) if match else ""
