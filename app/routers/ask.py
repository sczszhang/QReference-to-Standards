from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from app.routers.dependencies import get_current_user
from app.schemas.schemas import AskRequest
from app.database import get_connection
from app.services.llm_service import stream_summary

router = APIRouter(prefix="/api/ask", tags=["ask"])


@router.post("")
async def ask(req: AskRequest, user: dict = Depends(get_current_user)):
    conn = get_connection()
    placeholders = ", ".join(f":cid_{i}" for i in range(len(req.clause_ids)))
    params = {f"cid_{i}": cid for i, cid in enumerate(req.clause_ids)}
    rows = conn.execute(
        text(f"""SELECT c.clause_number, c.content, d.title as doc_title, d.code as doc_code
            FROM clauses c
            JOIN documents d ON c.doc_id = d.id
            WHERE c.id IN ({placeholders})"""),
        params
    ).fetchall()
    conn.close()

    clause_texts = []
    for row in rows:
        source = f"{row.doc_title}"
        if row.doc_code:
            source += f" ({row.doc_code})"
        if row.clause_number:
            source += f" 第{row.clause_number}条"
        clause_texts.append(f"{source}\n{row.content}")

    return StreamingResponse(
        stream_summary(req.query, clause_texts),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )
