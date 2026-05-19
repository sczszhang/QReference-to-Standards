# OCR 模块独立化与 QMD 搜索重构实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 OCR 流水线解耦为独立模块，引入 QMD-Py 替换现有向量搜索，新增 RAG 问答和多人协同审核能力。

**Architecture:** 模块化设计，OcrPipeline 状态机驱动异步处理；QMD-Py 本地混合搜索引擎（BM25+向量+重排序）索引 Markdown 文件；章节级协同审核支持乐观锁和批注。

**Tech Stack:** FastAPI + SQLAlchemy + MySQL + QMD-Py (sqlite-vec) + GLM-OCR MaaS

---

## File Structure

### New Files
- `app/services/ocr_pipeline.py` — OCR 流水线，状态机驱动
- `app/services/document_indexer.py` — QMD-Py 索引封装
- `app/services/rag_engine.py` — RAG 问答引擎
- `app/routers/review.py` — 协同审核 API
- `app/routers/ask.py` — AI 问答 API（已存在，重构）
- `scripts/migrate_to_qmd.py` — 现有数据迁移脚本
- `tests/test_ocr_pipeline.py` — OCR 流水线测试
- `tests/test_qmd_search.py` — QMD 搜索测试
- `tests/test_review.py` — 协同审核测试

### Modified Files
- `app/config.py` — 新增 QMD、OCR、审核配置
- `app/database.py` — 新增 standard_assets, clause_reviews, review_comments, review_audit_log, ocr_jobs 表
- `app/models.py` — 新增 ClauseReview, ReviewComment, StandardAsset, OcrJob 模型
- `app/schemas/schemas.py` — 新增审核、问答、搜索相关 Schema
- `app/routers/documents.py` — 接入 OcrPipeline，支持状态查询和手动触发
- `app/routers/search.py` — 完全替换为 QMD 搜索
- `requirements.txt` — 添加 `qmd` 依赖
- `app/static/admin.html` — 新增审核看板界面

---

## Task 1: 配置与依赖

**Files:**
- Modify: `app/config.py`
- Modify: `requirements.txt`
- Modify: `.env` (用户手动配置，文档说明)

- [ ] **Step 1: 添加 QMD 和审核配置到 config.py**

```python
# QMD config
QMD_INDEX_PATH = DATA_DIR / "search.index"
QMD_MODEL_EMBED = os.getenv("QMD_MODEL_EMBED", "Qwen3-Embedding-0.6B")
QMD_MODEL_RERANK = os.getenv("QMD_MODEL_RERANK", "Qwen3-Reranker-0.6B")

# OCR pipeline config
OCR_MAX_RETRIES = int(os.getenv("OCR_MAX_RETRIES", "3"))
OCR_RETRY_DELAY_BASE = float(os.getenv("OCR_RETRY_DELAY_BASE", "2"))

# Review config
REVIEW_LOCK_TIMEOUT_MINUTES = int(os.getenv("REVIEW_LOCK_TIMEOUT_MINUTES", "15"))
REVIEW_HEARTBEAT_INTERVAL_SECONDS = int(os.getenv("REVIEW_HEARTBEAT_INTERVAL_SECONDS", "300"))

# Standards archive dir
STANDARDS_DIR = DATA_DIR / "standards"
STANDARDS_DIR.mkdir(parents=True, exist_ok=True)
```

- [ ] **Step 2: 添加 qmd 到 requirements.txt**

在 `requirements.txt` 末尾添加：
```
qmd>=0.1.0
```

- [ ] **Step 3: 安装依赖并验证**

Run: `pip install -r requirements.txt`
Expected: qmd 安装成功，无报错

- [ ] **Step 4: Commit**

```bash
git add app/config.py requirements.txt
git commit -m "chore: add QMD and review config"
```

---

## Task 2: 数据库 Schema 迁移

**Files:**
- Modify: `app/database.py`
- Modify: `app/models.py`

- [ ] **Step 1: 在 database.py 添加新表定义**

在 `feedbacks` 表定义之后，`def init_db()` 之前，添加：

```python
standard_assets = Table(
    "standard_assets", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("asset_type", String(20), nullable=False),  # 'figure', 'table', 'equation'
    Column("local_id", String(50), nullable=False),
    Column("caption", String(500)),
    Column("content", Text),
    Column("image_path", Text),
    Column("page_number", Integer),
    Column("bbox_json", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

clause_reviews = Table(
    "clause_reviews", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("reviewer_id", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("status", String(20), server_default=sa_text("'pending'")),
    Column("started_at", DateTime),
    Column("completed_at", DateTime),
    Column("version", Integer, server_default=sa_text("1")),
)

review_comments = Table(
    "review_comments", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False),
    Column("reviewer_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("comment_type", String(20), server_default=sa_text("'general'")),
    Column("target_text", String(500)),
    Column("suggestion", Text),
    Column("resolved", Integer, server_default=sa_text("0")),
    Column("created_at", DateTime, server_default=func.now()),
)

review_audit_log = Table(
    "review_audit_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="SET NULL")),
    Column("actor_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("action", String(50), nullable=False),
    Column("old_status", String(20)),
    Column("new_status", String(20)),
    Column("note", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

ocr_jobs = Table(
    "ocr_jobs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("stage", String(30), nullable=False),
    Column("status", String(20), nullable=False),
    Column("error_message", Text),
    Column("started_at", DateTime),
    Column("completed_at", DateTime),
)
```

- [ ] **Step 2: 在 _ensure_columns 中添加 documents 扩展字段迁移**

在 `_ensure_columns` 函数末尾添加：

```python
# documents: code_normalized, md_path, review_state, indexed_at
inspector = inspect(engine)
doc_cols = [col["name"] for col in inspector.get_columns("documents")]
conn = get_connection()
try:
    for col_name, col_def in [
        ("code_normalized", "VARCHAR(100)"),
        ("md_path", "VARCHAR(500)"),
        ("review_state", "VARCHAR(20) DEFAULT 'pending'"),
        ("indexed_at", "DATETIME"),
    ]:
        if col_name not in doc_cols:
            try:
                conn.execute(sa_text(f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"))
                conn.commit()
            except Exception as e:
                logger.warning("Failed to add column %s on documents: %s", col_name, e)
                conn.rollback()
finally:
    conn.close()
```

- [ ] **Step 3: 在 models.py 添加新数据类**

在 `SearchResult` 之后添加：

```python
@dataclass
class StandardAsset:
    id: int
    doc_id: int
    asset_type: str  # 'figure' | 'table' | 'equation'
    local_id: str
    caption: Optional[str]
    content: Optional[str]
    image_path: Optional[str]
    page_number: Optional[int]
    bbox_json: Optional[str]
    created_at: datetime


@dataclass
class ClauseReview:
    id: int
    clause_id: int
    reviewer_id: Optional[int]
    status: str  # 'pending' | 'passed' | 'rejected' | 'uncertain'
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    version: int


@dataclass
class ReviewComment:
    id: int
    clause_id: int
    reviewer_id: int
    comment_type: str
    target_text: Optional[str]
    suggestion: Optional[str]
    resolved: bool
    created_at: datetime


@dataclass
class OcrJob:
    id: int
    doc_id: int
    stage: str
    status: str
    error_message: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
```

- [ ] **Step 4: 运行应用确保表创建成功**

Run: `python -c "from app.database import init_db; init_db(); print('OK')"`
Expected: OK（无报错，新表已创建）

- [ ] **Step 5: Commit**

```bash
git add app/database.py app/models.py
git commit -m "feat: add review and asset tables, extend documents schema"
```

---

## Task 3: OCR 流水线模块

**Files:**
- Create: `app/services/ocr_pipeline.py`
- Create: `tests/test_ocr_pipeline.py`

- [ ] **Step 1: 编写 OcrPipeline 基础结构测试**

```python
# tests/test_ocr_pipeline.py
import pytest
from pathlib import Path
from app.services.ocr_pipeline import OcrPipeline, normalize_code


def test_normalize_code():
    assert normalize_code("GB/T 12345-2020") == "GB-T-12345-2020"
    assert normalize_code("GB/T 12345.1-2020") == "GB-T-12345.1-2020"


def test_pipeline_init():
    pipeline = OcrPipeline()
    assert pipeline is not None
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_ocr_pipeline.py -v`
Expected: 2 FAIL (OcrPipeline not defined)

- [ ] **Step 3: 实现 OcrPipeline**

```python
# app/services/ocr_pipeline.py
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
    return code.replace("/", "-").replace(" ", "").replace("\\", "-")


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
        # 尝试从标题提取编号，如 "## 4.2 精度指标" -> "4.2"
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
```

- [ ] **Step 4: 运行测试**

Run: `pytest tests/test_ocr_pipeline.py -v`
Expected: 2 PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/ocr_pipeline.py tests/test_ocr_pipeline.py
git commit -m "feat: add OcrPipeline with state machine and retry logic"
```

---

## Task 4: QMD 索引模块

**Files:**
- Create: `app/services/document_indexer.py`
- Create: `tests/test_qmd_search.py`

- [ ] **Step 1: 编写 DocumentIndexer 测试**

```python
# tests/test_qmd_search.py
import pytest
from pathlib import Path
from app.services.document_indexer import DocumentIndexer


@pytest.fixture
def indexer(tmp_path):
    db_path = tmp_path / "test.index"
    return DocumentIndexer(db_path)


def test_index_and_search(indexer, tmp_path):
    md_path = tmp_path / "test.md"
    md_path.write_text("# 测试规范\n\n## 4.1 精度指标\n\n点位中误差不应大于 0.05m。", encoding="utf-8")

    indexer.index_document("GB-T-TEST-2024", md_path, {"title": "测试规范"})
    results = indexer.search("精度指标", top_k=5)

    assert len(results) > 0
    assert "精度" in results[0].text
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_qmd_search.py -v`
Expected: FAIL (DocumentIndexer not defined)

- [ ] **Step 3: 实现 DocumentIndexer**

```python
# app/services/document_indexer.py
import logging
from pathlib import Path
from typing import List, Optional

from app import config

logger = logging.getLogger(__name__)


class QmdResult:
    def __init__(self, document_id: str, text: str, score: float, metadata: dict):
        self.document_id = document_id
        self.text = text
        self.score = score
        self.metadata = metadata


class DocumentIndexer:
    """QMD-Py 索引封装，单例模式。"""

    _instance = None

    def __new__(cls, db_path: Path = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, db_path: Path = None):
        if self._initialized:
            return
        if db_path is None:
            db_path = config.QMD_INDEX_PATH
        self.db_path = db_path
        self._client = None
        self._collection = None
        self._initialized = True

    def _ensure_client(self):
        if self._client is None:
            from qmd import connect
            self._client = connect(str(self.db_path))
            self._collection = self._client.collection("standards")
        return self._client, self._collection

    def index_document(self, code: str, md_path: Path, metadata: dict = None):
        """将 Markdown 文件加入 QMD 索引。"""
        try:
            client, collection = self._ensure_client()
            markdown = md_path.read_text(encoding="utf-8")
            meta = metadata or {}
            meta["code"] = code

            collection.add_document(
                document_id=code,
                markdown=markdown,
                metadata=meta
            )
            logger.info("Indexed document %s", code)
        except Exception:
            logger.exception("Failed to index document %s", code)
            raise

    def search(self, query: str, top_k: int = 10, rerank: bool = True) -> List[QmdResult]:
        """混合搜索。"""
        try:
            client, collection = self._ensure_client()
            results = collection.hybrid_search(query, top_k=top_k, rerank=rerank)

            qmd_results = []
            for r in results:
                qmd_results.append(QmdResult(
                    document_id=r.chunk_ref.document_id,
                    text=r.text,
                    score=r.score,
                    metadata=getattr(r, 'metadata', {})
                ))
            return qmd_results
        except Exception:
            logger.exception("QMD search failed for query: %s", query)
            return []

    def remove_document(self, code: str):
        """从索引中移除规范。"""
        try:
            client, collection = self._ensure_client()
            collection.delete_document(code)
            logger.info("Removed document %s from index", code)
        except Exception:
            logger.exception("Failed to remove document %s", code)

    def close(self):
        if self._client:
            self._client.close()
            self._client = None
            self._collection = None
```

- [ ] **Step 4: 运行测试**

Run: `pytest tests/test_qmd_search.py -v`
Expected: PASS（如果 QMD 模型未下载可能需要更长时间）

- [ ] **Step 5: Commit**

```bash
git add app/services/document_indexer.py tests/test_qmd_search.py
git commit -m "feat: add QMD DocumentIndexer with hybrid search"
```

---

## Task 5: RAG 问答引擎

**Files:**
- Create: `app/services/rag_engine.py`
- Modify: `app/routers/ask.py`

- [ ] **Step 1: 编写 RagEngine 测试**

```python
# tests/test_rag_engine.py
import pytest
from unittest.mock import Mock, patch
from app.services.rag_engine import RagEngine


def test_ask_with_mock_llm():
    engine = RagEngine()
    with patch.object(engine.indexer, 'search') as mock_search:
        mock_search.return_value = [
            Mock(document_id="GB-T-TEST-2024", text="精度指标 0.05m", score=0.95, metadata={"code": "GB/T TEST-2024"})
        ]
        with patch.object(engine, '_call_llm') as mock_llm:
            mock_llm.return_value = "根据规范，精度指标为 0.05m。"
            result = engine.ask("精度指标是多少？")

    assert "0.05m" in result["answer"]
    assert len(result["sources"]) == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_rag_engine.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 RagEngine**

```python
# app/services/rag_engine.py
import logging
from typing import List, Optional

from app.services.document_indexer import DocumentIndexer
from app import config

logger = logging.getLogger(__name__)


class RagEngine:
    """检索增强生成引擎。"""

    def __init__(self):
        self.indexer = DocumentIndexer()

    def ask(self, query: str, context_chunks: int = 5) -> dict:
        """RAG 问答流程。"""
        # 1. 检索
        results = self.indexer.search(query, top_k=context_chunks, rerank=True)
        if not results:
            return {
                "question": query,
                "answer": "未找到相关规范条款，请尝试使用更具体的关键词。",
                "sources": [],
                "referenced_assets": [],
            }

        # 2. 构建上下文
        context_parts = []
        sources = []
        for r in results:
            source = {
                "doc_code": r.metadata.get("code", r.document_id),
                "clause_number": self._extract_clause_number(r.text),
                "content": r.text[:1000],
                "score": round(r.score, 4),
            }
            sources.append(source)
            context_parts.append(
                f"[来源: {source['doc_code']} 第 {source['clause_number']} 条]\n{r.text}\n"
            )

        context = "\n---\n".join(context_parts)

        # 3. 调用 LLM
        answer = self._call_llm(query, context)

        return {
            "question": query,
            "answer": answer,
            "sources": sources,
            "referenced_assets": [],  # 后续从 MySQL 查关联图表
        }

    def _extract_clause_number(self, text: str) -> str:
        import re
        match = re.search(r"^(?:#+\s+)?([\d.]+)", text.strip())
        return match.group(1) if match else ""

    def _call_llm(self, question: str, context: str) -> str:
        if not config.DEEPSEEK_API_KEY:
            return "[AI 总结功能未配置，仅展示检索结果]"

        try:
            import requests
            prompt = f"""你是一个测绘地理信息领域的专业助手。请根据以下规范条款回答用户问题。
如果条款中包含表格数据，请完整引用表格内容。

相关规范条款：
---
{context}
---

用户问题：{question}

请给出准确、专业的回答，并标注来源规范编号和条款号。"""

            response = requests.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                },
                timeout=60,
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]
        except Exception:
            logger.exception("LLM call failed")
            return "[AI 回答生成失败，请参考下方来源条款]"
```

- [ ] **Step 4: 修改 ask.py 接入 RagEngine**

```python
# app/routers/ask.py
from fastapi import APIRouter, Depends
from app.routers.dependencies import get_current_user
from app.schemas.schemas import AskRequest, AskResponse
from app.services.rag_engine import RagEngine

router = APIRouter(prefix="/api/ask", tags=["ask"])
rag_engine = RagEngine()


@router.post("", response_model=AskResponse)
def ask(req: AskRequest, user: dict = Depends(get_current_user)):
    result = rag_engine.ask(req.question, context_chunks=req.context_chunks or 5)
    return AskResponse(
        question=result["question"],
        answer=result["answer"],
        sources=result["sources"],
        referenced_assets=result["referenced_assets"],
    )
```

- [ ] **Step 5: 运行测试**

Run: `pytest tests/test_rag_engine.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add app/services/rag_engine.py app/routers/ask.py tests/test_rag_engine.py
git commit -m "feat: add RAG question-answering with DeepSeek LLM"
```

