# 架构重构：PDF → Markdown → LLM 结构化 → RAG 查询 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the regex-based rule engine clause splitting with an LLM-powered pipeline that produces structured clauses from assembled page Markdown, and use DeepSeek RAG for query answering.

**Architecture:** PDF → Individual PaddleX pipelines → Page Markdown assembly → Full document Markdown → DeepSeek V4 Flash structuring → Structured clauses with offsets → Vector DB → DeepSeek RAG. Two-phase processing: (1) background OCR→Markdown, (2) admin-triggered Markdown review→DeepSeek→clauses. Vectorization moves from auto-insert to "triggered after clause review" (`is_corrected=1`).

**Tech Stack:** PaddlePaddle/PaddleX, DeepSeek V4 Flash API, SentenceTransformer (shibing624/text2vec-base-chinese), MySQL, FastAPI, marked.js

---

### Task 1: Database Schema — Add content_md / md_status / md_offset / md_length

**Files:**
- Modify: `app/database.py:151-216`
- Modify: `app/models.py:17-25`

- [ ] **Step 1: Add migration code in `database.py` `_ensure_columns()`**

Add content_md and md_status to the documents migration block:

```python
# ── documents: content_md, md_status ──
doc_cols = [col["name"] for col in inspector.get_columns("documents")]
conn = get_connection()
try:
    for col_name, col_def in [
        ("content_md", "TEXT"),
        ("md_status", "VARCHAR(20) DEFAULT 'pending'"),
    ]:
        if col_name not in doc_cols:
            conn.execute(sa_text(
                f"ALTER TABLE documents ADD COLUMN {col_name} {col_def}"
            ))
            conn.commit()
finally:
    conn.close()
```

Add md_offset and md_length to the clauses migration block (after the existing clause columns loop):

```python
# ── clauses: md_offset, md_length ──
inspector = inspect(engine)
clauses_cols = [col["name"] for col in inspector.get_columns("clauses")]
conn = get_connection()
try:
    for col_name, col_def in [
        ("md_offset", "INT DEFAULT NULL"),
        ("md_length", "INT DEFAULT NULL"),
    ]:
        if col_name not in clauses_cols:
            conn.execute(sa_text(
                f"ALTER TABLE clauses ADD COLUMN {col_name} {col_def}"
            ))
            conn.commit()
finally:
    conn.close()
```

- [ ] **Step 2: Add fields to `models.py` dataclasses**

Add content_md and md_status to `Document`:

```python
@dataclass
class Document:
    id: int
    title: str
    code: Optional[str]
    description: Optional[str]
    filename: Optional[str]
    file_path: Optional[str]
    page_count: int
    status: str  # 'pending' | 'processing' | 'done' | 'failed'
    created_at: datetime
    content_md: Optional[str] = None
    md_status: str = "pending"
```

Add md_offset and md_length to `Clause`:

```python
@dataclass
class Clause:
    id: int
    doc_id: int
    standard_code: Optional[str] = None
    chapter_title: Optional[str] = None
    clause_number: Optional[str] = None
    clause_title: Optional[str] = None
    content: str = ""
    clause_type: str = "normal"
    mandatory_type: Optional[str] = None
    section_path: Optional[str] = None
    keywords: Optional[str] = None
    auto_keywords: Optional[str] = None
    page_number: Optional[int] = None
    is_corrected: int = 0
    created_at: Optional[str] = None
    md_offset: Optional[int] = None
    md_length: Optional[int] = None
```

- [ ] **Step 3: Run and verify migration**

```bash
cd "D:\QReference to Standards"
"E:/ProgramData/envs/knowledge-base/python.exe" -c "
from app.database import init_db, _ensure_columns
init_db()
_ensure_columns()
print('Migration done')
from sqlalchemy import inspect
from app.database import get_engine
inspector = inspect(get_engine())
doc_cols = [c['name'] for c in inspector.get_columns('documents')]
clause_cols = [c['name'] for c in inspector.get_columns('clauses')]
print('documents columns:', doc_cols)
print('clauses columns:', clause_cols)
"
```

Expected: output shows `content_md` and `md_status` in documents, `md_offset` and `md_length` in clauses.

- [ ] **Step 4: Commit**

```bash
git add app/database.py app/models.py
git commit -m "feat(db): add content_md/md_status to documents and md_offset/md_length to clauses"
```

---

### Task 2: Markdown Assembly — `assemble_page_markdown()` in Paddle Worker

**Files:**
- Modify: `app/services/paddle_worker.py:141-205`

- [ ] **Step 1: Add `assemble_page_markdown()` and helper to `paddle_worker.py`**

Add after `_parse_layout_result()` and before `process_page()`:

```python
def _markdown_escape(text: str) -> str:
    """Escape special Markdown characters in plain text."""
    # Escape only characters that would break Markdown structure
    text = text.replace('|', '\\|')
    return text


def _is_in_region(y: float, regions: list) -> bool:
    """Check if a y-coordinate falls within any occupied region (table/equation/figure)."""
    for rtype, bbox in regions:
        y1, y2 = bbox[1], bbox[3]
        if y1 <= y <= y2:
            return True
    return False


def assemble_page_markdown(page_number: int, text_blocks: list,
                            layout_regions: list, page_width: int,
                            page_height: int) -> str:
    """Assemble OCR text blocks + layout regions into a page-level Markdown string.

    Tables are embedded as HTML, formulas as $$ LaTeX $$, and
    non-occupied text flows naturally in reading order.
    """
    # Identify occupied regions (skip text inside these)
    occupied = []
    for lr in layout_regions:
        if lr["type"] in ("table", "equation", "figure", "image"):
            occupied.append((lr["type"], lr["bbox"]))

    elements = []  # (y1, category, content)

    # Non-occupied text blocks
    for tb in text_blocks:
        bbox = tb.get("bbox", [0, 0, 0, 0])
        y = (bbox[1] + bbox[3]) / 2
        text = tb.get("text", "").strip()
        if not text:
            continue
        if _is_in_region(y, occupied):
            continue
        elements.append((bbox[1], "text", text))

    # Layout regions with structured content
    for lr in layout_regions:
        rtype = lr["type"]
        bbox = lr.get("bbox", [0, 0, 0, 0])
        y1 = bbox[1]
        content = lr.get("content", "")

        if rtype == "table" and content and "<table" in content:
            elements.append((y1, "table", content))
        elif rtype == "equation" and content:
            # Strip any existing $$ delimiters before wrapping
            clean = content.strip().strip("$")
            elements.append((y1, "formula", f"$$\n{clean}\n$$"))
        elif rtype in ("figure", "image"):
            elements.append((y1, "figure",
                             f"![page{page_number} figure](figure://{page_number})"))

    # Sort by vertical position
    elements.sort(key=lambda e: e[0])

    # Deduplicate adjacent same-text entries from overlapping text blocks
    seen = set()
    unique: list = []
    for y1, cat, content in elements:
        key = (cat, content[:80])
        if key in seen:
            continue
        seen.add(key)
        unique.append((cat, content))

    # Build Markdown
    parts = []
    for cat, content in unique:
        if cat == "text":
            parts.append(_markdown_escape(content))
        elif cat == "table":
            parts.append(content)
        elif cat == "formula":
            parts.append(content)
        elif cat == "figure":
            parts.append(content)

    return "\n\n".join(parts)
```

- [ ] **Step 2: Update `process_page()` to include page_markdown in output**

In `process_page()`, before the return statement, add:

```python
    # Assemble page markdown
    try:
        page_img = Image.open(page_path)
        pw, ph = page_img.size
        page_md = assemble_page_markdown(page_num, text_blocks, layout_regions, pw, ph)
    except Exception:
        page_md = ""
```

And add `"page_markdown": page_md` to the return dict:

```python
    return {
        "page_number": page_num,
        "text_blocks": text_blocks,
        "layout_regions": layout_regions,
        "page_markdown": page_md,
        "error": None,
    }
```

- [ ] **Step 3: Run test to verify markdown assembly**

```bash
cd "D:\QReference to Standards"
"E:/ProgramData/envs/knowledge-base/python.exe" -c "
from app.services.paddle_worker import assemble_page_markdown
blocks = [
    {'text': '第一章 总则', 'bbox': [100, 50, 400, 70], 'confidence': 0.95},
    {'text': '1.0.1 为规范测绘行为', 'bbox': [100, 100, 500, 120], 'confidence': 0.98},
]
regions = [
    {'type': 'table', 'bbox': [100, 200, 500, 350], 'content': '<table><tr><td>数据</td></tr></table>'},
    {'type': 'equation', 'bbox': [100, 400, 500, 430], 'content': 'x^2+y^2=1'},
]
md = assemble_page_markdown(1, blocks, regions, 600, 800)
print(md)
print('---')
assert '第一章 总则' in md
assert '<table>' in md
assert 'x^2+y^2' in md
print('Markdown assembly OK')
"
```

Expected: 3 paragraphs — text, table HTML, formula with $$ delimiters.

- [ ] **Step 4: Commit**

```bash
git add app/services/paddle_worker.py
git commit -m "feat: add assemble_page_markdown() for page-level Markdown output"
```

---

### Task 3: LLM Document Structuring — `structure_document()` in LLM Service

**Files:**
- Modify: `app/services/llm_service.py:1-60`

- [ ] **Step 1: Add `structure_document()` function**

Replace the entire llm_service.py with both the existing `stream_summary()` and the new `structure_document()`:

```python
import json
import logging
import re
from typing import List, AsyncGenerator, Optional

import httpx

from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL

logger = logging.getLogger(__name__)


async def stream_summary(query: str, clause_texts: List[str]) -> AsyncGenerator[str, None]:
    """调用 DeepSeek API 流式生成总结"""
    if not DEEPSEEK_API_KEY:
        yield "data: " + json.dumps({"error": "DeepSeek API 未配置，请在环境变量中设置 DEEPSEEK_API_KEY"}) + "\n\n"
        return

    context = "\n\n".join([
        f"【条款 {i+1}】\n{text}"
        for i, text in enumerate(clause_texts)
    ])

    system_prompt = """你是一个测绘地理信息规范法规的知识助手。请根据用户的问题和检索到的规范条款，总结出核心要求。
要求：
1. 分条列举硬性要求（如必须、不得、应等）
2. 每条要求必须标注来源条款编号
3. 语言简洁准确，不添加条款中没有的内容
4. 如果条款中没有明确答案，如实说明"""

    user_prompt = f"""用户问题：{query}

检索到的相关条款：
{context}

请总结核心要求："""

    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream(
            "POST",
            f"{DEEPSEEK_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": DEEPSEEK_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                "stream": True,
                "temperature": 0.1
            }
        ) as response:
            if response.status_code != 200:
                error_body = await response.aread()
                yield f"data: {json.dumps({'error': f'API returned {response.status_code}: {error_body.decode()}'})}\n\n"
                return
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        break
                    yield f"data: {data}\n\n"


_STRUCTURE_SYSTEM_PROMPT = """你是一个中文规范文档的结构化专家。你的任务是将给定的 Markdown 格式规范文档解析为条款列表。

对于每个条款，你需要提取：
1. clause_number: 条款编号，如 "5.3.2"
2. title: 条款标题
3. content: 条款正文（保留 Markdown 格式，包括表格 HTML 和 LaTeX 公式）
4. type: 条款类型 — "normal"（正文）、"meta"（前言/范围/引用文件等元数据）、"appendix"（附录）
5. page: 页码（根据 Markdown 中的注释推断）
6. keywords: 3-5 个关键词

注意事项：
- 条款内容应包含该条款下的所有文本、表格和公式
- 目录、前言、引言等标记为 type=meta
- 附录标记为 type=appendix
- 不要遗漏任何条款
- 输出必须是合法的 JSON 数组，不要包含 Markdown 代码块标记

输出格式：
[
  {
    "clause_number": "5.3.2",
    "title": "平面控制",
    "content": "平面控制测量应包括下列内容：...",
    "type": "normal",
    "page": 10,
    "keywords": ["平面控制", "测量", "精度"]
  }
]"""


async def structure_document(markdown: str) -> List[dict]:
    """调用 DeepSeek API 将完整文档 Markdown 解析为结构化条款列表。"""
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DeepSeek API 未配置")

    # Truncate if markdown is too long (DeepSeek V4 Flash supports 128K context)
    # Leave room for the prompt overhead (~500 tokens)
    max_md_chars = 80000
    truncated = markdown[:max_md_chars]
    if len(markdown) > max_md_chars:
        logger.warning("Markdown truncated from %d to %d chars", len(markdown), max_md_chars)

    user_prompt = f"请解析以下规范文档 Markdown 为条款 JSON：\n\n{truncated}"

    async with httpx.AsyncClient(timeout=180.0) as client:
        response = await client.post(
            f"{DEEPSEEK_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": DEEPSEEK_MODEL,
                "messages": [
                    {"role": "system", "content": _STRUCTURE_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt}
                ],
                "temperature": 0.05,
                "max_tokens": 32768,
            }
        )

        if response.status_code != 200:
            error_body = response.text
            raise RuntimeError(f"DeepSeek API returned {response.status_code}: {error_body[:500]}")

        data = response.json()
        content = data["choices"][0]["message"]["content"] or ""

        # Parse JSON from response — handle code-block-wrapped responses
        json_str = content.strip()
        # Strip ```json ... ``` if present
        if json_str.startswith("```"):
            json_str = re.sub(r'^```(?:json)?\s*', '', json_str)
            json_str = re.sub(r'\s*```$', '', json_str)

        clauses = json.loads(json_str)
        if not isinstance(clauses, list):
            raise ValueError(f"Expected JSON array, got {type(clauses).__name__}")

        logger.info("DeepSeek structured %d clauses from document", len(clauses))
        return clauses


def compute_md_offsets(clauses: List[dict], content_md: str) -> List[dict]:
    """Compute md_offset and md_length for each clause by locating its content
    in the full document markdown. Returns a new list with offsets populated."""
    result = []
    for clause in clauses:
        content = clause.get("content", "")
        if not content:
            clause["md_offset"] = 0
            clause["md_length"] = 0
            result.append(clause)
            continue

        # Use the first content line (up to 80 chars) as a fingerprint
        fingerprint = content[:80]
        offset = content_md.find(fingerprint)
        if offset >= 0:
            clause["md_offset"] = offset
            clause["md_length"] = len(content)
        else:
            # Fallback: try clause title
            title = clause.get("title", "")
            if title:
                offset = content_md.find(title)
            if offset >= 0:
                clause["md_offset"] = offset
                clause["md_length"] = len(content)
            else:
                clause["md_offset"] = 0
                clause["md_length"] = 0

        result.append(clause)
    return result
