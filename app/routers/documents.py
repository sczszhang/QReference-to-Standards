import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks
from fastapi.responses import Response
from pathlib import Path
from sqlalchemy import text
from app.config import UPLOAD_DIR, PAGE_IMAGES_DIR
from app.database import get_connection
from app.routers.dependencies import get_current_user, optional_user, require_admin
from app.schemas.schemas import DocumentResponse, DocumentListResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["documents"])

# Pattern for Chinese standard codes: e.g. GB/T 7929-2017, CJJ 8-2011, CH/T 2008-2005
_CODE_PATTERN = re.compile(r"^[A-Z]{1,6}(/[A-Z]{1,6})?\s*\d+(\.\d+)*-\d{4}$")


def _set_status(doc_id: int, status: str, pages_total: int = 0, pages_processed: int = 0):
    """Update document status and progress."""
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE documents SET status = :status, pages_total = :pages_total, pages_processed = :pages_processed WHERE id = :id"),
            {"status": status, "id": doc_id, "pages_total": pages_total, "pages_processed": pages_processed}
        )
        conn.commit()
    finally:
        conn.close()


def _doc_from_row(row):
    return DocumentResponse(
        id=row.id,
        title=row.title,
        code=row.code,
        description=row.description,
        filename=row.filename,
        page_count=row.page_count,
        pages_total=getattr(row, "pages_total", 0),
        pages_processed=getattr(row, "pages_processed", 0),
        status=row.status,
        created_at=str(row.created_at) if row.created_at else "",
        content_md=getattr(row, "content_md", None),
        md_status=getattr(row, "md_status", None),
    )


_PADDLE_BATCH_SIZE = 5  # pages per subprocess instance before GPU memory release


