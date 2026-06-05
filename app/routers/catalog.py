import logging
from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("")
def get_catalog(user: dict = Depends(get_current_user)):
    """Return a grouped catalog of documents by doc_type category."""
    conn = get_connection()
    rows = conn.execute(
        text("""
            SELECT d.id, d.title, d.code, d.doc_type, d.page_count,
                   (SELECT COUNT(*) FROM clauses WHERE doc_id = d.id) as clause_count
            FROM documents d
            WHERE d.status = 'done'
            ORDER BY d.doc_type, d.code, d.title
        """)
    ).fetchall()
    conn.close()

    # Group by doc_type
    group_order = ["规范", "法律法规", "规章制度", "收费标准", "范文"]
    groups = {}
    for row in rows:
        dt = row.doc_type or "其他"
        if dt not in groups:
            groups[dt] = {"prefix": dt, "documents": []}
        groups[dt]["documents"].append({
            "id": row.id,
            "title": row.title,
            "code": row.code,
            "page_count": row.page_count,
            "clause_count": row.clause_count
        })

    # Sort groups: known types in defined order, unknown types at the end
    def sort_key(g):
        try:
            return (0, group_order.index(g["prefix"]))
        except ValueError:
            return (1, g["prefix"])

    return {
        "groups": sorted(groups.values(), key=sort_key),
        "total": len(rows)
    }