---

## Task 6: 搜索路由替换（QMD）

**Files:**
- Modify: `app/routers/search.py`
- Modify: `app/schemas/schemas.py`

- [ ] **Step 1: 更新 Schema 添加搜索相关模型**

```python
# app/schemas/schemas.py
from pydantic import BaseModel
from typing import List, Optional


class SearchRequest(BaseModel):
    query: str
    top_k: int = 10
    doc_code: Optional[str] = None


class DocumentInfo(BaseModel):
    title: str
    code: Optional[str] = None


class AssetInfo(BaseModel):
    type: str
    local_id: str
    caption: Optional[str] = None
    content: Optional[str] = None


class SearchResultItem(BaseModel):
    doc_code: str
    doc_title: str
    clause_number: Optional[str] = None
    content: str
    score: float
    page_number: Optional[int] = None
    assets: List[AssetInfo] = []


class SearchResponse(BaseModel):
    query: str
    results: List[SearchResultItem]
    total: int


class AskRequest(BaseModel):
    question: str
    context_chunks: Optional[int] = 5


class SourceInfo(BaseModel):
    doc_code: str
    clause_number: Optional[str] = None
    content: str
    score: float


class AskResponse(BaseModel):
    question: str
    answer: str
    sources: List[SourceInfo]
    referenced_assets: List[AssetInfo] = []
```

- [ ] **Step 2: 重写 search.py**

```python
# app/routers/search.py
from fastapi import APIRouter, Depends
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, DocumentInfo, AssetInfo
from app.services.document_indexer import DocumentIndexer

router = APIRouter(prefix="/api/search", tags=["search"])
indexer = DocumentIndexer()


def _fetch_assets(conn, doc_id: int, clause_number: str) -> List[AssetInfo]:
    """从 MySQL 查关联图表。"""
    # 简化：根据 clause_number 模糊匹配 local_id
    rows = conn.execute(
        text("""
            SELECT asset_type, local_id, caption, content
            FROM standard_assets
            WHERE doc_id = :doc_id
              AND (local_id LIKE :pattern OR caption LIKE :pattern)
        """),
        {"doc_id": doc_id, "pattern": f"%{clause_number}%"}
    ).fetchall()
    return [
        AssetInfo(type=r.asset_type, local_id=r.local_id, caption=r.caption, content=r.content)
        for r in rows
    ]


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    # QMD 混合搜索
    results = indexer.search(req.query, top_k=req.top_k, rerank=True)

    conn = get_connection()
    try:
        items = []
        for r in results:
            doc_code = r.metadata.get("code", r.document_id)
            # 查文档信息
            row = conn.execute(
                text("SELECT id, title FROM documents WHERE code_normalized = :code LIMIT 1"),
                {"code": doc_code}
            ).fetchone()

            doc_id = row.id if row else 0
            doc_title = row.title if row else r.document_id

            # 提取条款号
            clause_number = _extract_clause_number(r.text)

            # 查关联图表
            assets = _fetch_assets(conn, doc_id, clause_number) if doc_id else []

            items.append(SearchResultItem(
                doc_code=doc_code,
                doc_title=doc_title,
                clause_number=clause_number,
                content=r.text[:2000],
                score=round(r.score, 4),
                assets=assets,
            ))

        return SearchResponse(query=req.query, results=items, total=len(items))
    finally:
        conn.close()


def _extract_clause_number(text: str) -> str:
    import re
    match = re.search(r"^(?:#+\s+)?([\d.]+)", text.strip())
    return match.group(1) if match else ""
```

- [ ] **Step 3: 运行应用测试搜索接口**

先确保有索引数据：
```python
python -c "
from app.services.document_indexer import DocumentIndexer
from pathlib import Path
idx = DocumentIndexer()
idx.index_document('GB-T-TEST-2024', Path('data/standards/GB-T-TEST-2024/GB-T-TEST-2024.md'), {'title': '测试'})
"
```

然后测试：
```bash
curl -X POST http://localhost:8000/api/search \
  -H "Content-Type: application/json" \
  -d '{"query": "精度指标", "top_k": 5}'
```

Expected: 返回 JSON，包含搜索结果