def _ocr_with_paddle(doc_id: int, total_pages: int, page_img_dir: Path) -> str:
    """Run PaddleOCR via subprocess in batches.

    Each batch spawns a fresh subprocess so GPU memory is released between
    batches, avoiding OOM on 6 GB cards due to PyTorch memory fragmentation.
    """
    paddle_script = Path(__file__).resolve().parent.parent / "services" / "paddle_worker.py"
    if not paddle_script.exists():
        logger.warning("文档 %d: paddle_worker.py 不存在, 返回空内容", doc_id)
        return ""

    all_page_mds: dict[int, str] = {}
    batch_size = _PADDLE_BATCH_SIZE

    for batch_start in range(1, total_pages + 1, batch_size):
        batch_end = min(batch_start + batch_size - 1, total_pages)
        logger.info("文档 %d: PaddleOCR 批次 %d-%d / %d",
                     doc_id, batch_start, batch_end, total_pages)

        proc = subprocess.Popen(
            [sys.executable, str(paddle_script), "--gpu-memory-fraction", "0.85"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert proc.stdin is not None and proc.stdout is not None

        try:
            # Wait for READY signal
            ready_line = proc.stdout.readline().strip()
            if ready_line != "READY":
                stderr_data = proc.stderr.read() if proc.stderr else ""
                logger.error("Paddle worker not ready: %s (got: %r)",
                             stderr_data[:300], ready_line)
                for p in range(batch_start, batch_end + 1):
                    all_page_mds[p] = ""
                proc.kill()
                continue

            for page_num in range(batch_start, batch_end + 1):
                page_path = str(page_img_dir / f"{page_num}.jpg")
                if not os.path.exists(page_path):
                    logger.warning("文档 %d: 第 %d 页图片不存在 %s", doc_id, page_num, page_path)
                    all_page_mds[page_num] = ""
                    continue

                proc.stdin.write(json.dumps({"page_path": page_path}, ensure_ascii=False) + "\n")
                proc.stdin.flush()

                line = proc.stdout.readline()
                if not line:
                    logger.warning("文档 %d: 第 %d 页无响应", doc_id, page_num)
                    all_page_mds[page_num] = ""
                    continue

                result = json.loads(line)
                if result.get("error"):
                    logger.warning("文档 %d: 第 %d 页错误: %s", doc_id, page_num, result["error"])
                    all_page_mds[page_num] = ""
                else:
                    all_page_mds[page_num] = result.get("page_markdown", "") or ""

                _set_status(doc_id, "processing",
                           pages_total=total_pages, pages_processed=page_num)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.wait(timeout=120)

        logger.info("文档 %d: 批次 %d-%d 完成, 子进程退出 → GPU 显存已释放",
                     doc_id, batch_start, batch_end)

    # Assemble final markdown with page markers.
    # Marker <!-- page=N --> follows page N content, so the front-end parser
    # correctly assigns entityPage=N to the content before it.
    sorted_pages = sorted(all_page_mds.items())  # (page_num, md) tuples
    result = ""
    for i, (page_num, md) in enumerate(sorted_pages):
        if i > 0:
            result += f"\n\n<!-- page={i} -->\n\n"
        result += md or f"*[第 {page_num} 页 OCR 未识别到文本]*"
    return result


def process_document(doc_id: int, file_path: str):
    """Phase 1: PDF → PaddleOCR → Markdown → save content_md.
    Clause structuring (Phase 2) happens when admin triggers POST /{doc_id}/structure."""
    _set_status(doc_id, "processing")

    # Clean up previous run data
    conn = get_connection()
    try:
        clause_ids = [r.id for r in conn.execute(
            text("SELECT id FROM clauses WHERE doc_id = :id"), {"id": doc_id}
        ).fetchall()]
        if clause_ids:
            placeholders = ", ".join(f":id_{i}" for i in range(len(clause_ids)))
            conn.execute(
                text(f"DELETE FROM vss_clauses WHERE clause_id IN ({placeholders})"),
                {f"id_{i}": cid for i, cid in enumerate(clause_ids)}
            )
        conn.execute(text("DELETE FROM clauses WHERE doc_id = :id"), {"id": doc_id})
        conn.execute(text("DELETE FROM figures WHERE doc_id = :id"), {"id": doc_id})
        conn.commit()
    finally:
        conn.close()

    fig_cleanup_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
    if fig_cleanup_dir.exists():
        shutil.rmtree(fig_cleanup_dir, ignore_errors=True)

    # Render PDF pages to JPEG for frontend preview
    import fitz
    pdf_doc = fitz.open(file_path)
    total_pages = len(pdf_doc)

    page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
    page_img_dir.mkdir(parents=True, exist_ok=True)

    for page_idx in range(total_pages):
        page = pdf_doc[page_idx]
        pix = page.get_pixmap(dpi=200)
        from PIL import Image as PILImage
        img = PILImage.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img.save(str(page_img_dir / f"{page_idx + 1}.jpg"), "JPEG", quality=85)
    pdf_doc.close()

    logger.info("文档 %d: %d 页 — 页面预览图已渲染", doc_id, total_pages)
    _set_status(doc_id, "processing", pages_total=total_pages)

    # GLM-OCR as default, fallback to PaddleOCR
    logger.info("文档 %d: 使用 GLM-OCR …", doc_id)
    try:
        from app.services.glm_ocr_service import convert_images_to_markdown
        page_paths = [str(page_img_dir / f"{i+1}.jpg") for i in range(total_pages)]
        content_md = convert_images_to_markdown(page_paths)
        logger.info("文档 %d: GLM-OCR 完成, %d 字", doc_id, len(content_md))
    except Exception:
        logger.exception("GLM-OCR 失败, 回退到 PaddleOCR")
        content_md = _ocr_with_paddle(doc_id, total_pages, page_img_dir)

    # Build page_map (1-based index — entity page numbers no longer captured)
    page_map = {str(i): i for i in range(1, total_pages + 1)}

    # Save to DB
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'pending', "
                 "page_count = :count, page_map = :page_map WHERE id = :id"),
            {"md": content_md, "count": total_pages,
             "page_map": json.dumps(page_map), "id": doc_id}
        )
        conn.commit()
        logger.info("文档 %d: 保存 %d 字 Markdown, md_status=pending",
                     doc_id, len(content_md))
    finally:
        conn.close()

    _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)