```

- [ ] **Step 2: Write test for structure_document**

Run: skip live API test (requires API key), but test compute_md_offsets:

```bash
cd "D:\QReference to Standards"
"E:/ProgramData/envs/knowledge-base/python.exe" -c "
from app.services.llm_service import compute_md_offsets
md = '# 规范\n\n## 第一章 总则\n\n1.0.1 为规范测绘行为...\n\n## 1.0.2 其他要求...'
clauses = [
    {'clause_number': '1.0.1', 'title': '总则', 'content': '1.0.1 为规范测绘行为...', 'type': 'normal', 'page': 1, 'keywords': []},
    {'clause_number': '1.0.2', 'title': '', 'content': '1.0.2 其他要求...', 'type': 'normal', 'page': 1, 'keywords': []},
]
result = compute_md_offsets(clauses, md)
for c in result:
    print(f\"  {c['clause_number']}: offset={c['md_offset']}, length={c['md_length']}\")
    assert c['md_offset'] >= 0
    assert c['md_length'] > 0
print('Offset computation OK')
"
```

Expected: offsets > 0 for both clauses.

- [ ] **Step 3: Commit**

```bash
git add app/services/llm_service.py
git commit -m "feat: add structure_document() and compute_md_offsets() for LLM clause structuring"
```

---

### Task 4: Pipeline Rewrite — New `process_document()` with Two-Phase Flow

**Files:**
- Modify: `app/routers/documents.py:55-383`

- [ ] **Step 1: Rewrite `process_document()` — Phase 1 (Background OCR → Markdown)**

Replace the current `process_document()` body. Phase 1 runs OCR and assembles Markdown, then saves it. No clause splitting or vectorization yet.

```python
def process_document(doc_id: int, file_path: str):
    """Phase 1: PDF → OCR → Markdown assembly → save content_md.
    Clause structuring happens later when admin triggers it after markdown review."""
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

    from app.services.ocr_service import (
        detect_pdf_type, pdf_to_images, process_pdf_page, start_paddle_worker,
    )

    import fitz
    pdf_doc = fitz.open(file_path)
    total_pages = len(pdf_doc)
    pdf_doc.close()

    pdf_type = detect_pdf_type(file_path)
    logger.info("文档 %d: PDF 类型 = %s (%d 页)", doc_id, pdf_type, total_pages)
    _set_status(doc_id, "processing", pages_total=total_pages)

    start_paddle_worker()

    conn = get_connection()
    try:
        page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
        page_img_dir.mkdir(parents=True, exist_ok=True)

        page_markdowns = []

        for page_num in range(1, total_pages + 1):
            images = pdf_to_images(file_path)
            if page_num - 1 >= len(images):
                continue
            img = images[page_num - 1]
            img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

            img_path = str(page_img_dir / f"{page_num}.jpg")
            result = process_pdf_page(img_path, page_num)

            if result.get("error"):
                logger.error("Page %d error: %s", page_num, result["error"])
                continue

            text_blocks = result.get("text_blocks", [])
            layout_regions = result.get("layout_regions", [])

            # Skip blank/near-blank pages
            total_chars = sum(len(tb.get("text", "")) for tb in text_blocks)
            if len(text_blocks) < 3 or total_chars < 50:
                logger.info("Page %d skipped (blank: %d blocks, %d chars)",
                            page_num, len(text_blocks), total_chars)
                conn.execute(
                    text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                    {"processed": page_num, "id": doc_id}
                )
                conn.commit()
                continue

            # Process figures (still needed for display)
            figure_regions = [
                r for r in layout_regions
                if r["type"] in ("figure", "table", "equation", "image")
            ]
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
                        fig_result = conn.execute(
                            text("INSERT INTO figures (doc_id, page_number, bbox_json, caption, figure_type) VALUES (:doc_id, :page_number, :bbox_json, :caption, :figure_type)"),
                            {"doc_id": doc_id, "page_number": page_num,
                             "bbox_json": json.dumps(fig["bbox"]),
                             "caption": caption, "figure_type": fig["type"]}
                        )
                        fig_db_id = fig_result.lastrowid
                        fig_image_path = fig_save_dir / f"{fig_db_id}.jpg"
                        fig_img.save(str(fig_image_path), "JPEG", quality=85)
                        conn.execute(
                            text("UPDATE figures SET image_path = :path WHERE id = :id"),
                            {"path": str(fig_image_path), "id": fig_db_id}
                        )
                        conn.commit()
                    except Exception as e:
                        logger.error("Figure crop failed page %d: %s", page_num, e)

            # Get assembled page markdown from paddle result
            page_md = result.get("page_markdown", "")

            # Fallback: assemble from ocr_service text_blocks if paddle didn't produce markdown
            if not page_md:
                from app.services.rule_engine import normalize_text
                raw_lines = [tb.get("text", "") for tb in text_blocks]
                page_md = "\n\n".join(normalize_text(t) for t in raw_lines if t.strip())

            page_markdowns.append(f"<!-- page={page_num} -->\n\n{page_md}")

            conn.execute(
                text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                {"processed": page_num, "id": doc_id}
            )
            conn.commit()

        # Build full document markdown
        full_md = "\n\n---\n\n".join(page_markdowns)

        # Save to database
        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'pending', page_count = :count WHERE id = :id"),
            {"md": full_md, "count": total_pages, "id": doc_id}
        )
        conn.commit()
        logger.info("Document %d: saved %d chars of markdown, md_status=pending",
                     doc_id, len(full_md))
    finally:
        conn.close()

    _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)
