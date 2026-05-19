import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from app import config
from app.database import get_connection
from app.services.glm_ocr_service import convert_images_to_markdown

logger = logging.getLogger(__name__)


def normalize_code(code: str) -> str:
    return code.replace("/", "-").replace(" ", "-").replace("\\", "-")


class OcrPipeline:
    """OCR 处理流水线，状态机驱动。"""

    STAGES = ["render", "ocr", "split", "review", "index"]

    def __init__(self):
        self.standards_dir = config.STANDARDS_DIR
        self.page_images_dir = config.PAGE_IMAGES_DIR
        self.max_retries = config.OCR_MAX_RETRIES
        self.retry_delay_base = config.OCR_RETRY_DELAY_BASE

    def process(self, doc_id: int) -> bool:
        """执行完整 OCR 流水线。"""
        self._update_doc_status(doc_id, "processing")
        self._log_job(doc_id, "render", "running")

        try:
            # 1. 获取文档信息
            doc = self._get_document(doc_id)
            if not doc or not doc.file_path:
                raise ValueError(f"Document {doc_id} not found or has no file")

            pdf_path = Path(doc.file_path)
            if not pdf_path.exists():
                raise FileNotFoundError(f"PDF not found: {pdf_path}")

            # 2. 渲染页面
            image_paths = self._render_pages(pdf_path, doc_id)
            self._log_job(doc_id, "render", "success")

            # 3. OCR 识别
            self._log_job(doc_id, "ocr", "running")
            markdown = self._ocr_with_retry(image_paths)
            self._log_job(doc_id, "ocr", "success")

            # 4. 保存 Markdown
            code_normalized = normalize_code(doc.code or f"DOC-{doc_id}")
            md_path = self._save_markdown(doc_id, code_normalized, markdown)
            self._update_doc_status(doc_id, "markdown_ready", code_normalized=code_normalized, md_path=str(md_path))

            # 5. 章节拆分
            self._log_job(doc_id, "split", "running")
            clauses = self._split_clauses(markdown, doc_id, code_normalized)
            self._save_clauses(doc_id, clauses)
            self._log_job(doc_id, "split", "success")

            self._update_doc_status(doc_id, "splitting")
            return True

        except Exception as e:
            logger.exception("OCR pipeline failed for doc %s", doc_id)
            self._update_doc_status(doc_id, "failed", error_message=str(e))
            self._log_job(doc_id, "render" if "ocr" not in str(e) else "ocr", "failed", str(e))
            return False

    def _render_pages(self, pdf_path: Path, doc_id: int) -> List[Path]:
        import fitz  # PyMuPDF
        doc = fitz.open(str(pdf_path))
        image_paths = []
        doc_images_dir = self.page_images_dir / str(doc_id)
        doc_images_dir.mkdir(parents=True, exist_ok=True)

        for i in range(len(doc)):
            page = doc.load_page(i)
            pix = page.get_pixmap(dpi=config.OCR_DPI)
            img_path = doc_images_dir / f"page_{i+1:03d}.jpg"
            pix.save(str(img_path))
            image_paths.append(img_path)

        return image_paths

    def _ocr_with_retry(self, image_paths: List[Path]) -> str:
        last_error = None
        for attempt in range(self.max_retries):
            try:
                results = convert_images_to_markdown([str(p) for p in image_paths])
                pages = [r["markdown"] for r in results]
                return "\n\n".join(pages)
            except Exception as e:
                last_error = e
                logger.warning("OCR attempt %d failed: %s", attempt + 1, e)
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay_base * (2 ** attempt))
        raise last_error

    def _save_markdown(self, doc_id: int, code: str, markdown: str) -> Path:
        doc_dir = self.standards_dir / code
        doc_dir.mkdir(parents=True, exist_ok=True)
        md_path = doc_dir / f"{code}.md"
        md_path.write_text(markdown, encoding="utf-8")
        return md_path

    def _split_clauses(self, markdown: str, doc_id: int, code: str) -> List[dict]:
        # 简单实现：按二级标题切分
        clauses = []
        lines = markdown.split("\n")
        current_clause = None
        content_lines = []

        for line in lines:
            if line.startswith("## "):
                if current_clause:
                    clauses.append({
                        "clause_number": self._extract_clause_number(current_clause),
                        "chapter_title": current_clause.replace("## ", "").strip(),
                        "content": "\n".join(content_lines).strip(),
                        "page_number": None,
                    })
                current_clause = line
                content_lines = []
            elif current_clause:
                content_lines.append(line)

        if current_clause:
            clauses.append({
                "clause_number": self._extract_clause_number(current_clause),
                "chapter_title": current_clause.replace("## ", "").strip(),
                "content": "\n".join(content_lines).strip(),
                "page_number": None,
            })

        return clauses

    def _extract_clause_number(self, heading: str) -> Optional[str]:
        match = re.search(r"^(?:#+\s+)([\d.]+)", heading)
        return match.group(1) if match else None

    def _save_clauses(self, doc_id: int, clauses: List[dict]):
        from sqlalchemy import text
        conn = get_connection()
        try:
            for clause in clauses:
                conn.execute(
                    text("""
                        INSERT INTO clauses (doc_id, clause_number, chapter_title, content, page_number, clause_type)
                        VALUES (:doc_id, :clause_number, :chapter_title, :content, :page_number, 'normal')
                    """),
                    {
                        "doc_id": doc_id,
                        "clause_number": clause["clause_number"],
                        "chapter_title": clause["chapter_title"],
                        "content": clause["content"],
                        "page_number": clause["page_number"],
                    }
                )
            conn.commit()
        finally:
            conn.close()

    def _get_document(self, doc_id: int):
        from sqlalchemy import text
        conn = get_connection()
        try:
            row = conn.execute(
                text("SELECT id, code, file_path FROM documents WHERE id = :id"),
                {"id": doc_id}
            ).fetchone()
            return row
        finally:
            conn.close()

    def _update_doc_status(self, doc_id: int, status: str, code_normalized: str = None, md_path: str = None, error_message: str = None):
        from sqlalchemy import text
        conn = get_connection()
        try:
            updates = ["status = :status"]
            params = {"id": doc_id, "status": status}
            if code_normalized:
                updates.append("code_normalized = :code_normalized")
                params["code_normalized"] = code_normalized
            if md_path:
                updates.append("md_path = :md_path")
                params["md_path"] = md_path
            if error_message:
                updates.append("error_message = :error_message")
                params["error_message"] = error_message

            sql = f"UPDATE documents SET {', '.join(updates)} WHERE id = :id"
            conn.execute(text(sql), params)
            conn.commit()
        finally:
            conn.close()

    def _log_job(self, doc_id: int, stage: str, status: str, error_message: str = None):
        from sqlalchemy import text
        conn = get_connection()
        try:
            conn.execute(
                text("""
                    INSERT INTO ocr_jobs (doc_id, stage, status, error_message, started_at, completed_at)
                    VALUES (:doc_id, :stage, :status, :error_message, :started_at, :completed_at)
                """),
                {
                    "doc_id": doc_id,
                    "stage": stage,
                    "status": status,
                    "error_message": error_message,
                    "started_at": datetime.now() if status == "running" else None,
                    "completed_at": datetime.now() if status != "running" else None,
                }
            )
            conn.commit()
        finally:
            conn.close()