async def structure_document_clauses(doc_id: int):
    """Phase 2: Trigger DeepSeek structuring on reviewed markdown. Called by admin."""
    from app.services.llm_service import structure_document, compute_md_offsets

    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT content_md FROM documents WHERE id = :id AND md_status = 'reviewed'"),
            {"id": doc_id}
        ).fetchone()
        if not row or not row.content_md:
            raise ValueError("Document not found or markdown not reviewed yet")

        content_md = row.content_md
        clauses = await structure_document(content_md)
        clauses = compute_md_offsets(clauses, content_md)

        inserted = 0
        for clause in clauses:
            conn.execute(
                text("""INSERT INTO clauses
                    (doc_id, clause_number, clause_title, content, clause_type,
                     page_number, keywords, md_offset, md_length, is_corrected)
                    VALUES (:doc_id, :clause_number, :clause_title, :content,
                            :clause_type, :page_number, :keywords,
                            :md_offset, :md_length, 0)"""),
                {
                    "doc_id": doc_id,
                    "clause_number": clause.get("clause_number", ""),
                    "clause_title": clause.get("title", ""),
                    "content": clause.get("content", ""),
                    "clause_type": clause.get("type", "normal"),
                    "page_number": clause.get("page", 0),
                    "keywords": json.dumps(clause.get("keywords", []), ensure_ascii=False),
                    "md_offset": clause.get("md_offset", 0),
                    "md_length": clause.get("md_length", 0),
                }
            )
            inserted += 1
        conn.execute(
            text("UPDATE documents SET md_status = 'done' WHERE id = :id"),
            {"id": doc_id}
        )
        conn.commit()
        logger.info("Document %d: structured %d clauses from reviewed markdown",
                     doc_id, inserted)
        return {"message": f"Structured {inserted} clauses", "total": inserted}
    finally:
        conn.close()


def check_duplicate(title: str, code: str, file_hash: str) -> dict | None:
    """Check if a document with the same title, code, or file_hash already exists.
    Returns a dict describing the conflict, or None."""
    conn = get_connection()
    try:
        if file_hash:
            row = conn.execute(
                text("SELECT id, title FROM documents WHERE file_hash = :hash"),
                {"hash": file_hash}
            ).fetchone()
            if row:
                return {"field": "file", "message": f"文件内容已存在 (文档: {row.title})"}
        if code:
            row = conn.execute(
                text("SELECT id, title FROM documents WHERE code = :code"),
                {"code": code}
            ).fetchone()
            if row:
                return {"field": "code", "message": f"规范编号已存在 (文档: {row.title})"}
        row = conn.execute(
            text("SELECT id, code FROM documents WHERE title = :title"),
            {"title": title}
        ).fetchone()
        if row:
            return {"field": "title", "message": f"规范名称已存在 (编号: {row.code or 'N/A'})"}
    finally:
        conn.close()
    return None


@router.post("/upload", response_model=DocumentResponse)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(...),
    code: str = Form(""),
    description: str = Form(""),
    user: dict = Depends(require_admin)
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    if code and not _CODE_PATTERN.match(code):
        raise HTTPException(status_code=400, detail="规范编号格式不正确，示例：GB/T 7929-2017")

    # Check duplicate before saving
    content = await file.read()
    file_hash = hashlib.sha256(content).hexdigest()
    dup = check_duplicate(title, code, file_hash)
    if dup:
        raise HTTPException(status_code=409, detail=dup["message"])

    # 保存文件
    filename = f"{uuid.uuid4().hex}_{file.filename}"
    file_path = os.path.join(str(UPLOAD_DIR), filename)
    with open(file_path, "wb") as f:
        f.write(content)

    conn = get_connection()
    result = conn.execute(
        text("INSERT INTO documents (title, code, description, filename, file_path, file_hash) VALUES (:title, :code, :description, :filename, :file_path, :file_hash)"),
        {"title": title, "code": code, "description": description, "filename": filename, "file_path": file_path, "file_hash": file_hash}
    )
    doc_id = result.lastrowid
    conn.commit()
    conn.close()

    # 后台启动 OCR 处理
    background_tasks.add_task(process_document, doc_id, file_path)

    return DocumentResponse(
        id=doc_id,
        title=title,
        code=code,
        description=description,
        filename=filename,
        page_count=0,
        status="pending",
        created_at=""
    )