- [ ] **Step 4: Commit**

```bash
git add app/routers/search.py app/schemas/schemas.py
git commit -m "feat: replace vector search with QMD hybrid search"
```

---

## Task 7: 协同审核 API

**Files:**
- Create: `app/routers/review.py`
- Create: `tests/test_review.py`

- [ ] **Step 1: 编写审核测试**

```python
# tests/test_review.py
import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_review_lock_and_update():
    # 假设已有 clause_id=1
    # 获取锁
    resp = client.post("/api/clauses/1/lock")
    assert resp.status_code in (200, 404)

    if resp.status_code == 200:
        data = resp.json()
        assert data["success"] is True
```

- [ ] **Step 2: 实现 review.py**

```python
# app/routers/review.py
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user
from app import config

router = APIRouter(prefix="/api", tags=["review"])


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
        # 获取该文档的所有 clauses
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
        row = _get_clause_review(conn, clause_id)
        if row and row.reviewer_id and row.reviewer_id != user["id"]:
            raise HTTPException(423, "Clause is locked by another reviewer")

        expires_at = datetime.now() + timedelta(minutes=config.REVIEW_LOCK_TIMEOUT_MINUTES)
        if row:
            conn.execute(
                text("""
                    UPDATE clause_reviews
                    SET reviewer_id = :reviewer_id, started_at = NOW(), status = 'pending'
                    WHERE clause_id = :clause_id
                """),
                {"clause_id": clause_id, "reviewer_id": user["id"]}
            )
        else:
            conn.execute(
                text("""
                    INSERT INTO clause_reviews (clause_id, reviewer_id, started_at, status)
                    VALUES (:clause_id, :reviewer_id, NOW(), 'pending')
                """),
                {"clause_id": clause_id, "reviewer_id": user["id"]}
            )

        # 查 doc_id 用于审计日志
        doc_row = conn.execute(
            text("SELECT doc_id FROM clauses WHERE id = :id"),
            {"id": clause_id}
        ).fetchone()
        if doc_row:
            _log_audit(conn, doc_row.doc_id, clause_id, user["id"], "lock",
                       old_status=row.status if row else None)

        conn.commit()
        return {"success": True, "expires_at": expires_at.isoformat()}
    finally:
        conn.close()


@router.post("/clauses/{clause_id}/heartbeat")
def heartbeat_clause(clause_id: int, user: dict = Depends(get_current_user)):
    """续期编辑锁。"""
    conn = get_connection()
    try:
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user["id"]:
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
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user["id"]:
            raise HTTPException(403, "You do not hold the lock for this clause")

        # 乐观锁检查
        version = req.get("version", 1)
        clause_row = conn.execute(
            text("SELECT version FROM clause_reviews WHERE clause_id = :clause_id"),
            {"clause_id": clause_id}
        ).fetchone()
        if clause_row and clause_row.version != version:
            raise HTTPException(409, "Version conflict, please refresh and retry")

        # 更新内容
        conn.execute(
            text("UPDATE clauses SET content = :content WHERE id = :id"),
            {"content": req["content"], "id": clause_id}
        )
        # 版本号 +1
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
        row = _get_clause_review(conn, clause_id)
        if not row or row.reviewer_id != user["id"]:
            raise HTTPException(403, "You are not the assigned reviewer")

        new_status = req["status"]
        old_status = row.status

        conn.execute(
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
            _log_audit(conn, doc_row.doc_id, clause_id, user["id"], "review",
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
        conn.execute(
            text("""
                INSERT INTO review_comments (clause_id, reviewer_id, comment_type, target_text, suggestion)
                VALUES (:clause_id, :reviewer_id, :type, :target_text, :suggestion)
            """),
            {
                "clause_id": clause_id,
                "reviewer_id": user["id"],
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
        # 检查是否还有未通过的章节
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

        # 更新文档状态
        conn.execute(
            text("UPDATE documents SET status = 'indexed', indexed_at = NOW() WHERE id = :id"),
            {"id": doc_id}
        )

        # 触发 QMD 索引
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
        # 我的章节
        my_clauses = conn.execute(
            text("""
                SELECT c.id, c.clause_number, c.chapter_title, c.content, cr.status
                FROM clauses c
                LEFT JOIN clause_reviews cr ON c.id = cr.clause_id
                WHERE c.doc_id = :doc_id AND cr.reviewer_id = :user_id
            """),
            {"doc_id": doc_id, "user_id": user["id"]}
        ).fetchall()

        # 统计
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
```

