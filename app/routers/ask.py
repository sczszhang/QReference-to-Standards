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
    if req.use_rag and req.doc_id:
        # RAG mode: fetch clause markdown fragments from document content_md
        conn = get_connection()
        try:
            doc = conn.execute(
                text("SELECT content_md FROM documents WHERE id = :id"),
                {"id": req.doc_id}
            ).fetchone()

            if doc and doc.content_md:
                if req.clause_ids:
                    placeholders = ", ".join(f":cid_{i}" for i in range(len(req.clause_ids)))
                    params = {f"cid_{i}": cid for i, cid in enumerate(req.clause_ids)}
                    clause_rows = conn.execute(
                        text(f"""SELECT clause_number, md_offset, md_length, content
                                FROM clauses WHERE id IN ({placeholders})"""),
                        params
                    ).fetchall()

                    fragments = []
                    for cr in clause_rows:
                        if cr.md_offset is not None and cr.md_length and doc.content_md:
                            fragment = doc.content_md[cr.md_offset:cr.md_offset + cr.md_length]
                        else:
                            fragment = cr.content or ""
                        fragments.append(fragment)

                    clause_texts = [
                        f"第{cr.clause_number}条\n{frag}"
                        for cr, frag in zip(clause_rows, fragments)
                    ]
                else:
                    clause_texts = [doc.content_md]
            else:
                clause_texts = ["（文档无 Markdown 内容）"]
        finally:
            conn.close()
    else:
        # Legacy mode: fetch clause content by IDs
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
