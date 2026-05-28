import asyncio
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
from app.services.ocr_pipeline import normalize_code
from app import config

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["documents"])

# Pattern for Chinese standard codes: e.g. GB/T 7929-2017, CJJ 8-2011, CH/T 2008-2005
_CODE_PATTERN = re.compile(r"^[A-Z]{1,6}(/[A-Z]{1,6})?\s*\d+(\.\d+)*-\d{4}$")
_DOC_TYPES = {"规范", "收费标准", "规章制度", "法律法规", "合同模板", "技术方案", "政策文件", "范文"}
_ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".rtf"}
_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def _render_text_to_image(text: str, out_path: str, max_chars: int = 8000):
    """将纯文本渲染为 JPEG 图片，供前端页面预览使用。"""
    try:
        from PIL import Image, ImageDraw, ImageFont

        # 截断过长的文本
        display_text = text[:max_chars]
        if len(text) > max_chars:
            display_text += "\n\n[内容过长，已截断...]"

        # 页面参数
        width, height = 1200, 1600
        margin = 60
        line_height = 28
        bg_color = (255, 255, 255)
        text_color = (30, 30, 30)

        img = Image.new("RGB", (width, height), bg_color)
        draw = ImageDraw.Draw(img)

        # 尝试加载中文字体
        font = None
        for font_path in [
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simhei.ttf",
            "C:/Windows/Fonts/simsun.ttc",
            "C:/Windows/Fonts/msyhbd.ttc",
        ]:
            try:
                font = ImageFont.truetype(font_path, 20)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default()

        # 按行绘制文本
        x, y = margin, margin
        max_width = width - margin * 2
        for raw_line in display_text.split("\n"):
            line = raw_line.rstrip()
            if not line:
                y += line_height
                continue
            # 简单折行处理
            while line and y < height - margin:
                bbox = draw.textbbox((0, 0), line, font=font)
                text_width = bbox[2] - bbox[0]
                if text_width <= max_width:
                    draw.text((x, y), line, fill=text_color, font=font)
                    y += line_height
                    break
                # 需要折行：逐个字符试探
                partial = ""
                for ch in line:
                    test = partial + ch
                    bbox = draw.textbbox((0, 0), test, font=font)
                    if bbox[2] - bbox[0] > max_width:
                        draw.text((x, y), partial, fill=text_color, font=font)
                        y += line_height
                        line = line[len(partial):]
                        break
                    partial = test
                else:
                    draw.text((x, y), partial, fill=text_color, font=font)
                    y += line_height
                    break
            if y >= height - margin:
                break

        img.save(out_path, "JPEG", quality=85)
    except Exception as e:
        logger.warning("文本渲染图片失败: %s", e)
        # Fallback: 创建空白提示图
        try:
            from PIL import Image, ImageDraw, ImageFont
            img = Image.new("RGB", (800, 600), (240, 240, 240))
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 24)
            except Exception:
                font = ImageFont.load_default()
            draw.text((80, 280), "[非 PDF 文档，无原始页面预览]", fill=(100, 100, 100), font=font)
            img.save(out_path, "JPEG", quality=85)
        except Exception:
            pass


def _strip_html(text: str) -> str:
    return _WS_RE.sub(' ', _HTML_TAG_RE.sub('', text)).strip()


def _has_html_table(text: str) -> bool:
    return '<table' in text or '<tr' in text or '<td' in text


def _clear_doc_search_data(conn, doc_id: int, doc_code: str = None):
    """清理文档的旧检索数据：clauses, chunks, QMD索引。"""
    # 清理 chunks
    conn.execute(text("DELETE FROM chunks WHERE doc_id = :id"), {"id": doc_id})
    # 清理 clauses
    conn.execute(text("DELETE FROM clauses WHERE doc_id = :id"), {"id": doc_id})
    conn.commit()

    # 清理 QMD 索引
    if doc_code:
        try:
            from app.services.document_indexer import DocumentIndexer
            indexer = DocumentIndexer()
            indexer.remove_document_chunks(doc_code)
        except Exception:
            logger.warning("Failed to remove QMD chunks for %s", doc_code, exc_info=True)


def _insert_clauses_and_chunks(conn, doc_id: int, doc_code: str, segments: list) -> dict:
    """
    插入 clauses 和 chunks，并构建 QMD 索引。
    返回 {"clauses": n, "chunks": m}
    """
    from app.services.chunker import DocumentChunker, TextChunker

    # 1. Insert clauses (展示用)
    clause_id_map = {}
    for seg in segments:
        clause_number = seg.get("clause_number") or ""
        parts = clause_number.split(".") if clause_number else []
        chapter_title_number = "0" if len(parts) <= 1 else ".".join(parts[:-1])

        content_raw = seg.get("content", "")
        content_text = _strip_html(content_raw)
        content_html = content_raw if _has_html_table(content_raw) else None

        result = conn.execute(
            text("""INSERT INTO clauses
                (doc_id, clause_number, clause_title, title, content,
                 page_number, chapter_title, clause_type, is_corrected,
                 content_text, content_html)
                VALUES (:doc_id, :clause_number, :clause_title, :title, :content,
                        :page_number, :chapter_title, 'normal', 0,
                        :content_text, :content_html)"""),
            {
                "doc_id": doc_id,
                "clause_number": clause_number,
                "clause_title": seg.get("clause_title", ""),
                "title": seg.get("title", ""),
                "content": content_text,
                "page_number": seg.get("page_number") or 0,
                "chapter_title": seg.get("chapter_title") or chapter_title_number,
                "content_text": content_text,
                "content_html": content_html,
            }
        )
        clause_id_map[clause_number] = result.lastrowid

    # 2. Chunk
    chunker = DocumentChunker(TextChunker(chunk_size=400, chunk_overlap=100))
    chunks = chunker.chunk_document(segments, doc_id, doc_code)

    # 3. Insert chunks
    for chunk in chunks:
        clause_number = chunk.get("clause_number") or ""
        clause_id = clause_id_map.get(clause_number)

        conn.execute(
            text("""INSERT INTO chunks
                (chunk_id, clause_id, doc_id, chunk_index, total_chunks, text, metadata_json)
                VALUES (:chunk_id, :clause_id, :doc_id, :chunk_index, :total_chunks, :text, :metadata)"""),
            {
                "chunk_id": chunk["chunk_id"],
                "clause_id": clause_id,
                "doc_id": doc_id,
                "chunk_index": chunk["chunk_index"],
                "total_chunks": chunk["total_chunks"],
                "text": chunk["text"],
                "metadata": json.dumps({
                    "clause_number": chunk["clause_number"],
                    "clause_title": chunk["clause_title"],
                    "section_path": chunk["section_path"],
                    "chapter_title": chunk["chapter_title"],
                    "page_number": chunk["page_number"],
                    "prev_chunk_id": chunk.get("prev_chunk_id"),
                    "next_chunk_id": chunk.get("next_chunk_id"),
                }, ensure_ascii=False),
            }
        )

    conn.commit()

    # 4. Index chunks in QMD
    if chunks:
        try:
            from app.services.document_indexer import DocumentIndexer
            indexer = DocumentIndexer()
            indexer.remove_document_chunks(doc_code)
            indexer.index_chunks(chunks, doc_code)
            logger.info("Document %d: indexed %d chunks in QMD", doc_id, len(chunks))
        except Exception as e:
            logger.error("Failed to index chunks in QMD for doc %d: %s", doc_id, e)

    return {"clauses": len(segments), "chunks": len(chunks)}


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
        pages_md=getattr(row, "pages_md", None),
        pages_reviewed=getattr(row, "pages_reviewed", 0),
        doc_type=getattr(row, "doc_type", "规范"),
    )



def _table_to_markdown(table) -> str:
    """Convert a python-docx Table to markdown table format."""
    rows = []
    max_cols = 0
    for row in table.rows:
        cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
        max_cols = max(max_cols, len(cells))
        rows.append(cells)
    if not rows:
        return ""
    rows = [r + [""] * (max_cols - len(r)) for r in rows]
    lines = []
    lines.append("| " + " | ".join(rows[0]) + " |")
    lines.append("| " + " | ".join(["---"] * max_cols) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _com_table_to_markdown(table) -> str:
    """Convert a Word COM Table to markdown table format."""
    rows = []
    max_cols = 0
    for row in table.Rows:
        cells = []
        for cell in row.Cells:
            text = cell.Range.Text.strip()
            for marker in ("\r\x07", "\r\x13", "\r", "\n", "\x07"):
                text = text.rstrip(marker)
            text = text.strip().replace("\r", " ").replace("\n", " ")
            cells.append(text)
        max_cols = max(max_cols, len(cells))
        rows.append(cells)
    if not rows:
        return ""
    rows = [r + [""] * (max_cols - len(r)) for r in rows]
    lines = []
    lines.append("| " + " | ".join(rows[0]) + " |")
    lines.append("| " + " | ".join(["---"] * max_cols) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _save_figures_from_glm_ocr(doc_id: int, ocr_results: list[dict]) -> list[list[int]]:
    """Extract and save figure images from GLM-OCR results.

    Returns per-page list of figure IDs: [[id1, id2, ...], [id3, ...], ...].
    """
    conn = get_connection()
    figure_ids_by_page: list[list[int]] = [[] for _ in ocr_results]
    fig_save_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
    fig_save_dir.mkdir(parents=True, exist_ok=True)

    figure_counter = 0
    try:
        for page_idx, page_data in enumerate(ocr_results):
            for fig in page_data.get("figures", []):
                pil_img = fig.get("pil_image")
                if pil_img is None:
                    continue

                label = fig.get("label", "figure")
                if label in ("figure", "image"):
                    figure_type = "figure"
                elif label == "table":
                    figure_type = "table"
                elif label == "equation":
                    figure_type = "formula"
                else:
                    figure_type = "figure"

                figure_counter += 1
                fig_filename = f"{figure_counter}_{label}.jpg"
                fig_path = fig_save_dir / fig_filename
                pil_img.save(str(fig_path), "JPEG", quality=90)

                bbox_norm = fig.get("bbox_norm")
                fig_content = fig.get("content", "")

                result = conn.execute(
                    text("""INSERT INTO figures
                        (doc_id, page_number, bbox_json, caption, image_path, figure_type)
                        VALUES (:doc_id, :page_number, :bbox_json, :caption, :image_path, :figure_type)"""),
                    {
                        "doc_id": doc_id,
                        "page_number": page_idx + 1,
                        "bbox_json": json.dumps(bbox_norm),
                        "caption": fig_content,
                        "image_path": str(fig_path),
                        "figure_type": figure_type,
                    }
                )
                figure_ids_by_page[page_idx].append(result.lastrowid)
            conn.commit()
    finally:
        conn.close()

    return figure_ids_by_page


def _replace_figure_refs(pages_md_list: list[str], figure_ids_by_page: list[list[int]]) -> list[str]:
    """Replace GLM-OCR image references with figure://{id} links.

    GLM-OCR's resolve_image_regions inserts ``![Image {p}-{n}](imgs/cropped_page{p}_idx{n}.jpg)``
    into the per-page markdown. This replaces the Nth such reference on each page
    with ``![figure](figure://{figure_id})`` using the saved figure IDs.

    Args:
        pages_md_list: Per-page markdown strings.
        figure_ids_by_page: Per-page list of figure DB IDs, same length as pages_md_list.

    Returns:
        Updated pages_md_list with image refs replaced.
    """
    pattern = re.compile(r"!\[Image\s+\d+-\d+\]\(imgs/cropped_page\d+_idx\d+\.jpg\)")
    updated = []
    for page_idx, (md, fig_ids) in enumerate(zip(pages_md_list, figure_ids_by_page)):
        if not fig_ids:
            updated.append(md)
            continue

        def _replacer(match, ids=iter(fig_ids)):
            fid = next(ids, None)
            if fid is None:
                return match.group(0)
            return f"![figure](figure://{fid})"

        new_md = pattern.sub(_replacer, md)
        updated.append(new_md)

    return updated


def process_document(doc_id: int, file_path: str):
    """Phase 1: PDF → GLM-OCR → Markdown → save content_md.
    Clause structuring (Phase 2) happens when admin triggers POST /{doc_id}/structure."""
    _set_status(doc_id, "processing")

    # Clean up previous run data
    conn = get_connection()
    try:
        conn.execute(text("DELETE FROM chunks WHERE doc_id = :id"), {"id": doc_id})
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

    ext = os.path.splitext(file_path)[1].lower()
    if ext != ".pdf":
        # 非 PDF 文件：直接读取文本内容，跳过 OCR
        logger.info("文档 %d: 非 PDF 格式 (%s)，直接提取文本", doc_id, ext)
        try:
            text_content = ""
            if ext in (".txt", ".md", ".rtf"):
                with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                    text_content = f.read()
            elif ext == ".docx":
                from docx import Document as DocxDocument
                from docx.oxml.ns import qn
                docx_doc = DocxDocument(file_path)
                body = docx_doc.element.body
                parts = []
                p_idx = 0
                t_idx = 0
                for child in body:
                    if child.tag == qn("w:p"):
                        if p_idx < len(docx_doc.paragraphs):
                            ptext = docx_doc.paragraphs[p_idx].text
                            if ptext.strip():
                                parts.append(ptext)
                        p_idx += 1
                    elif child.tag == qn("w:tbl"):
                        if t_idx < len(docx_doc.tables):
                            md = _table_to_markdown(docx_doc.tables[t_idx])
                            if md:
                                parts.append(md)
                        t_idx += 1
                text_content = "\n\n".join(parts)
            elif ext in (".xlsx", ".xls"):
                from openpyxl import load_workbook
                wb = load_workbook(file_path, read_only=True, data_only=True)
                cells = []
                for ws in wb.worksheets:
                    for row in ws.iter_rows(values_only=True):
                        cells.extend(str(c) for c in row if c is not None)
                text_content = "\n".join(cells)
                wb.close()
            elif ext == ".doc":
                # 使用 MS Word COM 提取旧版 .doc 文件文本（含表格）
                import pythoncom
                import win32com.client
                pythoncom.CoInitialize()
                try:
                    word = win32com.client.DispatchEx("Word.Application")
                    word.Visible = False
                    word.DisplayAlerts = False
                    try:
                        wdoc = word.Documents.Open(file_path, ReadOnly=True)
                        full_text = wdoc.Content.Text

                        # 将表格替换为 Markdown 表格格式
                        tables_info = []
                        for table in wdoc.Tables:
                            flat = table.Range.Text
                            md = _com_table_to_markdown(table)
                            if flat and md:
                                tables_info.append((flat, md))

                        for flat, md in reversed(tables_info):
                            idx = full_text.rfind(flat)
                            if idx >= 0:
                                full_text = (
                                    full_text[:idx]
                                    + "\n" + md + "\n"
                                    + full_text[idx + len(flat):]
                                )

                        text_content = full_text
                        wdoc.Close()
                    finally:
                        word.Quit()
                    text_content = text_content.replace("\r", "\n")
                finally:
                    pythoncom.CoUninitialize()
            else:
                # ppt/pptx 等暂不支持文本提取，保存为空
                text_content = ""
        except Exception as e:
            logger.warning("文档 %d: 文本提取失败: %s", doc_id, e)
            text_content = ""

        total_pages = 1 if text_content.strip() else 0
        parts = []
        if text_content.strip():
            parts.append(f"<!-- page=1 -->\n\n{text_content.strip()}")
        content_md = "\n\n".join(parts)

        page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
        page_img_dir.mkdir(parents=True, exist_ok=True)

        # 生成页面预览图（文本渲染为图片，供前端"查看原图"使用）
        if text_content.strip():
            _render_text_to_image(text_content, str(page_img_dir / "1.jpg"))

        logger.info("文档 %d: 文本提取完成, %d 字符", doc_id, len(text_content))
        conn = get_connection()
        try:
            conn.execute(
                text("UPDATE documents SET page_count = :pc, pages_total = :pt, pages_processed = :pp, "
                     "content_md = :md WHERE id = :id"),
                {"pc": total_pages, "pt": total_pages, "pp": total_pages, "md": content_md, "id": doc_id}
            )

            # 写盘到 standards/{code_norm}/{code_norm}.md
            row = conn.execute(
                text("SELECT code FROM documents WHERE id = :id"), {"id": doc_id}
            ).fetchone()
            doc_code = (row.code if row else None) or f"DOC-{doc_id}"
            code_norm = normalize_code(doc_code)
            doc_dir = config.STANDARDS_DIR / code_norm
            doc_dir.mkdir(parents=True, exist_ok=True)
            md_path = doc_dir / f"{code_norm}.md"
            md_path.write_text(content_md, encoding="utf-8")
            conn.execute(
                text("UPDATE documents SET code_normalized = :code, md_path = :path WHERE id = :id"),
                {"code": code_norm, "path": str(md_path), "id": doc_id}
            )
            conn.commit()
            logger.info("文档 %d: md 已写盘 %s", doc_id, md_path)
        finally:
            conn.close()
        _set_status(doc_id, "done")
        return

    # PDF pipeline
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

    ## GLM-OCR — 首次调用自动下载模型，失败则向上传播
    logger.info("文档 %d: 使用 GLM-OCR …", doc_id)
    from app.services.glm_ocr_service import convert_images_to_markdown
    page_paths = [str(page_img_dir / f"{i+1}.jpg") for i in range(total_pages)]
    ocr_results = convert_images_to_markdown(page_paths)
    logger.info("文档 %d: GLM-OCR 完成, 共 %d 页", doc_id, len(ocr_results))

    # Extract markdown list
    pages_md_list = [p.get("markdown", "") for p in ocr_results]

    # Save figures to disk and DB — returns per-page figure IDs
    figure_ids_by_page = _save_figures_from_glm_ocr(doc_id, ocr_results)
    total_figures = sum(len(ids) for ids in figure_ids_by_page)
    if total_figures > 0:
        logger.info("文档 %d: 保存 %d 个图形区域", doc_id, total_figures)
        # Replace GLM-OCR image refs with figure://{id} refs
        pages_md_list = _replace_figure_refs(pages_md_list, figure_ids_by_page)

    # Build page_map (1-based index — entity page numbers no longer captured)
    page_map = {str(i): i for i in range(1, total_pages + 1)}

    # Build initial content_md from pages so it's available immediately
    parts = []
    for i, page_md in enumerate(pages_md_list):
        content = page_md if isinstance(page_md, str) else ""
        if content and content.strip():
            parts.append(f"<!-- page={i+1} -->\n\n{content.strip()}")
    content_md = "\n\n".join(parts)

    # Save per-page markdown to DB (pages_md as JSON array)
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE documents SET pages_md = :pages_md, content_md = :content_md, "
                 "md_status = 'pending', page_count = :count, page_map = :page_map WHERE id = :id"),
            {"pages_md": json.dumps(pages_md_list, ensure_ascii=False),
             "content_md": content_md,
             "count": total_pages,
             "page_map": json.dumps(page_map), "id": doc_id}
        )
        conn.commit()
        logger.info("文档 %d: 保存 %d 页 Markdown, md_status=pending",
                     doc_id, len(pages_md_list))

        row = conn.execute(
            text("SELECT code FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        doc_code = (row.code if row else None) or f"DOC-{doc_id}"
        code_norm = normalize_code(doc_code)
        doc_dir = config.STANDARDS_DIR / code_norm
        doc_dir.mkdir(parents=True, exist_ok=True)
        ocr_md_path = doc_dir / f"{code_norm}.md"
        ocr_md_path.write_text(content_md, encoding="utf-8")
        conn.execute(
            text("UPDATE documents SET code_normalized = :code, md_path = :path WHERE id = :id"),
            {"code": code_norm, "path": str(ocr_md_path), "id": doc_id}
        )
        conn.commit()
        logger.info("文档 %d: OCR md 已写盘 %s", doc_id, ocr_md_path)
    finally:
        conn.close()

    _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)


async def structure_document_clauses(doc_id: int, require_reviewed: bool = True):
    """Phase 2: Trigger DeepSeek structuring on reviewed markdown. Called by admin or background task."""
    from app.services.llm_service import structure_document, compute_md_offsets

    conn = get_connection()
    try:
        if require_reviewed:
            row = conn.execute(
                text("SELECT content_md, code, code_normalized FROM documents WHERE id = :id AND md_status = 'reviewed'"),
                {"id": doc_id}
            ).fetchone()
        else:
            row = conn.execute(
                text("SELECT content_md, code, code_normalized FROM documents WHERE id = :id"),
                {"id": doc_id}
            ).fetchone()
        if not row or not row.content_md:
            raise ValueError("Document not found or markdown not reviewed yet")

        content_md = row.content_md
        doc_code = row.code_normalized or normalize_code(row.code or f"DOC-{doc_id}")
        clauses = await structure_document(content_md)
        clauses = compute_md_offsets(clauses, content_md)

        # Clear old data before re-structuring
        _clear_doc_search_data(conn, doc_id, doc_code)

        inserted = 0
        for clause in clauses:
            clause_number = clause.get("clause_number", "") or ""
            parts = clause_number.split(".")
            chapter_title = "0" if len(parts) <= 1 else ".".join(parts[:-1])

            content_text = clause.get("content", "")
            md_off = clause.get("md_offset", 0)
            md_len = clause.get("md_length", 0)
            content_html = None
            if md_off is not None and md_len and md_len > 0:
                raw = content_md[md_off:md_off + md_len]
                if _has_html_table(raw):
                    content_html = raw

            conn.execute(
                text("""INSERT INTO clauses
                    (doc_id, clause_number, clause_title, content, clause_type,
                     page_number, keywords, chapter_title, md_offset, md_length, is_corrected,
                     content_text, content_html)
                    VALUES (:doc_id, :clause_number, :clause_title, :content,
                            :clause_type, :page_number, :keywords,
                            :chapter_title, :md_offset, :md_length, 0,
                            :content_text, :content_html)"""),
                {
                    "doc_id": doc_id,
                    "clause_number": clause_number,
                    "clause_title": clause.get("title", ""),
                    "content": content_text,
                    "clause_type": "normal",
                    "page_number": clause.get("page", 0),
                    "keywords": json.dumps(clause.get("keywords", []), ensure_ascii=False),
                    "chapter_title": chapter_title,
                    "md_offset": clause.get("md_offset", 0),
                    "md_length": clause.get("md_length", 0),
                    "content_text": content_text,
                    "content_html": content_html,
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

        # Build chunks and QMD index
        if inserted > 0:
            try:
                # Convert DeepSeek clauses to segment format for chunker
                segments = []
                for c in clauses:
                    cn = c.get("clause_number", "") or ""
                    parts = cn.split(".")
                    ct = "0" if len(parts) <= 1 else ".".join(parts[:-1])
                    segments.append({
                        "clause_number": cn,
                        "clause_title": c.get("title", ""),
                        "title": f"{cn} {c.get('title', '')}".strip(),
                        "content": c.get("content", ""),
                        "page_number": c.get("page", 0),
                        "section_path": ct,
                        "chapter_title": ct,
                    })
                stats = _insert_clauses_and_chunks(conn, doc_id, doc_code, segments)
                logger.info("Document %d: chunked into %d chunks", doc_id, stats["chunks"])
            except Exception as chunk_err:
                logger.error("Failed to build chunks for doc %d: %s", doc_id, chunk_err)

        return {"message": f"Structured {inserted} clauses", "total": inserted}
    except Exception:
        conn.rollback()
        conn.execute(
            text("UPDATE documents SET md_status = 'failed' WHERE id = :id"),
            {"id": doc_id}
        )
        conn.commit()
        raise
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
                return {"field": "code", "message": f"文档编号已存在 (文档: {row.title})"}
        row = conn.execute(
            text("SELECT id, code FROM documents WHERE title = :title"),
            {"title": title}
        ).fetchone()
        if row:
            return {"field": "title", "message": f"文档名称已存在 (编号: {row.code or 'N/A'})"}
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
    doc_type: str = Form("规范"),
    user: dict = Depends(require_admin)
):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件格式，支持：{', '.join(sorted(_ALLOWED_EXTENSIONS))}")

    if doc_type not in _DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"无效的文档类型，可选：{', '.join(sorted(_DOC_TYPES))}")

    if doc_type == "规范" and not _CODE_PATTERN.match(code):
        raise HTTPException(status_code=400, detail="规范编号格式不正确，示例：GB/T 7929-2017")
    if doc_type == "规范" and not code.strip():
        raise HTTPException(status_code=400, detail="文档编号不能为空")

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
        text("INSERT INTO documents (title, code, description, filename, file_path, file_hash, doc_type) VALUES (:title, :code, :description, :filename, :file_path, :file_hash, :doc_type)"),
        {"title": title, "code": code, "description": description, "filename": filename, "file_path": file_path, "file_hash": file_hash, "doc_type": doc_type}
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
        created_at="",
        doc_type=doc_type
    )


@router.post("/upload/batch")
async def upload_documents_batch(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    user: dict = Depends(require_admin)
):
    """批量上传多个文档文件。每个文件的标题使用文件名（去掉后缀）。"""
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


@router.get("/{doc_id}/figures")
def list_figures(doc_id: int, user: dict = Depends(get_current_user)):
    """List all figures for a document."""
    conn = get_connection()
    rows = conn.execute(
        text("""SELECT id, doc_id, page_number, bbox_json, caption, image_path, figure_type, created_at
                FROM figures WHERE doc_id = :doc_id ORDER BY page_number, id"""),
        {"doc_id": doc_id}
    ).fetchall()
    conn.close()
    return [{
        "id": r.id,
        "doc_id": r.doc_id,
        "page_number": r.page_number,
        "caption": r.caption or "",
        "figure_type": r.figure_type,
        "image_url": f"/api/documents/{doc_id}/figure/{r.id}",
    } for r in rows]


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

from app.schemas.schemas import ClauseUpdateRequest, MdUpdateRequest, ReviewStateUpdate, PagesMdRequest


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
                _rebuild_clause_chunks(conn, clause_id, updates["content"])

        return {"message": "Clause updated", "fields": list(updates.keys())}
    finally:
        conn.close()


def _rebuild_clause_chunks(conn, clause_id: int, new_content: str):
    """Rebuild chunks for a single updated clause."""
    from app.services.chunker import TextChunker

    row = conn.execute(
        text("""SELECT c.doc_id, d.code_normalized
                FROM clauses c JOIN documents d ON c.doc_id = d.id
                WHERE c.id = :id"""),
        {"id": clause_id}
    ).fetchone()
    if not row or not row.code_normalized:
        return

    doc_id = row.doc_id
    doc_code = row.code_normalized

    # Delete old chunks for this clause
    conn.execute(
        text("DELETE FROM chunks WHERE clause_id = :id"),
        {"id": clause_id}
    )
    conn.commit()

    # Re-chunk the new content
    chunker = TextChunker(chunk_size=400, chunk_overlap=100)
    texts = chunker.split_text(new_content)
    if not texts:
        return

    # Get clause metadata
    clause_row = conn.execute(
        text("SELECT clause_number, clause_title FROM clauses WHERE id = :id"),
        {"id": clause_id}
    ).fetchone()
    clause_number = clause_row.clause_number if clause_row else ""
    clause_title = clause_row.clause_title if clause_row else ""

    # Insert new chunks
    import re as _re
    safe_clause = _re.sub(r"[^\w\-]", "_", clause_number or "noclause")
    new_chunks = []
    for i, text in enumerate(texts):
        chunk_id = f"{doc_code}__{safe_clause}__upd_{clause_id}_{i}"
        conn.execute(
            text("""INSERT INTO chunks
                (chunk_id, clause_id, doc_id, chunk_index, total_chunks, text, metadata_json)
                VALUES (:chunk_id, :clause_id, :doc_id, :chunk_index, :total_chunks, :text, :metadata)"""),
            {
                "chunk_id": chunk_id,
                "clause_id": clause_id,
                "doc_id": doc_id,
                "chunk_index": i,
                "total_chunks": len(texts),
                "text": text,
                "metadata": json.dumps({
                    "clause_number": clause_number,
                    "clause_title": clause_title,
                }, ensure_ascii=False),
            }
        )
        new_chunks.append({"chunk_id": chunk_id, "text": text})
    conn.commit()

    # Update QMD index
    try:
        from app.services.document_indexer import DocumentIndexer
        indexer = DocumentIndexer()
        # Remove old chunks for this clause from QMD (best-effort by prefix)
        for chunk in new_chunks:
            doc_id_qmd = f"{doc_code}__{chunk['chunk_id']}"
            try:
                indexer.remove_document(doc_id_qmd)
            except Exception:
                pass
        # Index new chunks
        for chunk in new_chunks:
            indexer.index_document(
                code=f"{doc_code}__{chunk['chunk_id']}",
                md_path=None,
                metadata={"doc_code": doc_code, "chunk_id": chunk["chunk_id"]}
            )
    except Exception:
        logger.warning("Failed to update QMD for clause %d", clause_id, exc_info=True)


@router.delete("/clauses/{clause_id}")
def delete_clause(clause_id: int, user: dict = Depends(require_admin)):
    """Delete a single clause (e.g. blank page noise)."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, doc_id FROM clauses WHERE id = :id"), {"id": clause_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Clause not found")
        # chunks have ON DELETE CASCADE with clause_id
        conn.execute(
            text("DELETE FROM clauses WHERE id = :id"), {"id": clause_id}
        )
        conn.commit()

        # Best-effort: remove orphaned QMD chunks for this doc
        try:
            from app.services.document_indexer import DocumentIndexer
            doc_row = conn.execute(
                text("SELECT code_normalized FROM documents WHERE id = :id"),
                {"id": row.doc_id}
            ).fetchone()
            if doc_row and doc_row.code_normalized:
                indexer = DocumentIndexer()
                indexer.remove_document_chunks(doc_row.code_normalized)
        except Exception:
            pass

        return {"message": "Clause deleted"}
    finally:
        conn.close()


@router.post("/{doc_id}/rebuild-vectors")
def rebuild_vectors(doc_id: int, user: dict = Depends(require_admin)):
    """从已结构化的条款数据重建 chunk 索引和 QMD 索引，无需重新调用 DeepSeek。"""
    conn = get_connection()
    try:
        # 获取文档信息和 clauses
        doc_row = conn.execute(
            text("SELECT code, code_normalized FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not doc_row:
            raise HTTPException(status_code=404, detail="Document not found")

        doc_code = doc_row.code_normalized or normalize_code(doc_row.code or f"DOC-{doc_id}")

        clause_rows = conn.execute(
            text("""SELECT clause_number, clause_title, content, content_text,
                           page_number, chapter_title
                    FROM clauses WHERE doc_id = :doc_id"""),
            {"doc_id": doc_id}
        ).fetchall()
        if not clause_rows:
            raise HTTPException(status_code=400, detail="该文档暂无结构化条款数据")

        # 清理旧数据
        _clear_doc_search_data(conn, doc_id, doc_code)

        # 将 clauses 转换为 segments 格式
        segments = []
        for r in clause_rows:
            cn = r.clause_number or ""
            parts = cn.split(".") if cn else []
            ct = "0" if len(parts) <= 1 else ".".join(parts[:-1])
            segments.append({
                "clause_number": cn,
                "clause_title": r.clause_title or "",
                "title": f"{cn} {r.clause_title or ''}".strip(),
                "content": r.content_text or r.content or "",
                "page_number": r.page_number or 0,
                "section_path": ct,
                "chapter_title": ct,
            })

        # 重新分块并索引
        stats = _insert_clauses_and_chunks(conn, doc_id, doc_code, segments)

        logger.info("Document %d: rebuilt %d chunks in QMD", doc_id, stats["chunks"])
        return {
            "message": f"已为 {stats['clauses']} 条条款重建 {stats['chunks']} 个 chunk 索引",
            "clauses": stats["clauses"],
            "chunks": stats["chunks"],
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Rebuild vectors failed for doc %d", doc_id)
        raise HTTPException(status_code=500, detail=f"重建失败: {str(e)}")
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

        # Delete clauses (chunks cascade), figures, and document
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


@router.post("/{doc_id}/extract-figures")
def extract_figures(doc_id: int, background_tasks: BackgroundTasks,
                    user: dict = Depends(require_admin), check: bool = False):
    """Re-run GLM-OCR on existing page images to extract figures.

    If ``check=true``, only return the existing figure count without starting extraction.
    """
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, title FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        # Check if figures already exist
        existing = conn.execute(
            text("SELECT COUNT(*) FROM figures WHERE doc_id = :id"),
            {"id": doc_id}
        ).scalar() or 0

        if check:
            return {"existing_figures": existing}

        page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
        if not page_img_dir.exists():
            raise HTTPException(status_code=400, detail="Page images not found — reprocess the document first")

        page_files = sorted(
            [str(f) for f in page_img_dir.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png")],
            key=lambda p: int(Path(p).stem)
        )
        if not page_files:
            raise HTTPException(status_code=400, detail="No page images found")

        # Clear existing figures for this document
        conn.execute(text("DELETE FROM figures WHERE doc_id = :id"), {"id": doc_id})
        conn.commit()
    finally:
        conn.close()

    # Clean up figure image directory
    fig_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
    if fig_dir.exists():
        shutil.rmtree(fig_dir, ignore_errors=True)

    # Run GLM-OCR on page images in background (MaaS API is slow per page)
    background_tasks.add_task(_run_figure_extraction, doc_id, page_files)
    logger.info("文档 %d: 图形提取已加入后台任务 (%d 页, 原图形 %d 个)",
                doc_id, len(page_files), existing)

    return {"message": "Figure extraction started in background", "status": "processing",
            "existing_figures": existing}


def _run_figure_extraction(doc_id: int, page_files: list[str]):
    """Run GLM-OCR and save figures (called as background task).

    Also updates the existing ``pages_md`` with replaced figure refs.
    """
    logger.info("文档 %d: 开始后台图形提取 (%d 页)", doc_id, len(page_files))
    try:
        from app.services.glm_ocr_service import convert_images_to_markdown
        ocr_results = convert_images_to_markdown(page_files)
        figure_ids_by_page = _save_figures_from_glm_ocr(doc_id, ocr_results)
        total_figures = sum(len(ids) for ids in figure_ids_by_page)
        logger.info("文档 %d: 后台图形提取完成, 共 %d 个", doc_id, total_figures)

        if total_figures == 0:
            return

        # Update existing pages_md with figure refs
        conn = get_connection()
        try:
            row = conn.execute(
                text("SELECT pages_md FROM documents WHERE id = :id"), {"id": doc_id}
            ).fetchone()
            if row and row.pages_md:
                pages_md_list = json.loads(row.pages_md)
                if len(pages_md_list) == len(figure_ids_by_page):
                    pages_md_list = _replace_figure_refs(pages_md_list, figure_ids_by_page)
                    conn.execute(
                        text("UPDATE documents SET pages_md = :md WHERE id = :id"),
                        {"md": json.dumps(pages_md_list, ensure_ascii=False), "id": doc_id}
                    )
                    conn.commit()
                    logger.info("文档 %d: pages_md 已更新图形引用", doc_id)
        finally:
            conn.close()
    except Exception:
        logger.exception("文档 %d: 后台图形提取失败", doc_id)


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


@router.get("/{doc_id}/standards-md")
def read_standards_md(doc_id: int, user: dict = Depends(require_admin)):
    """读取 standards/{code}/{code}.md 内容。供左右对照阅读器使用。"""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT code, code_normalized, md_path, content_md FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        code_norm = row.code_normalized or normalize_code(row.code or f"DOC-{doc_id}")
        md_path = Path(row.md_path) if row.md_path else (config.STANDARDS_DIR / code_norm / f"{code_norm}.md")

        if md_path.exists():
            content_md = md_path.read_text(encoding="utf-8")
        else:
            content_md = row.content_md or ""

        return {
            "doc_id": doc_id,
            "code_normalized": code_norm,
            "md_path": str(md_path),
            "content_md": content_md,
        }
    finally:
        conn.close()


@router.put("/{doc_id}/standards-md")
def write_standards_md(doc_id: int, req: MdUpdateRequest, user: dict = Depends(require_admin)):
    """覆盖写盘 standards/{code}/{code}.md 并同步 content_md。不触发结构化或索引重建。"""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT code, code_normalized FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")

        code_norm = row.code_normalized or normalize_code(row.code or f"DOC-{doc_id}")
        doc_dir = config.STANDARDS_DIR / code_norm
        doc_dir.mkdir(parents=True, exist_ok=True)
        md_path = doc_dir / f"{code_norm}.md"
        md_path.write_text(req.content_md, encoding="utf-8")

        conn.execute(
            text("UPDATE documents SET content_md = :md, code_normalized = :code, md_path = :path WHERE id = :id"),
            {"md": req.content_md, "code": code_norm, "path": str(md_path), "id": doc_id}
        )
        conn.commit()
        return {"message": "Saved", "md_path": str(md_path), "bytes": len(req.content_md.encode("utf-8"))}
    finally:
        conn.close()


@router.put("/{doc_id}/pages-md")
def save_pages_md(doc_id: int, req: PagesMdRequest, user: dict = Depends(require_admin)):
    """Save edited per-page markdown array (JSON)."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        conn.execute(
            text("UPDATE documents SET pages_md = :md WHERE id = :id"),
            {"md": req.pages_md, "id": doc_id}
        )
        conn.commit()
        return {"message": "Pages markdown saved"}
    finally:
        conn.close()


def _run_structure_task(doc_id: int):
    """Synchronous wrapper to run async structure_document_clauses in a background thread."""
    try:
        asyncio.run(structure_document_clauses(doc_id, require_reviewed=False))
    except Exception as e:
        logger.error("Background structure task failed for doc %d: %s", doc_id, e)


@router.post("/{doc_id}/merge-pages")
async def merge_pages(doc_id: int, background_tasks: BackgroundTasks,
                      user: dict = Depends(require_admin)):
    """Merge reviewed per-page markdown into content_md,
    set md_status='structuring', then trigger DeepSeek structuring in background."""
    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT pages_md FROM documents WHERE id = :id"), {"id": doc_id}
        ).fetchone()
        if not row or not row.pages_md:
            raise HTTPException(status_code=400, detail="No pages_md data found")

        pages_md_list = json.loads(row.pages_md)

        # Normalise: support both [{content,checked},...] and ["string",...] formats
        def _extract_content(item):
            if isinstance(item, dict):
                return item.get("content", "")
            return item if isinstance(item, str) else ""

        # Concatenate with page markers
        parts = []
        for i, page_md in enumerate(pages_md_list):
            content = _extract_content(page_md)
            if content and content.strip():
                parts.append(f"<!-- page={i+1} -->\n\n{content.strip()}")

        content_md = "\n\n".join(parts)

        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'structuring', "
                 "pages_reviewed = :reviewed WHERE id = :id"),
            {"md": content_md, "id": doc_id, "reviewed": len(pages_md_list)}
        )
        conn.commit()
    finally:
        conn.close()

    # Trigger structuring in background
    background_tasks.add_task(_run_structure_task, doc_id)
    return {"message": "结构化已启动，正在后台处理中..."}


@router.post("/{doc_id}/split-local")
def split_document_local(doc_id: int, user: dict = Depends(require_admin)):
    """本地章节拆分：从 content_md 按 Markdown 标题切分，替代 DeepSeek API 结构化。"""
    from app.services.clause_splitter import split_by_headings
    from app.services.vector_service import embed_texts

    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, content_md, code FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        if not row.content_md:
            raise HTTPException(status_code=400, detail="Document has no content_md")

        content_md = row.content_md
        doc_code = row.code or f"DOC-{doc_id}"
        code_norm = normalize_code(doc_code)

        # 1. Clear old data
        _clear_doc_search_data(conn, doc_id, code_norm)

        # 2. Local split
        segments = split_by_headings(content_md)
        if not segments:
            raise HTTPException(status_code=400, detail="No clauses found in content_md")

        # 3. Insert clauses + chunks + QMD index
        stats = _insert_clauses_and_chunks(conn, doc_id, code_norm, segments)

        # 4. Update status
        conn.execute(
            text("UPDATE documents SET md_status = 'done' WHERE id = :id"),
            {"id": doc_id}
        )
        conn.commit()

        return {
            "message": f"本地拆分完成，共 {stats['clauses']} 条条款，{stats['chunks']} 个 chunk",
            "total": stats["clauses"],
            "chunks": stats["chunks"],
            "method": "local_split"
        }

    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("Local split failed for doc %d", doc_id)
        raise HTTPException(status_code=500, detail=f"Local split failed: {str(e)}")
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


@router.post("/{doc_id}/upload-reviewed-md")
async def upload_reviewed_md(
    doc_id: int,
    file: UploadFile = File(...),
    user: dict = Depends(require_admin)
):
    """上传线下评审后的 md，覆盖 OCR md 并重新按标题拆分 clauses + 重建向量。"""
    if not file.filename or not file.filename.lower().endswith(".md"):
        raise HTTPException(status_code=400, detail="仅支持 .md 文件")

    raw = await file.read()
    try:
        content_md = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="文件必须为 UTF-8 编码")

    conn = get_connection()
    try:
        row = conn.execute(
            text("SELECT id, code, code_normalized, status FROM documents WHERE id = :id"),
            {"id": doc_id}
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        if row.status == "indexed":
            raise HTTPException(
                status_code=409,
                detail="文档已终审入库（status=indexed），无法再次上传评审 md"
            )

        code_norm = row.code_normalized or normalize_code(row.code or f"DOC-{doc_id}")
        doc_dir = config.STANDARDS_DIR / code_norm
        doc_dir.mkdir(parents=True, exist_ok=True)
        md_path = doc_dir / f"{code_norm}.md"
        md_path.write_text(content_md, encoding="utf-8")

        conn.execute(
            text("""UPDATE documents
                    SET content_md = :md, code_normalized = :code,
                        md_path = :path, md_status = 'reviewed'
                    WHERE id = :id"""),
            {"md": content_md, "code": code_norm, "path": str(md_path), "id": doc_id}
        )
        conn.commit()

        from app.services.clause_splitter import split_by_headings

        segments = split_by_headings(content_md)
        if not segments:
            raise HTTPException(status_code=400, detail="md 中未找到任何章节标题")

        # 清理旧数据 + 插入 clauses/chunks + QMD 索引
        _clear_doc_search_data(conn, doc_id, code_norm)
        stats = _insert_clauses_and_chunks(conn, doc_id, code_norm, segments)

        return {
            "message": f"已导入评审 md，重拆分 {stats['clauses']} 条条款，{stats['chunks']} 个 chunk",
            "total": stats["clauses"],
            "chunks": stats["chunks"],
            "md_path": str(md_path),
        }
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("upload-reviewed-md failed for doc %d", doc_id)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
