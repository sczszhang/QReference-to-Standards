from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app import config

router = APIRouter(prefix="/api", tags=["review"])


def _get_user_id(conn, username: str) -> int:
    row = conn.execute(
        text("SELECT id FROM users WHERE username = :username"),
        {"username": username}
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="User not found")
    return row.id


def _get_clause_review(conn, clause_id: int):
    return conn.execute(
        text("SELECT * FROM clause_reviews WHERE clause_id = :clause_id"),
        {"clause_id": clause_id}
    ).fetchone()


def _log_audit(conn, doc_id: int, clause_id: int, actor_id: int, action: str,
               old_status: str = None, new_status: str = None, note: str = None):
    conn.execute(
        text("""
            INSERT INTO review_audit_log (doc_id, clause_id, actor_id, action, old_status, new_status, note)
            VALUES (:doc_id, :clause_id, :actor_id, :action, :old_status, :new_status, :note)
        """),
        {
            "doc_id": doc_id, "clause_id": clause_id, "actor_id": actor_id,
            "action": action, "old_status": old_status, "new_status": new_status, "note": note
        }
    )


@router.post("/documents/{doc_id}/assign")
def assign_reviewers(doc_id: int, req: dict, user: dict = Depends(get_current_user)):
    """分配审核员。req: {reviewer_ids: [2, 3], strategy: 'chapter_split'}"""
    if user["role"] != "admin":
        raise HTTPException(403, "Only admin can assign reviewers")

    conn = get_connection()
    try:
        rows = conn.execute(
            text("SELECT id FROM clauses WHERE doc_id = :doc_id"),
            {"doc_id": doc_id}
        ).fetchall()
        clause_ids = [r.id for r in rows]

        reviewer_ids = req.get("reviewer_ids", [])
        strategy = req.get("strategy", "chapter_split")

        if strategy == "chapter_split" and len(reviewer_ids) > 0:
            chunk_size = max(1, len(clause_ids) // len(reviewer_ids))
            for i, reviewer_id in enumerate(reviewer_ids):
                start = i * chunk_size
                end = len(clause_ids) if i == len(reviewer_ids) - 1 else (i + 1) * chunk_size
                for cid in clause_ids[start:end]:
                    conn.execute(
                        text("""
                            INSERT INTO clause_reviews (clause_id, reviewer_id, status)
                            VALUES (:clause_id, :reviewer_id, 'pending')
                            ON DUPLICATE KEY UPDATE reviewer_id = :reviewer_id
                        """),
                        {"clause_id": cid, "reviewer_id": reviewer_id}
                    )

        conn.commit()
        return {"assigned": len(clause_ids), "reviewers": len(reviewer_ids)}
    finally:
        conn.close()


@router.post("/clauses/{clause_id}/lock")
def lock_clause(clause_id: int, user: dict = Depends(get_current_user)):
    """获取编辑锁。"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])
        row = _get_clause_review(conn, clause_id)
        if row and row.reviewer_id and row.reviewer_id != user_id:
            raise HTTPException(423, "Clause is locked by another reviewer")

        if row:
            conn.execute(
                text("""
                    UPDATE clause_reviews
                    SET reviewer_id = :reviewer_id, started_at = NOW(), status = 'pending'
                    WHERE clause_id = :clause_id
                """),
                {"clause_id": clause_id, "reviewer_id": user_id}
            )
        else:
            conn.execute(
                text("""
                    INSERT INTO clause_reviews (clause_id, reviewer_id, started_at, status)
                    VALUES (:clause_id, :reviewer_id, NOW(), 'pending')
                """),
                {"clause_id": clause_id, "reviewer_id": user_id}
            )

        doc_row = conn.execute(
            text("SELECT doc_id FROM clauses WHERE id = :id"),
            {"id": clause_id}
        ).fetchone()
        if doc_row:
            _log_audit(conn, doc_row.doc_id, clause_id, user_id, "lock",
                       old_status=row.status if row else None)

        conn.commit()
        expires_at = datetime.now() + timedelta(minutes=config.REVIEW_LOCK_TIMEOUT_MINUTES)
        return {"success": True, "expires_at": expires_at.isoformat()}
    finally:
        conn.close()


@router.post("/clauses/{clause_id}/heartbeat")
def heartbeat_clause(clause_id: int, user: dict = Depends(get_current_user)):
    """续期编辑锁。"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user_id:
            raise HTTPException(403, "You do not hold the lock for this clause")

        expires_at = datetime.now() + timedelta(minutes=config.REVIEW_LOCK_TIMEOUT_MINUTES)
        return {"success": True, "expires_at": expires_at.isoformat()}
    finally:
        conn.close()


@router.put("/clauses/{clause_id}/content")
def update_clause_content(clause_id: int, req: dict, user: dict = Depends(get_current_user)):
    """保存修改，携带 version 乐观锁。"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user_id:
            raise HTTPException(403, "You do not hold the lock for this clause")

        version = req.get("version", 1)
        clause_row = conn.execute(
            text("SELECT version FROM clause_reviews WHERE clause_id = :clause_id"),
            {"clause_id": clause_id}
        ).fetchone()
        if clause_row and clause_row.version != version:
            raise HTTPException(409, "Version conflict, please refresh and retry")

        conn.execute(
            text("UPDATE clauses SET content = :content WHERE id = :id"),
            {"content": req["content"], "id": clause_id}
        )
        conn.execute(
            text("UPDATE clause_reviews SET version = version + 1 WHERE clause_id = :clause_id"),
            {"clause_id": clause_id}
        )

        conn.commit()
        return {"success": True, "version": version + 1}
    finally:
        conn.close()


@router.post("/clauses/{clause_id}/review")
def submit_review(clause_id: int, req: dict, user: dict = Depends(get_current_user)):
    """提交审核结论。req: {status: 'passed'|'rejected'|'uncertain', note: ''}"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user_id:
            raise HTTPException(403, "You are not the assigned reviewer")

        new_status = req["status"]
        old_status = row.status

        result = conn.execute(
            text("""
                UPDATE clause_reviews
                SET status = :status, completed_at = NOW()
                WHERE clause_id = :clause_id
            """),
            {"status": new_status, "clause_id": clause_id}
        )
        doc_row = conn.execute(
            text("SELECT doc_id FROM clauses WHERE id = :id"),
            {"id": clause_id}
        ).fetchone()
        if doc_row:
            _log_audit(conn, doc_row.doc_id, clause_id, user_id, "review",
                       old_status=old_status, new_status=new_status, note=req.get("note"))

        conn.commit()
        return {"success": True}
    finally:
        conn.close()


@router.post("/clauses/{clause_id}/comment")
def add_comment(clause_id: int, req: dict, user: dict = Depends(get_current_user)):
    """添加批注。req: {type: 'inline'|'general', target_text: '', suggestion: ''}"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])
        conn.execute(
            text("""
                INSERT INTO review_comments (clause_id, reviewer_id, comment_type, target_text, suggestion)
                VALUES (:clause_id, :reviewer_id, :type, :target_text, :suggestion)
            """),
            {
                "clause_id": clause_id,
                "reviewer_id": user_id,
                "type": req.get("type", "general"),
                "target_text": req.get("target_text"),
                "suggestion": req.get("suggestion"),
            }
        )
        conn.commit()
        return {"success": True}
    finally:
        conn.close()


@router.post("/documents/{doc_id}/finalize")
def finalize_document(doc_id: int, user: dict = Depends(get_current_user)):
    """管理员终审，所有 passed 则进入 indexed。"""
    if user["role"] != "admin":
        raise HTTPException(403, "Only admin can finalize")

    conn = get_connection()
    try:
        pending = conn.execute(
            text("""
                SELECT COUNT(*) as cnt FROM clause_reviews cr
                JOIN clauses c ON cr.clause_id = c.id
                WHERE c.doc_id = :doc_id AND cr.status != 'passed'
            """),
            {"doc_id": doc_id}
        ).fetchone()

        if pending and pending.cnt > 0:
            raise HTTPException(400, f"还有 {pending.cnt} 个章节未通过审核")

        conn.execute(
            text("UPDATE documents SET status = 'indexed', indexed_at = NOW() WHERE id = :id"),
            {"id": doc_id}
        )

        from app.services.document_indexer import DocumentIndexer
        doc = conn.execute(
            text("SELECT code_normalized, md_path FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if doc and doc.md_path:
            indexer = DocumentIndexer()
            indexer.index_document(
                doc.code_normalized,
                __import__("pathlib").Path(doc.md_path),
                {"code": doc.code_normalized}
            )

        conn.commit()
        return {"success": True, "status": "indexed"}
    finally:
        conn.close()


@router.get("/documents/{doc_id}/review-board")
def review_board(doc_id: int, user: dict = Depends(get_current_user)):
    """审核看板数据。"""
    conn = get_connection()
    try:
        user_id = _get_user_id(conn, user["username"])

        my_clauses = conn.execute(
            text("""
                SELECT c.id, c.clause_number, c.chapter_title, c.content, cr.status
                FROM clauses c
                LEFT JOIN clause_reviews cr ON c.id = cr.clause_id
                WHERE c.doc_id = :doc_id AND cr.reviewer_id = :user_id
            """),
            {"doc_id": doc_id, "user_id": user_id}
        ).fetchall()

        stats = conn.execute(
            text("""
                SELECT
                    SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) as pending_count,
                    SUM(CASE WHEN status = 'passed' THEN 1 ELSE 0 END) as passed_count,
                    SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) as rejected_count
                FROM clause_reviews cr
                JOIN clauses c ON cr.clause_id = c.id
                WHERE c.doc_id = :doc_id
            """),
            {"doc_id": doc_id}
        ).fetchone()

        return {
            "doc_id": doc_id,
            "my_clauses": [dict(r._mapping) for r in my_clauses],
            "pending_count": stats.pending_count or 0,
            "passed_count": stats.passed_count or 0,
            "rejected_count": stats.rejected_count or 0,
        }
    finally:
        conn.close()