```

- [ ] **Step 2: Add `structure_document_clauses()` endpoint (Phase 2 trigger)**

Add this new function and endpoint after `process_document()`:

```python
async def structure_document_clauses(doc_id: int):
    """Phase 2: Trigger DeepSeek structuring on reviewed markdown.
    Called by admin after markdown review is complete."""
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
```

And add the HTTP endpoint:

```python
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
```

- [ ] **Step 3: Clean up process_document imports — remove rule_engine references**

Remove the import of `split_clauses`, `extract_fields`, `segment_paragraphs`, `lines_from_ocr_blocks` from the import block in `process_document`:

```python
# REMOVED from inside process_document:
# from app.services.rule_engine import (
#     lines_from_ocr_blocks, segment_paragraphs, normalize_text,
#     split_clauses, extract_fields,
# )
```

Keep only what's still used (nothing from rule_engine in the new flow).

- [ ] **Step 4: Remove Typesense sync block from process_document**

Delete the entire Typesense sync section (lines 338-378 in the original file) since Typesense is not available:

```python
# Delete this entire block:
# Typesense sync — independent from vector embedding
# if all_clause_ids:
#     try:
#         ...
#     except Exception as e:
#         logger.warning("Typesense sync skipped for doc %d: %s", doc_id, e)
```

- [ ] **Step 5: Commit**

```bash
git add app/routers/documents.py
git commit -m "feat: rewrite process_document with two-phase Markdown+LLM pipeline"
```

---

### Task 5: Rule Engine Cleanup — Remove Regex Clause Splitting

**Files:**
- Modify: `app/services/rule_engine.py:182-327`

- [ ] **Step 1: Remove clause-splitting functions, keep normalize_text**

Delete from `rule_engine.py`:
- `_META_SECTIONS` set (lines ~186-191)
- `_META_PATTERN` regex (lines ~188-191)
- `_compute_section_path()` (lines ~194-201)
- `_parse_clause_start()` (lines ~204-246)
- `split_clauses()` (lines ~249-278)
- `extract_fields()` (lines ~307-327)
- `_derive_mandatory_type()` (lines ~283-291)
- `_extract_keywords()` (lines ~294-304)

Keep:
- `normalize_text()` and its helpers (`_FULL_TO_HALF`, `_PREFIX_PATTERNS`)
- `LineInfo` class
- `segment_paragraphs()`
- `_join_lines()`
- `lines_from_ocr_blocks()`
- `_SENTENCE_END` regex

Update the module docstring:

```python
"""规则引擎 — 文本归一化工具。

保留 normalize_text（Unicode 归一化、全半角统一）用于 OCR 后处理。
段落分割和条款拆分功能已迁移至 LLM 流水线。
"""
```

- [ ] **Step 2: Run test to verify normalize_text still works**

```bash
cd "D:\QReference to Standards"
"E:/ProgramData/envs/knowledge-base/python.exe" -c "
from app.services.rule_engine import normalize_text
result = normalize_text('Ｈello １２３　test')
assert result == 'Hello 123 test', f'Got: {result}'
print('normalize_text OK:', result)
"
```

Expected: "Hello 123 test"

- [ ] **Step 3: Commit**

```bash
git add app/services/rule_engine.py
git commit -m "refactor: remove regex clause splitting, keep normalize_text for OCR post-processing"
```

---

### Task 6: Ask Endpoint — RAG Mode with Markdown Fragments

**Files:**
- Modify: `app/routers/ask.py:1-42`
- Modify: `app/schemas/schemas.py:73-76`

- [ ] **Step 1: Update AskRequest schema to support full RAG mode**

In `schemas.py`, make clause_ids optional for RAG mode (when search is done server-side):

```python
class AskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    clause_ids: List[int] = Field(default_factory=list, max_length=50)
    use_rag: bool = False
    doc_id: Optional[int] = None
```

- [ ] **Step 2: Rewrite ask.py to support RAG mode with markdown fragments**

```python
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
                # If specific clause_ids provided, fetch their md_offset/md_length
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
                    # Use all clauses from this doc (full markdown as context)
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
```

- [ ] **Step 3: Commit**

```bash
git add app/routers/ask.py app/schemas/schemas.py
git commit -m "feat: add RAG mode to ask endpoint with markdown fragment retrieval"
```

---

### Task 7: Admin Markdown Review UI — New Tab + Page-by-Page Editor

**Files:**
- Modify: `app/static/admin.html:28-44, 263`
- Modify: `app/static/js/app.js:1120-1345`
- Modify: `app/static/css/style.css`

- [ ] **Step 1: Add "Markdown Review" sidebar button and tab in admin.html**

After the existing "Clause Review" button in `<nav class="sidebar-nav">` (before the closing `</nav>`):

```html
<button data-tab="mdreview">
    <span class="nav-icon">&#x1F4D6;</span>
    Markdown 审核
</button>
```

Add the markdown review tab content after the `#tab-review` div and before the `</div>` closing the admin-content:

```html
<!-- Markdown Review Tab -->
<div class="tab-content" id="tab-mdreview">
    <div class="admin-header">
        <h3>Markdown 审核</h3>
        <span style="font-size:12px;color:var(--text-muted);margin-left:12px">
            对照原图修正 OCR 错误，确认后触发 DeepSeek 结构化
        </span>
    </div>
    <div class="mdreview-container">
        <div class="review-toolbar">
            <select id="mdreview-doc-select">
                <option value="">请选择待审核规范...</option>
            </select>
            <span id="mdreview-status" class="review-stats"></span>
        </div>
        <div class="mdreview-main" id="mdreview-main" style="display:none">
            <div class="mdreview-left">
                <div class="mdreview-page-nav">
                    <button id="mdreview-page-prev">← 上一页</button>
                    <span id="mdreview-page-info">第 1 / N 页</span>
                    <button id="mdreview-page-next">下一页 →</button>
                </div>
                <div class="mdreview-image-wrapper">
                    <img id="mdreview-page-image" src="" alt="页面图片">
                </div>
            </div>
            <div class="mdreview-right">
                <div class="mdreview-toolbar">
                    <button id="mdreview-edit-toggle" class="btn btn-sm">编辑 Markdown</button>
                    <button id="mdreview-save-page" class="btn btn-primary btn-sm">保存本页</button>
                </div>
                <div id="mdreview-preview" class="mdreview-preview"></div>
                <textarea id="mdreview-editor" class="mdreview-editor" style="display:none" rows="30"></textarea>
                <div class="mdreview-footer">
                    <button id="mdreview-complete" class="btn btn-primary">审核完成，触发 DeepSeek 结构化</button>
                </div>
            </div>
        </div>
    </div>
</div>
```

- [ ] **Step 2: Add Markdown review module in app.js**

Add after the `initAdminPage()` function and before the review module. Actually, append to the existing `initAdminPage()` — add `initMdReviewModule()` call in the startup section:

```javascript
// In the startup section of initAdminPage(), after initReviewModule():
initMdReviewModule();
```

Then add the new module:

```javascript
// ── Markdown Review ──

let mdReviewState = { docId: null, pages: [], currentPage: 1, totalPages: 0, mdContent: {} };

function initMdReviewModule() {
    const docSelect = document.getElementById('mdreview-doc-select');
    const editToggle = document.getElementById('mdreview-edit-toggle');
    const savePage = document.getElementById('mdreview-save-page');
    const completeBtn = document.getElementById('mdreview-complete');
    const prevPage = document.getElementById('mdreview-page-prev');
    const nextPage = document.getElementById('mdreview-page-next');

    if (!docSelect) return;

    docSelect.addEventListener('change', e => {
        if (e.target.value) openMdReviewDocument(parseInt(e.target.value));
    });
    editToggle.addEventListener('click', toggleMdReviewEditor);
    savePage.addEventListener('click', saveMdReviewPage);
    completeBtn.addEventListener('click', completeMdReview);
    prevPage.addEventListener('click', () => mdReviewNav(-1));
    nextPage.addEventListener('click', () => mdReviewNav(1));

    document.querySelector('[data-tab="mdreview"]')?.addEventListener('click', loadMdReviewDocs);
}

async function loadMdReviewDocs() {
    try {
        const data = await API.get('/api/documents');
        const sel = document.getElementById('mdreview-doc-select');
        sel.innerHTML = '<option value="">请选择待审核规范...</option>';
        for (const doc of data.documents || []) {
            if (doc.status === 'done') {
                sel.innerHTML += `<option value="${doc.id}">${escapeHtml((doc.code || '') + ' ' + (doc.title || ''))}</option>`;
            }
        }
        // Show status for selected doc
        if (mdReviewState.docId) {
            updateMdReviewStatus(mdReviewState.docId);
        }
    } catch (e) {
        console.error('loadMdReviewDocs:', e);
    }
}

async function updateMdReviewStatus(docId) {
    try {
        const doc = await API.get(`/api/documents/${docId}`);
        const statusEl = document.getElementById('mdreview-status');
        const statusMap = { pending: '待审核', reviewed: '已审核', done: '已完成' };
        statusEl.textContent = `状态: ${statusMap[doc.md_status] || doc.md_status || '未知'}`;
    } catch (e) { /* ignore */ }
}

async function openMdReviewDocument(docId) {
    mdReviewState.docId = docId;
    mdReviewState.currentPage = 1;
    mdReviewState.mdContent = {};

    try {
        const doc = await API.get(`/api/documents/${docId}`);
        const contentMd = doc.content_md || '';
        if (!contentMd) {
            showToast('该文档没有 Markdown 内容', 'error');
            document.getElementById('mdreview-main').style.display = 'none';
            return;
        }

        // Parse pages from markdown using <!-- page=N --> markers
        const pageRegex = /<!-- page=(\d+) -->/g;
        const pages = [];
        let lastIndex = 0;
        let lastPageNum = 1;
        let match;

        while ((match = pageRegex.exec(contentMd)) !== null) {
            if (lastIndex < match.index) {
                pages.push({ page: lastPageNum, content: contentMd.substring(lastIndex, match.index).trim() });
            }
            lastPageNum = parseInt(match[1]);
            lastIndex = match.index;
        }
        // Last page content
        if (lastIndex < contentMd.length) {
            pages.push({ page: lastPageNum, content: contentMd.substring(lastIndex).trim() });
        }

        if (pages.length === 0) {
            // No page markers — treat whole doc as one page
            pages.push({ page: 1, content: contentMd.trim() });
        }

        mdReviewState.pages = pages;
        mdReviewState.totalPages = pages.length;
        document.getElementById('mdreview-main').style.display = 'flex';
        loadMdReviewPage(1);
        updateMdReviewStatus(docId);
    } catch (e) {
        console.error('openMdReviewDocument:', e);
        showToast('加载失败: ' + (e.message || '未知错误'), 'error');
    }
}

function loadMdReviewPage(pageNum) {
    const page = mdReviewState.pages.find(p => p.page === pageNum);
    if (!page) return;

    mdReviewState.currentPage = pageNum;

    // Load page image
    const img = document.getElementById('mdreview-page-image');
    img.src = `/api/documents/${mdReviewState.docId}/page/${pageNum}?t=${Date.now()}`;

    // Restore saved edits or use original
    const content = mdReviewState.mdContent[pageNum] !== undefined
        ? mdReviewState.mdContent[pageNum] : page.content;

    // Render preview
    const preview = document.getElementById('mdreview-preview');
    if (typeof renderMarkdown === 'function') {
        preview.innerHTML = renderMarkdown(content, mdReviewState.docId);
    } else {
        preview.textContent = content;
    }

    // Sync editor
    const editor = document.getElementById('mdreview-editor');
    editor.value = content;

    // Reset to preview mode
    preview.style.display = 'block';
    editor.style.display = 'none';
    document.getElementById('mdreview-edit-toggle').textContent = '编辑 Markdown';

    // Update page nav
    document.getElementById('mdreview-page-info').textContent =
        `第 ${pageNum} / ${mdReviewState.totalPages} 页`;
    document.getElementById('mdreview-page-prev').disabled = pageNum <= 1;
    document.getElementById('mdreview-page-next').disabled = pageNum >= mdReviewState.totalPages;
}

function toggleMdReviewEditor() {
    const preview = document.getElementById('mdreview-preview');
    const editor = document.getElementById('mdreview-editor');
    const btn = document.getElementById('mdreview-edit-toggle');

    if (editor.style.display === 'none') {
        preview.style.display = 'none';
        editor.style.display = 'block';
        btn.textContent = '预览';
    } else {
        // Update preview from editor content
        const content = editor.value;
        if (typeof renderMarkdown === 'function') {
            preview.innerHTML = renderMarkdown(content, mdReviewState.docId);
        } else {
            preview.textContent = content;
        }
        preview.style.display = 'block';
        editor.style.display = 'none';
        btn.textContent = '编辑 Markdown';
    }
}

function saveMdReviewPage() {
    const pageNum = mdReviewState.currentPage;
    const editor = document.getElementById('mdreview-editor');
    const content = editor.value;

    mdReviewState.mdContent[pageNum] = content;

    // Update preview
    const preview = document.getElementById('mdreview-preview');
    if (typeof renderMarkdown === 'function') {
        preview.innerHTML = renderMarkdown(content, mdReviewState.docId);
    } else {
        preview.textContent = content;
    }
    preview.style.display = 'block';
    document.getElementById('mdreview-editor').style.display = 'none';
    document.getElementById('mdreview-edit-toggle').textContent = '编辑 Markdown';

    showToast('本页已保存（本地）', 'success');
}

async function completeMdReview() {
    if (!confirm('确认 Markdown 审核完成？这将触发 DeepSeek 结构化处理，将 Markdown 解析为条款。')) return;

    // Build full markdown from all pages (with saved edits)
    let pages = mdReviewState.pages;
    let fullMd = '';
    for (const page of pages) {
        const content = mdReviewState.mdContent[page.page] !== undefined
            ? mdReviewState.mdContent[page.page] : page.content;
        if (fullMd) fullMd += '\n\n---\n\n';
        fullMd += `<!-- page=${page.page} -->\n\n${content}`;
    }

    try {
        // Save full markdown to server
        await API.put(`/api/documents/${mdReviewState.docId}/md`, { content_md: fullMd });

        // Mark as reviewed and trigger structuring
        const result = await API.post(`/api/documents/${mdReviewState.docId}/structure`);
        showToast(`结构化完成，共 ${result.total} 条条款`, 'success');
        updateMdReviewStatus(mdReviewState.docId);
    } catch (e) {
        showToast('操作失败: ' + (e.message || '未知错误'), 'error');
    }
}

function mdReviewNav(direction) {
    const newPage = mdReviewState.currentPage + direction;
    if (newPage >= 1 && newPage <= mdReviewState.totalPages) {
        loadMdReviewPage(newPage);
    }
}
```

- [ ] **Step 3: Add markdown save endpoint to documents.py**

Add a new endpoint for saving the full markdown after review:

```python
from app.schemas.schemas import MdUpdateRequest
```

In schemas.py, add:

```python
class MdUpdateRequest(BaseModel):
    content_md: str
```

Then add the endpoint in documents.py:

```python
@router.put("/{doc_id}/md")
def update_document_markdown(doc_id: int, req: MdUpdateRequest, user: dict = Depends(require_admin)):
    """Save reviewed markdown to document."""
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
```

- [ ] **Step 4: Add CSS styles for markdown review**

In `style.css`, add:

```css
/* ── Markdown Review ── */
.mdreview-container {
    display: flex;
    flex-direction: column;
    gap: 12px;
    height: calc(100vh - 160px);
}
.mdreview-main {
    display: flex;
    gap: 16px;
    flex: 1;
    min-height: 0;
}
.mdreview-left {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
}
.mdreview-right {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
}
.mdreview-page-nav {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 0;
}
.mdreview-page-nav button {
    padding: 4px 12px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text-primary);
    cursor: pointer;
    font-size: 13px;
}
.mdreview-page-nav button:disabled {
    opacity: 0.4;
    cursor: default;
}
.mdreview-image-wrapper {
    flex: 1;
    overflow: auto;
    background: #f0f0f0;
    border-radius: 8px;
    border: 1px solid var(--border);
}
.mdreview-image-wrapper img {
    max-width: 100%;
    display: block;
}
.mdreview-toolbar {
    display: flex;
    gap: 8px;
    justify-content: flex-end;
}
.mdreview-preview {
    flex: 1;
    overflow-y: auto;
    padding: 16px;
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 8px;
    font-size: 14px;
    line-height: 1.8;
}
.mdreview-editor {
    flex: 1;
    font-family: var(--font-mono);
    font-size: 13px;
    padding: 12px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text-primary);
    resize: none;
    outline: none;
}
.mdreview-footer {
    display: flex;
    justify-content: center;
    padding: 8px 0;
}
```

**[dark mode additions — in the .dark section of style.css]:**

```css
.mdreview-image-wrapper {
    background: #2a2a2a;
}
```

- [ ] **Step 5: Commit**

```bash
git add app/static/admin.html app/static/js/app.js app/static/css/style.css app/routers/documents.py app/schemas/schemas.py
git commit -m "feat: add Markdown review tab with page-by-page editor and DeepSeek trigger"
```

---

### Task 8: Update Imports, Fix Tests, Clean Up Stale Code

**Files:**
- Modify: `scripts/reprocess_docs.py`
- Modify: `tests/test_rule_engine.py`
- Modify: `app/routers/documents.py` (top-level imports)
- Delete: `app/services/typesense_service.py` (optional — if Typesense is permanently unused)

- [ ] **Step 1: Update `scripts/reprocess_docs.py` imports**

Remove imports of deleted rule_engine functions:

```python
# REMOVE these lines:
from app.services.rule_engine import split_clauses, extract_fields
```

Update the reprocess logic to match the new pipeline if used. Since reprocess should use the same process_document(), it already calls the updated function.

- [ ] **Step 2: Update test imports**

In `tests/test_rule_engine.py`, remove tests for `split_clauses`, `_parse_clause_start`, `extract_fields`. Keep tests for `normalize_text`. If no tests remain, rename the file to `test_text_normalizer.py`.

In other test files, remove imports of deleted functions.

- [ ] **Step 3: Clean up top-level imports in documents.py**

Remove unused imports:

```python
# REMOVE:
from app.services.typesense_service import delete_clause as typesense_delete_clause
from app.services.vector_service import embed_texts, batch_insert_vectors
```

Also update the `delete_document` endpoint to remove Typesense purge:

```python
# In delete_document(), remove the Typesense purge loop:
# for cid in ids:
#     try:
#         typesense_delete_clause(cid)
#     except Exception:
#         pass
```

- [ ] **Step 4: Commit**

```bash
git add scripts/reprocess_docs.py tests/ app/routers/documents.py
git commit -m "chore: clean up stale imports, update tests for rule engine removal"
```

---

## Spec Coverage Check

| Spec Requirement | Task |
|---|---|
| `documents.content_md` TEXT | Task 1 |
| `documents.md_status` VARCHAR | Task 1 |
| `clauses.md_offset` INT | Task 1 |
| `clauses.md_length` INT | Task 1 |
| PPStructureV3 → Markdown output | Task 2 (assembled from individual pipelines) |
| Markdown with table HTML / formula LaTeX | Task 2 (`assemble_page_markdown`) |
| Admin markdown review | Task 7 (mdreview tab) |
| DeepSeek structure_document | Task 3 |
| Delete split_clauses / _CLAUSE_PATTERNS / _META_SECTIONS | Task 5 |
| Keep normalize_text / term_library | Task 5 (unchanged) |
| Vectorization triggered after clause review | Task 4 (not in auto pipeline) |
| Ask endpoint RAG mode | Task 6 |
| Clause review md_offset → Markdown jump | Task 7 (md_offset saved, frontend link to be added in follow-up) |

---

## Execution Handoff

Two execution options:

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**