@router.post("/upload/batch")
async def upload_documents_batch(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    user: dict = Depends(require_admin)
):
    """批量上传多个 PDF 文件。每个文件的标题使用文件名（去掉 .pdf 后缀）。"""
    results = []
    for file in files:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            results.append({"filename": file.filename, "status": "error", "detail": "Only PDF files are supported"})
            continue
        content = await file.read()
        file_hash = hashlib.sha256(content).hexdigest()
        title = os.path.splitext(file.filename)[0]

        dup = check_duplicate(title, "", file_hash)
        if dup:
            results.append({"filename": file.filename, "status": "skipped", "detail": dup["message"]})
            continue

        filename = f"{uuid.uuid4().hex}_{file.filename}"
        file_path = os.path.join(str(UPLOAD_DIR), filename)
        with open(file_path, "wb") as f:
            f.write(content)

        conn = get_connection()
        result = conn.execute(
            text("INSERT INTO documents (title, filename, file_path, file_hash) VALUES (:title, :filename, :file_path, :file_hash)"),
            {"title": title, "filename": filename, "file_path": file_path, "file_hash": file_hash}
        )
        doc_id = result.lastrowid
        conn.commit()
        conn.close()

        background_tasks.add_task(process_document, doc_id, file_path)
        results.append({"filename": file.filename, "status": "uploaded", "doc_id": doc_id})

    return {"results": results}


@router.get("", response_model=DocumentListResponse)
def list_documents(user: dict = Depends(get_current_user)):
    conn = get_connection()
    rows = conn.execute(
        text("SELECT * FROM documents ORDER BY created_at DESC")
    ).fetchall()
    conn.close()
    return DocumentListResponse(
        documents=[_doc_from_row(row) for row in rows],
        total=len(rows)
    )


