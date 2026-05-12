import logging
import re
from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("")
def get_catalog(user: dict = Depends(get_current_user)):
    """Return a grouped catalog of documents by standard category."""
    conn = get_connection()
    rows = conn.execute(
        text("""
            SELECT d.id, d.title, d.code, d.status, d.page_count,
                   (SELECT COUNT(*) FROM clauses WHERE doc_id = d.id) as clause_count
            FROM documents d
            WHERE d.status = 'done'
            ORDER BY d.code, d.title
        """)
    ).fetchall()
    conn.close()

    # Group by prefix (e.g., GB, GB/T, CH, CJJ)
    groups = {}
    for row in rows:
        code = row.code or ""
        # Extract prefix: everything before the first space or number
        prefix = ""
        if "/" in code:
            prefix = code.split("/")[0] + "/T"
        else:
            m = re.match(r"^([A-Z]+)", code)
            if m:
                prefix = m.group(1)
        if not prefix:
            prefix = "其他"

        if prefix not in groups:
            groups[prefix] = {"prefix": prefix, "documents": []}
        groups[prefix]["documents"].append({
            "id": row.id,
            "title": row.title,
            "code": row.code,
            "page_count": row.page_count,
            "clause_count": row.clause_count
        })

    return {
        "groups": sorted(groups.values(), key=lambda g: g["prefix"]),
        "total": len(rows)
    }
