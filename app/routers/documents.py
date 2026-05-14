import hashlib
import json
import logging
import os
import re
import shutil
import uuid
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks
from fastapi.responses import Response
from pathlib import Path
from sqlalchemy import text
from app.config import UPLOAD_DIR, PAGE_IMAGES_DIR
from app.database import get_connection
from app.routers.dependencies import get_current_user, optional_user, require_admin
from app.schemas.schemas import DocumentResponse, DocumentListResponse
from app.services.ocr_service import crop_figure, extract_caption
from app.services.typesense_service import delete_clause as typesense_delete_clause
from app.services.vector_service import embed_texts, batch_insert_vectors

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
        created_at=str(row.created_at) if row.created_at else ""
    )


def process_document(doc_id: int, file_path: str):
    """后台处理文档：类型检测 → 分流 → OCR/文本提取 → 规则引擎 → 向量化 → 入库。"""
    _set_status(doc_id, "processing")

    # Clean up previous run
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

    try:
        from app.services.ocr_service import (
            detect_pdf_type, pdf_to_images, process_pdf_page, _extract_text_blocks,
            start_paddle_worker,
        )
        from app.services.rule_engine import (
            lines_from_ocr_blocks, segment_paragraphs, normalize_text,
            split_clauses, extract_fields,
        )

        from app.config import TERM_LIBRARY_PATH
        from app.services.term_library import TermLibrary
        term_library = None
        try:
            term_library = TermLibrary(str(TERM_LIBRARY_PATH))
        except Exception as e:
            logger.warning("术语库未加载，跳过术语校验: %s", e)

        import fitz
        pdf_doc = fitz.open(file_path)
        total_pages = len(pdf_doc)
        pdf_doc.close()

        pdf_type = detect_pdf_type(file_path)
        logger.info("文档 %d: PDF 类型 = %s (%d 页)", doc_id, pdf_type, total_pages)
        _set_status(doc_id, "processing", pages_total=total_pages)

        # Always need paddle for layout analysis (figures/tables)
        start_paddle_worker()

        # Get standard_code from document
        conn = get_connection()
        try:
            doc_row = conn.execute(
                text("SELECT code FROM documents WHERE id = :id"), {"id": doc_id}
            ).fetchone()
            standard_code = doc_row.code if doc_row else ""
        finally:
            conn.close()

        conn = get_connection()
        try:
            all_clause_ids = []
            all_contents = []

            page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
            page_img_dir.mkdir(parents=True, exist_ok=True)

            if pdf_type == "text":
                pdf_doc = fitz.open(file_path)
                page_images = pdf_to_images(file_path, dpi=150)
                for page_num in range(1, total_pages + 1):
                    page = pdf_doc[page_num - 1]
                    page_img = page_images[page_num - 1]

                    page_img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

                    text_blocks = _extract_text_blocks(page)

                    # Skip blank/near-blank pages
                    total_chars = sum(len(tb.get("text", "")) for tb in text_blocks)
                    if len(text_blocks) < 3 or total_chars < 50:
                        logger.info("Page %d skipped (blank: %d blocks, %d chars)", page_num, len(text_blocks), total_chars)
                        conn.execute(text("UPDATE documents SET pages_processed = :processed WHERE id = :id"), {"processed": page_num, "id": doc_id})
                        conn.commit()
                        continue

                    img_path = str(page_img_dir / f"{page_num}.jpg")
                    paddle_result = process_pdf_page(img_path, page_num)
                    layout_regions = paddle_result.get("layout_regions", [])

                    lines = lines_from_ocr_blocks(text_blocks)
                    paragraphs = segment_paragraphs(lines)
                    paragraphs = [normalize_text(p) for p in paragraphs]

                    figure_regions = [
                        r for r in layout_regions
                        if r["type"] in ("figure", "table", "equation", "image")
                    ]

                    # Process figures
                    page_figure_ids = {}
                    if figure_regions:
                        fig_save_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
                        fig_save_dir.mkdir(parents=True, exist_ok=True)
                        from app.services.ocr_service import crop_figure, extract_caption
                        from PIL import Image as PILImage
                        page_img_pil = PILImage.open(img_path)
                        for fig_idx, fig in enumerate(figure_regions):
                            try:
                                caption = extract_caption(fig["type"], layout_regions, fig["bbox"])
                                fig_img = crop_figure(page_img_pil, fig["bbox"])
                                result = conn.execute(
                                    text("INSERT INTO figures (doc_id, page_number, bbox_json, caption, figure_type) VALUES (:doc_id, :page_number, :bbox_json, :caption, :figure_type)"),
                                    {"doc_id": doc_id, "page_number": page_num, "bbox_json": json.dumps(fig["bbox"]), "caption": caption, "figure_type": fig["type"]}
                                )
                                fig_db_id = result.lastrowid
                                page_figure_ids[fig_idx] = fig_db_id
                                fig_image_path = fig_save_dir / f"{fig_db_id}.jpg"
                                fig_img.save(str(fig_image_path), "JPEG", quality=85)
                                conn.execute(text("UPDATE figures SET image_path = :path WHERE id = :id"), {"path": str(fig_image_path), "id": fig_db_id})
                                conn.commit()
                            except Exception as e:
                                logger.error("Figure processing failed page %d: %s", page_num, e)

                    chapters = split_clauses(paragraphs)
                    page_clause_ids = []
                    page_clause_contents = []
                    for clause in chapters:
                        fields = extract_fields(clause, standard_code, page_num, term_library=term_library)
                        fields["doc_id"] = doc_id
                        result = conn.execute(
                            text("INSERT INTO clauses (doc_id, standard_code, chapter_title, clause_number, clause_title, content, clause_type, mandatory_type, section_path, keywords, auto_keywords, page_number) VALUES (:doc_id, :standard_code, :chapter_title, :clause_number, :clause_title, :content, :clause_type, :mandatory_type, :section_path, :keywords, :auto_keywords, :page_number)"),
                            fields
                        )
                        all_clause_ids.append(result.lastrowid)
                        all_contents.append(clause["content"])
                        page_clause_ids.append(result.lastrowid)
                        page_clause_contents.append(clause["content"])

                    # Embed table HTML into matching clauses on this page
                    table_regions = [r for r in layout_regions if r["type"] == "table" and r.get("content")]
                    for tbl in table_regions:
                        tbl_html = tbl["content"]
                        if "<table" not in tbl_html:
                            continue
                        if page_clause_ids:
                            # Match table to nearest clause by vertical position (y1)
                            ty1 = tbl["bbox"][1]
                            target_idx = len(page_clause_ids) - 1
                            for idx in range(len(page_clause_ids)):
                                ratio = (idx + 1) / len(page_clause_ids)
                                est_y = ratio * 3500  # rough page height in layout coords
                                if est_y >= ty1:
                                    target_idx = idx
                                    break
                            wrapped = f'\n<div class="embedded-table">\n{tbl_html}\n</div>\n'
                            conn.execute(
                                text("UPDATE clauses SET content = CONCAT(content, :tbl) WHERE id = :id"),
                                {"tbl": wrapped, "id": page_clause_ids[target_idx]}
                            )
                            conn.commit()

                    conn.execute(text("UPDATE documents SET pages_processed = :processed WHERE id = :id"), {"processed": page_num, "id": doc_id})
                    conn.commit()
                pdf_doc.close()
            else:
                images = pdf_to_images(file_path)
                for page_idx, img in enumerate(images):
                    page_num = page_idx + 1
                    img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

                    img_path = str(page_img_dir / f"{page_num}.jpg")
                    paddle_result = process_pdf_page(img_path, page_num)

                    if paddle_result.get("error"):
                        logger.error("Page %d error: %s", page_num, paddle_result["error"])
                        continue

                    text_blocks = paddle_result.get("text_blocks", [])
                    layout_regions = paddle_result.get("layout_regions", [])

                    # Skip blank/near-blank pages: < 3 blocks or < 50 total chars
                    total_chars = sum(len(tb.get("text", "")) for tb in text_blocks)
                    if len(text_blocks) < 3 or total_chars < 50:
                        logger.info("Page %d skipped (blank: %d blocks, %d chars)", page_num, len(text_blocks), total_chars)
                        conn.execute(text("UPDATE documents SET pages_processed = :processed WHERE id = :id"), {"processed": page_num, "id": doc_id})
                        conn.commit()
                        continue

                    lines = lines_from_ocr_blocks(text_blocks)
                    paragraphs = segment_paragraphs(lines)
                    paragraphs = [normalize_text(p) for p in paragraphs]

                    figure_regions = [
                        r for r in layout_regions
                        if r["type"] in ("figure", "table", "equation", "image")
                    ]

                    page_figure_ids = {}
                    if figure_regions:
                        fig_save_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
                        fig_save_dir.mkdir(parents=True, exist_ok=True)
                        from app.services.ocr_service import crop_figure, extract_caption
                        from PIL import Image as PILImage
                        page_img_pil = PILImage.open(img_path)
                        for fig_idx, fig in enumerate(figure_regions):
                            try:
                                caption = extract_caption(fig["type"], layout_regions, fig["bbox"])
                                fig_img = crop_figure(page_img_pil, fig["bbox"])
                                result = conn.execute(
                                    text("INSERT INTO figures (doc_id, page_number, bbox_json, caption, figure_type) VALUES (:doc_id, :page_number, :bbox_json, :caption, :figure_type)"),
                                    {"doc_id": doc_id, "page_number": page_num, "bbox_json": json.dumps(fig["bbox"]), "caption": caption, "figure_type": fig["type"]}
                                )
                                fig_db_id = result.lastrowid
                                page_figure_ids[fig_idx] = fig_db_id
                                fig_image_path = fig_save_dir / f"{fig_db_id}.jpg"
                                fig_img.save(str(fig_image_path), "JPEG", quality=85)
                                conn.execute(text("UPDATE figures SET image_path = :path WHERE id = :id"), {"path": str(fig_image_path), "id": fig_db_id})
                                conn.commit()
                            except Exception as e:
                                logger.error("Figure processing failed page %d: %s", page_num, e)

                    chapters = split_clauses(paragraphs)
                    page_clause_ids = []
                    page_clause_contents = []
                    for clause in chapters:
                        fields = extract_fields(clause, standard_code, page_num, term_library=term_library)
                        fields["doc_id"] = doc_id
                        result = conn.execute(
                            text("INSERT INTO clauses (doc_id, standard_code, chapter_title, clause_number, clause_title, content, clause_type, mandatory_type, section_path, keywords, auto_keywords, page_number) VALUES (:doc_id, :standard_code, :chapter_title, :clause_number, :clause_title, :content, :clause_type, :mandatory_type, :section_path, :keywords, :auto_keywords, :page_number)"),
                            fields
                        )
                        all_clause_ids.append(result.lastrowid)
                        all_contents.append(clause["content"])
                        page_clause_ids.append(result.lastrowid)
                        page_clause_contents.append(clause["content"])

                    # Embed table HTML into matching clauses on this page
                    table_regions = [r for r in layout_regions if r["type"] == "table" and r.get("content")]
                    for tbl in table_regions:
                        tbl_html = tbl["content"]
                        if "<table" not in tbl_html:
                            continue
                        if page_clause_ids:
                            # Match table to nearest clause by vertical position (y1)
                            ty1 = tbl["bbox"][1]
                            target_idx = len(page_clause_ids) - 1
                            for idx in range(len(page_clause_ids)):
                                ratio = (idx + 1) / len(page_clause_ids)
                                est_y = ratio * 3500  # rough page height in layout coords
                                if est_y >= ty1:
                                    target_idx = idx
                                    break
                            wrapped = f'\n<div class="embedded-table">\n{tbl_html}\n</div>\n'
                            conn.execute(
                                text("UPDATE clauses SET content = CONCAT(content, :tbl) WHERE id = :id"),
                                {"tbl": wrapped, "id": page_clause_ids[target_idx]}
                            )
                            conn.commit()

                    conn.execute(text("UPDATE documents SET pages_processed = :processed WHERE id = :id"), {"processed": page_num, "id": doc_id})
                    conn.commit()

            conn.execute(text("UPDATE documents SET page_count = :count WHERE id = :id"), {"count": total_pages, "id": doc_id})
            conn.commit()
        finally:
            conn.close()

        try:
            if all_contents:
                from app.services.vector_service import embed_texts, batch_insert_vectors
                vectors = embed_texts(all_contents)
                batch_insert_vectors(all_clause_ids, vectors)
        except Exception as e:
            logger.error("Vector embedding failed for doc %d: %s", doc_id, e)

        # Typesense sync — independent from vector embedding
        if all_clause_ids:
            try:
                import socket
                s = socket.socket()
                s.settimeout(2)
                if s.connect_ex(("localhost", 8108)) != 0:
                    s.close()
                    raise ConnectionError("Typesense not reachable")
                s.close()
                from app.services.typesense_service import upsert_clause
                conn2 = get_connection()
                try:
                    clause_rows = conn2.execute(
                        text("""SELECT c.id, c.doc_id, c.clause_number, c.clause_title,
                                       c.content, c.page_number,
                                       d.title AS standard_title, d.code AS standard_code
                                FROM clauses c
                                JOIN documents d ON c.doc_id = d.id
                                WHERE c.doc_id = :doc_id"""),
                        {"doc_id": doc_id}
                    ).fetchall()
                finally:
                    conn2.close()
                if clause_rows:
                    contents = [r.content for r in clause_rows]
                    embeddings = embed_texts(contents)
                    for row, emb in zip(clause_rows, embeddings):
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
                logger.warning("Typesense sync skipped for doc %d: %s", doc_id, e)

        _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)
    except Exception:
        logger.exception("Fatal error processing doc %d", doc_id)
        _set_status(doc_id, "failed")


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
    """Return a specific PDF page as a JPEG image."""
    img_path = PAGE_IMAGES_DIR / str(doc_id) / f"{page_num}.jpg"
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


# ── Clause Review / Audit (Admin) ──

from app.schemas.schemas import ClauseUpdateRequest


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
            # Purge from Typesense first
            for cid in ids:
                try:
                    typesense_delete_clause(cid)
                except Exception:
                    pass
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