@router.get("/{doc_id}", response_model=DocumentResponse)
def get_document(doc_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    row = conn.execute(
        text("SELECT * FROM documents WHERE id = :id"),
        {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    return _doc_from_row(row)


@router.get("/{doc_id}/status")
def get_document_status(doc_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, status, page_count, pages_total, pages_processed FROM documents WHERE id = :id"),
        {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    return {
        "id": row.id,
        "status": row.status,
        "page_count": row.page_count,
        "pages_total": row.pages_total,
        "pages_processed": row.pages_processed
    }


@router.get("/{doc_id}/page/{page_num}")
def get_page_image(doc_id: int, page_num: int, user: dict = Depends(optional_user)):
    """Return a specific PDF page as a JPEG image.

    ``page_num`` 为实体页码（文档印刷页码），通过 page_map 映射到文件索引。
    """
    # 通过 page_map 查找实际文件索引
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT page_map FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
    finally:
        conn.close()

    if row and row.page_map:
        page_map = json.loads(row.page_map)
        file_index = page_map.get(str(page_num))
    else:
        file_index = page_num

    if file_index is None:
        raise HTTPException(status_code=404, detail="Page number mapping not found")

    img_path = PAGE_IMAGES_DIR / str(doc_id) / f"{file_index}.jpg"
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Page image not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")


@router.get("/{doc_id}/figure/{figure_id}")
def get_figure_image(doc_id: int, figure_id: int, user: dict = Depends(optional_user)):
    """Return a cropped figure image by figure ID."""
    conn = get_connection()
    row = conn.execute(
        text("SELECT image_path FROM figures WHERE id = :id AND doc_id = :doc_id"),
        {"id": figure_id, "doc_id": doc_id}
    ).fetchone()
    conn.close()
    if not row or not row.image_path:
        raise HTTPException(status_code=404, detail="Figure not found")
    img_path = Path(row.image_path)
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Figure image file not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")


@router.get("/{doc_id}/marker-image/{name}")
def get_marker_image(doc_id: int, name: str, user: dict = Depends(optional_user)):
    """Serve an image extracted by Marker from the PDF."""
    img_path = PAGE_IMAGES_DIR / str(doc_id) / "marker_images" / name
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Marker image not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")


# ── Clause Review / Audit (Admin) ──

from app.schemas.schemas import ClauseUpdateRequest, MdUpdateRequest, ReviewStateUpdate


@router.get("/{doc_id}/clauses")
def list_clauses_for_review(
    doc_id: int, page: int | None = None, status: str | None = None,
    offset: int = 0, limit: int = 50, user: dict = Depends(require_admin)
):
    """List clauses for admin review with optional filters."""
    conn = get_connection()
    try:
        conditions = ["c.doc_id = :doc_id"]
        params = {"doc_id": doc_id}
        if page is not None:
            conditions.append("c.page_number = :page")
            params["page"] = page
        if status == "corrected":
            conditions.append("c.is_corrected = 1")
        elif status == "uncorrected":
            conditions.append("(c.is_corrected IS NULL OR c.is_corrected = 0)")
        where = " AND ".join(conditions)

        total = conn.execute(
            text(f"SELECT COUNT(*) FROM clauses c WHERE {where}"), params
        ).fetchone()[0]

        rows = conn.execute(
            text(f"""SELECT c.id, c.doc_id, c.clause_number, c.clause_title, c.content,
                           c.clause_type, c.page_number, c.keywords, c.chapter_title,
                           c.is_corrected, d.title as doc_title, d.code as doc_code
                    FROM clauses c JOIN documents d ON c.doc_id = d.id
                    WHERE {where} ORDER BY c.page_number, c.id
                    LIMIT :limit OFFSET :offset"""),
            {**params, "limit": limit, "offset": offset}
        ).fetchall()

        items = [{
            "id": r.id, "doc_id": r.doc_id,
            "clause_number": r.clause_number or "",
            "clause_title": r.clause_title or "",
            "content": r.content or "",
            "clause_type": r.clause_type or "normal",
            "page_number": r.page_number,
            "keywords": r.keywords or "",
            "chapter_title": r.chapter_title or "",
            "is_corrected": bool(r.is_corrected),
            "document": {"title": r.doc_title, "code": r.doc_code},
        } for r in rows]
        return {"total": total, "items": items}
    finally:
        conn.close()


@router.get("/clauses/{clause_id}")
def get_clause_detail(clause_id: int, user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        r = conn.execute(
            text("""SELECT c.*, d.title as doc_title, d.code as doc_code
                    FROM clauses c JOIN documents d ON c.doc_id = d.id
                    WHERE c.id = :id"""), {"id": clause_id}
        ).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Clause not found")
        return {
            "id": r.id, "doc_id": r.doc_id,
            "clause_number": r.clause_number or "",
            "clause_title": r.clause_title or "",
            "content": r.content or "",
            "clause_type": r.clause_type or "normal",
            "page_number": r.page_number,
            "keywords": r.keywords or "",
            "chapter_title": r.chapter_title or "",
            "is_corrected": bool(r.is_corrected),
            "document": {"title": r.doc_title, "code": r.doc_code},
        }
    finally:
        conn.close()


@router.put("/clauses/{clause_id}")
def update_clause(clause_id: int, req: ClauseUpdateRequest, user: dict = Depends(require_admin)):
    """Update clause fields (admin audit)."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id FROM clauses WHERE id = :id"), {"id": clause_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Clause not found")

        updates = {}
        for field in ("clause_number", "clause_title", "content", "clause_type",
                       "page_number", "keywords", "chapter_title"):
            val = getattr(req, field, None)
            if val is not None:
                updates[field] = val
        if req.is_corrected is not None:
            updates["is_corrected"] = 1 if req.is_corrected else 0

        if updates:
            sets = ", ".join(f"{k} = :{k}" for k in updates)
            conn.execute(
                text(f"UPDATE clauses SET {sets} WHERE id = :id"),
                {**updates, "id": clause_id}
            )
            conn.commit()
            if "content" in updates:
                from app.services.vector_service import embed_texts
                vec = embed_texts([updates["content"]])
                conn.execute(
                    text("DELETE FROM vss_clauses WHERE clause_id = :id"),
                    {"id": clause_id}
                )
                conn.execute(
                    text("INSERT INTO vss_clauses (clause_id, embedding) VALUES (:clause_id, :embedding)"),
                    {"clause_id": clause_id, "embedding": json.dumps(vec[0])}
                )
                conn.commit()

        return {"message": "Clause updated", "fields": list(updates.keys())}
    finally:
        conn.close()


@router.delete("/clauses/{clause_id}")
def delete_clause(clause_id: int, user: dict = Depends(require_admin)):
    """Delete a single clause (e.g. blank page noise)."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id FROM clauses WHERE id = :id"), {"id": clause_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Clause not found")
        conn.execute(
            text("DELETE FROM vss_clauses WHERE clause_id = :id"), {"id": clause_id}
        )
        conn.execute(
            text("DELETE FROM clauses WHERE id = :id"), {"id": clause_id}
        )
        conn.commit()
        return {"message": "Clause deleted"}
    finally:
        conn.close()


@router.get("/{doc_id}/clauses/stats")
def clause_review_stats(doc_id: int, user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        total = conn.execute(
            text("SELECT COUNT(*) FROM clauses WHERE doc_id = :id"), {"id": doc_id}
        ).fetchone()[0]
        corrected = conn.execute(
            text("SELECT COUNT(*) FROM clauses WHERE doc_id = :id AND is_corrected = 1"),
            {"id": doc_id}
        ).fetchone()[0]
        return {"total": total, "corrected": corrected, "uncorrected": total - corrected}
    finally:
        conn.close()


@router.post("/{doc_id}/reprocess")
def reprocess_document(doc_id: int, background_tasks: BackgroundTasks, user: dict = Depends(require_admin)):
    """重新处理文档（OCR + 布局分析 + 向量化），用于修复或更新处理结果。"""
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, file_path FROM documents WHERE id = :id"),
        {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    if not row.file_path or not os.path.exists(row.file_path):
        raise HTTPException(status_code=400, detail="Document file not found on disk")
    background_tasks.add_task(process_document, doc_id, row.file_path)
    return {"message": f"文档 {doc_id} 已开始重新处理"}


@router.delete("/{doc_id}")
def delete_document(doc_id: int, user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT file_path FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        # Delete vectors, clauses, and document in one transaction
        clause_ids = conn.execute(
            text("SELECT id FROM clauses WHERE doc_id = :doc_id"),
            {"doc_id": doc_id}
        ).fetchall()
        if clause_ids:
            ids = [r.id for r in clause_ids]
            placeholders = ", ".join(f":id_{i}" for i in range(len(ids)))
            conn.execute(
                text(f"DELETE FROM vss_clauses WHERE clause_id IN ({placeholders})"),
                {f"id_{i}": rid for i, rid in enumerate(ids)}
            )

        conn.execute(
            text("DELETE FROM clauses WHERE doc_id = :doc_id"),
            {"doc_id": doc_id}
        )
        conn.execute(
            text("DELETE FROM figures WHERE doc_id = :doc_id"),
            {"doc_id": doc_id}
        )
        conn.execute(
            text("DELETE FROM documents WHERE id = :id"),
            {"id": doc_id}
        )
        conn.commit()
    finally:
        conn.close()

    # 删除源文件
    if row.file_path and os.path.exists(row.file_path):
        os.remove(row.file_path)

    # 清理页面预览图片
    page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
    if page_img_dir.exists():
        shutil.rmtree(page_img_dir, ignore_errors=True)

    return {"message": "Document deleted"}


@router.post("/{doc_id}/structure")
async def trigger_structure(doc_id: int, user: dict = Depends(require_admin)):
    """Trigger DeepSeek structuring on reviewed markdown."""
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, md_status FROM documents WHERE id = :id"),
        {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    if row.md_status != "reviewed":
        raise HTTPException(status_code=400,
                            detail=f"Markdown status is '{row.md_status}', expected 'reviewed'")
    try:
        result = await structure_document_clauses(doc_id)
        return result
    except Exception as e:
        logger.exception("Structuring failed for doc %d", doc_id)
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{doc_id}/md")
def update_document_markdown(doc_id: int, req: MdUpdateRequest, user: dict = Depends(require_admin)):
    """Save reviewed markdown to document and set md_status='reviewed'."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'reviewed' WHERE id = :id"),
            {"md": req.content_md, "id": doc_id}
        )
        conn.commit()
        return {"message": "Markdown saved and marked as reviewed"}
    finally:
        conn.close()


@router.get("/{doc_id}/review-state")
def get_review_state(doc_id: int, user: dict = Depends(require_admin)):
    """获取文档审核进度状态（章节划分、编辑内容等）。"""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT review_state FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        state = row.review_state
        return {"review_state": json.loads(state) if state else None}
    finally:
        conn.close()


@router.put("/{doc_id}/review-state")
def save_review_state(doc_id: int, req: ReviewStateUpdate, user: dict = Depends(require_admin)):
    """保存文档审核进度状态。"""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        try:
            json.loads(req.review_state)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="review_state must be valid JSON")
        conn.execute(
            text("UPDATE documents SET review_state = :state WHERE id = :id"),
            {"state": req.review_state, "id": doc_id}
        )
        conn.commit()
        return {"message": "Review state saved"}
    finally:
        conn.close()
