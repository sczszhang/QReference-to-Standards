import json
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user, require_admin
from app.schemas.schemas import (
    FeedbackSubmit, FeedbackResponse, FeedbackListResponse, FeedbackUpdate
)
from app.services.vector_service import update_clause_vector

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/feedback", tags=["feedback"])


def _feedback_from_row(row) -> FeedbackResponse:
    return FeedbackResponse(
        id=row.id,
        clause_id=row.clause_id,
        doc_id=row.doc_id,
        page_number=row.page_number,
        bbox_json=row.bbox_json,
        description=row.description,
        correction=row.correction,
        status=row.status,
        username=row.username,
        clause_content=getattr(row, "clause_content", None),
        created_at=str(row.created_at) if row.created_at else ""
    )


@router.post("", response_model=dict)
def submit_feedback(req: FeedbackSubmit, user: dict = Depends(get_current_user)):
    """User submits error feedback."""
    conn = get_connection()
    try:
        user_row = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": user["username"]}
        ).fetchone()
        if not user_row:
            raise HTTPException(status_code=401, detail="User not found")

        conn.execute(
            text("""INSERT INTO feedbacks
                (clause_id, doc_id, page_number, bbox_json, description, correction, user_id)
                VALUES (:clause_id, :doc_id, :page_number, :bbox_json, :description, :correction, :user_id)"""),
            {
                "clause_id": req.clause_id,
                "doc_id": req.doc_id,
                "page_number": req.page_number,
                "bbox_json": json.dumps(req.bboxes) if req.bboxes else None,
                "description": req.description,
                "correction": req.correction,
                "user_id": user_row.id
            }
        )
        conn.commit()
    finally:
        conn.close()
    return {"message": "感谢您的反馈，我们会尽快处理"}


@router.get("", response_model=FeedbackListResponse)
def list_feedback(status: str = None, user: dict = Depends(require_admin)):
    """Admin lists all feedback, optionally filtered by status."""
    conn = get_connection()
    try:
        if status:
            rows = conn.execute(
                text("""SELECT f.*, u.username, c.content AS clause_content FROM feedbacks f
                    LEFT JOIN users u ON f.user_id = u.id
                    LEFT JOIN clauses c ON f.clause_id = c.id
                    WHERE f.status = :status ORDER BY f.created_at DESC"""),
                {"status": status}
            ).fetchall()
        else:
            rows = conn.execute(
                text("""SELECT f.*, u.username, c.content AS clause_content FROM feedbacks f
                    LEFT JOIN users u ON f.user_id = u.id
                    LEFT JOIN clauses c ON f.clause_id = c.id
                    ORDER BY f.created_at DESC""")
            ).fetchall()
    finally:
        conn.close()

    return FeedbackListResponse(
        feedbacks=[_feedback_from_row(r) for r in rows],
        total=len(rows)
    )


@router.get("/{feedback_id}", response_model=FeedbackResponse)
def get_feedback(feedback_id: int, user: dict = Depends(require_admin)):
    """Admin gets feedback detail."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("""SELECT f.*, u.username, c.content AS clause_content FROM feedbacks f
                LEFT JOIN users u ON f.user_id = u.id
                LEFT JOIN clauses c ON f.clause_id = c.id
                WHERE f.id = :id"""),
            {"id": feedback_id}
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Feedback not found")
    return _feedback_from_row(row)


@router.put("/{feedback_id}")
def update_feedback(feedback_id: int, req: FeedbackUpdate, admin: dict = Depends(require_admin)):
    """Admin updates feedback status and optionally edits clause content."""
    conn = get_connection()
    try:
        feedback = conn.execute(
            text("SELECT * FROM feedbacks WHERE id = :id"),
            {"id": feedback_id}
        ).fetchone()
        if not feedback:
            raise HTTPException(status_code=404, detail="Feedback not found")

        admin_row = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": admin["username"]}
        ).fetchone()

        updates = {"status": req.status, "admin_id": admin_row.id if admin_row else None, "id": feedback_id}

        if req.status in ("completed", "rejected"):
            updates["processed_at"] = datetime.now()

        if req.admin_note is not None:
            updates["admin_note"] = req.admin_note

        set_clauses = []
        for field in ("status", "admin_id", "admin_note", "processed_at"):
            if field in updates:
                set_clauses.append(f"{field} = :{field}")

        if set_clauses:
            conn.execute(
                text(f"UPDATE feedbacks SET {', '.join(set_clauses)} WHERE id = :id"),
                updates
            )

        conn.commit()

    finally:
        conn.close()

    if req.corrected_content and req.status == "completed":
        update_clause_vector(feedback.clause_id, req.corrected_content)

        # Typesense sync
        try:
            from app.services.typesense_service import upsert_clause
            from app.services.vector_service import embed_texts as gen_embeddings
            conn2 = get_connection()
            try:
                row = conn2.execute(
                    text("""SELECT c.id, c.doc_id, c.clause_number, c.title AS clause_title,
                                   c.content, c.page_number,
                                   d.title AS standard_title, d.code AS standard_code
                            FROM clauses c
                            JOIN documents d ON c.doc_id = d.id
                            WHERE c.id = :clause_id"""),
                    {"clause_id": feedback.clause_id}
                ).fetchone()
            finally:
                conn2.close()
            if row:
                emb = gen_embeddings([row.content])[0]
                upsert_clause({
                    "id": row.id,
                    "doc_id": row.doc_id,
                    "clause_number": row.clause_number or "",
                    "clause_title": row.clause_title or "",
                    "content": row.content,
                    "standard_code": row.standard_code or "",
                    "standard_title": row.standard_title,
                    "page_number": row.page_number or 0,
                    "content_embedding": emb,
                })
        except Exception as e:
            logger.error("Typesense sync failed for clause %d: %s", feedback.clause_id, e)

    return {"message": "反馈已更新"}