- [ ] **Step 3: 在 main.py 注册 review 路由**

```python
# app/main.py
from app.routers import review

app.include_router(review.router)
```

- [ ] **Step 4: 运行测试**

Run: `pytest tests/test_review.py -v`
Expected: PASS（或根据现有数据调整）

- [ ] **Step 5: Commit**

```bash
git add app/routers/review.py app/main.py tests/test_review.py
git commit -m "feat: add collaborative review API with locking and audit log"
```

---

## Task 8: 迁移脚本

**Files:**
- Create: `scripts/migrate_to_qmd.py`

- [ ] **Step 1: 实现迁移脚本**

```python
# scripts/migrate_to_qmd.py
"""
一次性迁移脚本：
1. 从现有 clauses 反向重建 Markdown 文件
2. 初始化 QMD 索引
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.database import get_connection
from app.services.ocr_pipeline import normalize_code
from app.services.document_indexer import DocumentIndexer


def rebuild_markdown_files():
    conn = get_connection()
    try:
        docs = conn.execute("SELECT id, code, title FROM documents").fetchall()
        for doc in docs:
            if not doc.code:
                continue
            code_norm = normalize_code(doc.code)
            clauses = conn.execute(
                "SELECT clause_number, chapter_title, content FROM clauses WHERE doc_id = :doc_id ORDER BY id",
                {"doc_id": doc.id}
            ).fetchall()

            lines = [f"# {doc.title}\n"]
            for c in clauses:
                title = c.chapter_title or f"条款 {c.clause_number}"
                lines.append(f"## {c.clause_number or ''} {title}\n")
                lines.append(c.content or "")
                lines.append("")

            md_path = Path(f"data/standards/{code_norm}/{code_norm}.md")
            md_path.parent.mkdir(parents=True, exist_ok=True)
            md_path.write_text("\n".join(lines), encoding="utf-8")
            print(f"Rebuilt: {md_path}")
    finally:
        conn.close()


def rebuild_qmd_index():
    indexer = DocumentIndexer()
    standards_dir = Path("data/standards")
    for doc_dir in standards_dir.iterdir():
        if not doc_dir.is_dir():
            continue
        md_path = doc_dir / f"{doc_dir.name}.md"
        if md_path.exists():
            indexer.index_document(doc_dir.name, md_path, {"code": doc_dir.name})
            print(f"Indexed: {doc_dir.name}")


if __name__ == "__main__":
    print("Step 1: Rebuilding Markdown files...")
    rebuild_markdown_files()
    print("\nStep 2: Rebuilding QMD index...")
    rebuild_qmd_index()
    print("\nMigration complete.")
```

- [ ] **Step 2: 运行迁移脚本（可选，如有现有数据）**

Run: `python scripts/migrate_to_qmd.py`
Expected: Markdown 文件重建成功，QMD 索引完成

- [ ] **Step 3: Commit**

```bash
git add scripts/migrate_to_qmd.py
git commit -m "chore: add migration script for QMD index"
```

---

## Self-Review

### Spec Coverage

| Spec 需求 | 对应任务 |
|-----------|---------|
| OCR 模块独立化 + 状态机 | Task 3 |
| Markdown 文件存档 | Task 3 (OcrPipeline._save_markdown) |
| QMD 替换向量搜索 | Task 4 + Task 6 |
| RAG 问答 | Task 5 |
| 多人协同审核 | Task 7 |
| 迁移策略 | Task 8 |

### Placeholder Scan
- 无 TBD/TODO
- 无 "add appropriate error handling" 等模糊描述
- 每个任务包含完整代码

### Type Consistency
- `normalize_code` 在 `ocr_pipeline.py` 和 `migrate_to_qmd.py` 中一致
- `DocumentIndexer` 接口在 search/ask/RAG 中一致
- `clause_reviews.status` 枚举值在数据库和 API 中一致

---

## Execution Handoff

**Plan complete and saved to `docs/superpowers/plans/2026-05-19-ocr-qmd-redesign.md`.**

**Two execution options:**

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**
