# PDF Preview & Error Feedback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add PDF page preview sidebar and error feedback system (user annotates → admin edits clause).

**Architecture:** Page images are saved as JPEG during existing OCR pipeline, served via new FastAPI endpoint. Feedbacks table stores annotations and status; admin edit triggers vector re-indexing. Frontend uses 60% sidebar for preview and annotation canvas.

**Tech Stack:** FastAPI, MySQL, PyMuPDF, vanilla HTML/CSS/JS, sentence-transformers

---

### Task 1: Database schema — feedbacks table

**Files:**
- Modify: `app/database.py:62-72`

- [ ] **Step 1: Add feedbacks table definition**

In `app/database.py`, add the `feedbacks` table after `vss_clauses`:

```python
feedbacks = Table(
    "feedbacks", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("page_number", Integer),
    Column("bbox_json", Text),
    Column("description", Text, nullable=False),
    Column("correction", Text),
    Column("status", String(20), server_default=sa_text("'pending'")),
    Column("user_id", Integer, ForeignKey("users.id"), nullable=False),
    Column("admin_id", Integer, ForeignKey("users.id")),
    Column("admin_note", Text),
    Column("created_at", DateTime, server_default=func.now()),
    Column("processed_at", DateTime),
)
```

- [ ] **Step 2: Add is_corrected column to clauses**

Also in `app/database.py`, add the column to the existing `clauses` table definition. Since this is an existing table, we need an ALTER TABLE. Add after the `_ensure_indexes()` function:

```python
def _ensure_columns():
    """Ensure extra columns exist on existing tables (schema migrations)."""
    conn = get_connection()
    try:
        # clauses.is_corrected
        conn.execute(sa_text(
            "ALTER TABLE clauses ADD COLUMN is_corrected TINYINT(1) DEFAULT 0"
        ))
        conn.commit()
    except Exception:
        conn.rollback()  # column already exists
    finally:
        conn.close()
```

- [ ] **Step 3: Wire up _ensure_columns in init_db**

```python
def init_db():
    metadata.create_all(get_engine())
    _ensure_indexes()
    _ensure_columns()
```

- [ ] **Step 4: Commit**

```bash
git add app/database.py
git commit -m "feat: add feedbacks table and is_corrected column"
```

---

### Task 2: Save page images during document processing

**Files:**
- Modify: `app/routers/documents.py:51-135`
- Create: `data/page_images/` (managed by code)

- [ ] **Step 1: Add page image directory constant in config.py**

In `app/config.py`, add after `UPLOAD_DIR`:

```python
PAGE_IMAGES_DIR = DATA_DIR / "page_images"
PAGE_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
```

- [ ] **Step 2: Import PAGE_IMAGES_DIR and add save logic in process_document**

In `app/routers/documents.py`, add the import:

```python
from app.config import UPLOAD_DIR, PAGE_IMAGES_DIR
```

In `process_document()`, after the `images = pdf_to_images(file_path)` line and inside the page loop, add image saving before OCR:

```python
# Save page image for preview
page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
page_img_dir.mkdir(parents=True, exist_ok=True)
img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)
```

The modified page loop should look like:

```python
page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
page_img_dir.mkdir(parents=True, exist_ok=True)

for page_idx, img in enumerate(images):
    page_num = page_idx + 1

    # Save page image for preview
    img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

    try:
        blocks = ocr_page(img)
    except Exception as e:
        logger.error("OCR failed on page %d of doc %d: %s", page_num, doc_id, e)
        continue
    # ... rest of the loop unchanged
```

- [ ] **Step 3: Commit**

```bash
git add app/config.py app/routers/documents.py
git commit -m "feat: save page images as JPEG during document processing"
```

---

### Task 3: PDF page image API endpoint

**Files:**
- Modify: `app/routers/documents.py`
- Modify: `app/schemas/schemas.py`

- [ ] **Step 1: Add page image endpoint to documents.py**

Add after the existing `get_document_status()` endpoint:

```python
import os
from fastapi.responses import Response
from app.config import PAGE_IMAGES_DIR


@router.get("/{doc_id}/page/{page_num}")
def get_page_image(doc_id: int, page_num: int, user: dict = Depends(get_current_user)):
    """Return a specific PDF page as a JPEG image."""
    img_path = PAGE_IMAGES_DIR / str(doc_id) / f"{page_num}.jpg"
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Page image not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")
```

- [ ] **Step 2: Commit**

```bash
git add app/routers/documents.py
git commit -m "feat: add GET /api/documents/{id}/page/{num} endpoint"
```

---

### Task 4: Frontend — PDF preview sidebar panel

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/css/style.css`
- Modify: `app/static/js/app.js`

- [ ] **Step 1: Update index.html layout**

Replace the current `.results-layout` with a three-section layout:

```html
<div class="results-layout" id="results-layout">
  <div class="results-panel" id="results-panel">
    <div class="results-list" id="results">
      <div class="empty-state">
        <div class="empty-icon"></div>
        <p>输入问题开始搜索</p>
        <p class="empty-sub">系统将自动检索规范数据库中相关的条款</p>
      </div>
    </div>
    <div class="summary-panel" id="summary-panel" style="margin-top:16px">
      <h3>AI 总结要点</h3>
      <button class="summary-btn" id="summary-btn" style="display:none">AI 总结要点</button>
      <div class="summary-content" id="summary-content"></div>
    </div>
  </div>

  <div class="preview-panel" id="preview-panel" style="display:none">
    <div class="preview-header">
      <div>
        <div class="preview-doc-title" id="preview-doc-title"></div>
        <div class="preview-page-info" id="preview-page-info"></div>
      </div>
      <div class="preview-controls">
        <button class="preview-nav-btn" id="preview-prev" title="上一页">‹</button>
        <button class="preview-nav-btn" id="preview-next" title="下一页">›</button>
        <button class="preview-close" id="preview-close" title="关闭">✕</button>
      </div>
    </div>
    <div class="preview-image-container" id="preview-image-container">
      <img id="preview-image" class="preview-image" alt="PDF 页面预览">
    </div>
    <div class="preview-footer">
      <span class="preview-footer-label">跳转到</span>
      <input type="number" class="preview-page-input" id="preview-page-input" value="1" min="1">
      <span class="preview-footer-label" id="preview-total-pages">/ 0</span>
      <button class="preview-go-btn" id="preview-go-btn">跳转</button>
    </div>
  </div>
</div>
```

Remove the standalone `.summary-panel` div from the current template.

- [ ] **Step 2: Add preview panel CSS to style.css**

```css
/* ── PDF Preview Panel ── */
.results-layout.preview-active {
  grid-template-columns: minmax(0, 40%) minmax(0, 60%);
}

.results-panel {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.preview-panel {
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  height: fit-content;
  position: sticky;
  top: 88px;
  max-height: calc(100vh - 120px);
  animation: fadeSlideIn 0.3s ease;
}

.preview-header {
  padding: 14px 18px;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.preview-doc-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--accent);
  line-height: 1.3;
}

.preview-page-info {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 2px;
  font-family: var(--font-mono);
}

.preview-controls {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}

.preview-nav-btn, .preview-close {
  width: 32px;
  height: 32px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  transition: all var(--transition);
}

.preview-nav-btn:hover { background: var(--bg-card); color: var(--text-primary); }
.preview-close:hover { background: var(--danger-bg); color: var(--danger); border-color: transparent; }

.preview-image-container {
  flex: 1;
  background: #0B1120;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  overflow: auto;
  min-height: 400px;
  cursor: zoom-in;
}

.preview-image {
  max-width: 100%;
  height: auto;
  border-radius: 4px;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.5);
  transition: transform 0.2s ease;
  transform-origin: center center;
}

.preview-image.zoomed {
  cursor: zoom-out;
  transform: scale(1.5);
}

.preview-footer {
  padding: 10px 18px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  gap: 8px;
  justify-content: center;
}

.preview-footer-label {
  font-size: 12px;
  color: var(--text-muted);
}

.preview-page-input {
  width: 60px;
  padding: 4px 8px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 4px;
  color: var(--text-primary);
  font-size: 13px;
  text-align: center;
  font-family: var(--font-mono);
}

.preview-page-input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-glow);
  outline: none;
}

.preview-go-btn {
  padding: 4px 14px;
  background: var(--accent);
  border: none;
  border-radius: 4px;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.preview-go-btn:hover {
  background: var(--accent-soft);
}
```

- [ ] **Step 3: Add preview logic to app.js**

In the search page initialization, after the `doSearch()` function, add preview state and handlers:

```javascript
// ── PDF Preview ──
const previewPanel = document.getElementById('preview-panel');
const previewImage = document.getElementById('preview-image');
const previewDocTitle = document.getElementById('preview-doc-title');
const previewPageInfo = document.getElementById('preview-page-info');
const previewPageInput = document.getElementById('preview-page-input');
const previewTotalPages = document.getElementById('preview-total-pages');
const previewPrev = document.getElementById('preview-prev');
const previewNext = document.getElementById('preview-next');
const previewClose = document.getElementById('preview-close');
const previewGoBtn = document.getElementById('preview-go-btn');
const resultsLayout = document.getElementById('results-layout');

let previewState = null; // { docId, docTitle, pageNum, totalPages, totalPagesKnown }

async function openPreview(docId, docTitle, pageNum) {
  // First determine total pages from the document
  let totalPages = 1;
  try {
    const doc = await API.getDocument(docId);
    totalPages = doc.page_count || 1;
  } catch (e) { /* use default */ }

  previewState = { docId, docTitle, pageNum, totalPages };
  previewDocTitle.textContent = docTitle;
  updatePreviewPageInfo();
  await loadPreviewImage(pageNum);
  resultsLayout.classList.add('preview-active');
  previewPanel.style.display = 'flex';
}

function updatePreviewPageInfo() {
  if (!previewState) return;
  previewPageInfo.textContent = `第 ${previewState.pageNum} 页 / 共 ${previewState.totalPages} 页`;
  previewPageInput.value = previewState.pageNum;
  previewTotalPages.textContent = `/ ${previewState.totalPages}`;
  previewPrev.style.opacity = previewState.pageNum <= 1 ? '0.4' : '1';
  previewNext.style.opacity = previewState.pageNum >= previewState.totalPages ? '0.4' : '1';
}

async function loadPreviewImage(pageNum) {
  if (!previewState) return;
  previewImage.classList.remove('zoomed');
  previewImage.alt = '加载中...';
  previewImage.src = `/api/documents/${previewState.docId}/page/${pageNum}?t=${Date.now()}`;
}

function closePreview() {
  previewPanel.style.display = 'none';
  resultsLayout.classList.remove('preview-active');
  previewState = null;
  previewImage.src = '';
}

previewPrev.addEventListener('click', () => {
  if (!previewState || previewState.pageNum <= 1) return;
  previewState.pageNum--;
  updatePreviewPageInfo();
  loadPreviewImage(previewState.pageNum);
});

previewNext.addEventListener('click', () => {
  if (!previewState || previewState.pageNum >= previewState.totalPages) return;
  previewState.pageNum++;
  updatePreviewPageInfo();
  loadPreviewImage(previewState.pageNum);
});

previewClose.addEventListener('click', closePreview);

previewGoBtn.addEventListener('click', () => {
  if (!previewState) return;
  const target = parseInt(previewPageInput.value);
  if (target >= 1 && target <= previewState.totalPages) {
    previewState.pageNum = target;
    updatePreviewPageInfo();
    loadPreviewImage(target);
  }
});

previewPageInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') previewGoBtn.click();
});

// Toggle zoom on image click
previewImage.addEventListener('click', () => {
  previewImage.classList.toggle('zoomed');
});

// Keyboard shortcuts
document.addEventListener('keydown', (e) => {
  if (!previewState) return;
  if (e.key === 'Escape') closePreview();
  if (e.key === 'ArrowLeft') previewPrev.click();
  if (e.key === 'ArrowRight') previewNext.click();
});
```

- [ ] **Step 4: Update renderResults to add click handler and "查看原图" button**

Modify the `renderResults()` function's card HTML to include a preview link. Replace the current card template:

```javascript
html += `
  <div class="result-card ${staggerClass}" data-doc-id="${item.document.code ? 'search' : ''}">
    <div class="result-header">
      <div class="result-source">${escapeHtml(source)}${item.clause_number ? ' 第' + escapeHtml(item.clause_number) + '条' : ''}</div>
      <div class="result-score">${(item.score * 100).toFixed(0)}%</div>
    </div>
    <div class="result-content">${highlighted}</div>
    <div class="result-meta">
      <span class="page-indicator">第 ${item.page_number || '-'} 页</span>
      <span class="preview-link" data-doc-id="${item.clause_id}" data-page="${item.page_number || 1}">查看原图 →</span>
    </div>
  </div>
`;
```

After setting `resultsContainer.innerHTML = html`, add event delegation:

```javascript
// Preview link click — need to find doc_id from the item
resultsContainer.querySelectorAll('.preview-link').forEach((link, index) => {
  link.addEventListener('click', (e) => {
    e.stopPropagation();
    const item = lastResults[index];
    if (!item || !item.page_number) return;
    openPreview(
      /* We need doc_id — search results don't have it directly.
         We'll add doc_id to SearchResultItem in the next step */
    );
  });
});
```

Wait — the current `SearchResultItem` schema doesn't include `doc_id`. We need to add it. This will be handled in the search schema fix step below.

- [ ] **Step 5: Fix search schema to include doc_id**

In `app/schemas/schemas.py`, add `doc_id` to `SearchResultItem`:

```python
class SearchResultItem(BaseModel):
    clause_id: int
    doc_id: Optional[int] = None  # NEW
    clause_number: Optional[str] = None
    content: str
    page_number: Optional[int] = None
    document: DocumentInfo
    score: float
```

In `app/routers/search.py`, pass `doc_id` from the search result. The `SearchResult` model in `app/models.py` also needs it.

In `app/models.py`, add `doc_id` to `SearchResult`:

```python
class SearchResult:
    clause_id: int
    doc_id: Optional[int] = None  # NEW
    clause_number: Optional[str]
    content: str
    page_number: Optional[int]
    document_title: str
    document_code: Optional[str]
    score: float
```

In `app/services/vector_service.py`, in `search_similar()`, include `doc_id` in the clause query and return it. Modify the SELECT query:

```python
rows = conn.execute(
    text(f"""SELECT c.id, c.doc_id, c.clause_number, c.content, c.page_number,
                   d.title as doc_title, d.code as doc_code
            FROM clauses c
            JOIN documents d ON c.doc_id = d.id
            WHERE c.id IN ({placeholders})"""),
    params
).fetchall()
```

And in the result builder:

```python
return [
    SearchResult(
        clause_id=cid,
        doc_id=row_map[cid].doc_id,  # NEW
        clause_number=row_map[cid].clause_number,
        content=row_map[cid].content,
        # ...
    )
    for cid in clause_ids if cid in row_map
]
```

In `app/routers/search.py`:

```python
items = [
    SearchResultItem(
        clause_id=r.clause_id,
        doc_id=r.doc_id,  # NEW
        clause_number=r.clause_number,
        content=r.content,
        page_number=r.page_number,
        document=DocumentInfo(title=r.document_title, code=r.document_code),
        score=r.score
    )
    for r in results
]
```

- [ ] **Step 6: Update frontend card click to use doc_id**

Now the click handler works because `item.doc_id` is available:

```javascript
resultsContainer.querySelectorAll('.preview-link').forEach((link, index) => {
  link.addEventListener('click', (e) => {
    e.stopPropagation();
    const item = lastResults[index];
    if (!item || !item.page_number) return;
    openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
  });
});

// Also make the whole card clickable
resultsContainer.querySelectorAll('.result-card').forEach((card, index) => {
  card.addEventListener('click', (e) => {
    if (e.target.closest('.preview-link')) return;
    const item = lastResults[index];
    if (!item || !item.page_number) return;
    openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
  });
});
```

- [ ] **Step 7: Commit**

```bash
git add app/static/index.html app/static/css/style.css app/static/js/app.js \
       app/schemas/schemas.py app/routers/search.py app/services/vector_service.py
git commit -m "feat: add PDF page preview sidebar with zoom, navigation, and keyboard shortcuts"
```

---

### Task 5: Feedback API — user submit

**Files:**
- Create: `app/routers/feedback.py`
- Modify: `app/schemas/schemas.py`
- Modify: `app/main.py`

- [ ] **Step 1: Add feedback schemas**

In `app/schemas/schemas.py`:

```python
# ── Feedback ──

class FeedbackSubmit(BaseModel):
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    bboxes: Optional[list] = None  # [{"x1":int,"y1":int,"x2":int,"y2":int}, ...]
    description: str = Field(..., min_length=1, max_length=2000)
    correction: Optional[str] = Field(None, max_length=2000)

class FeedbackResponse(BaseModel):
    id: int
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    bbox_json: Optional[str] = None
    description: str
    correction: Optional[str] = None
    status: str
    username: str
    created_at: str

class FeedbackListResponse(BaseModel):
    feedbacks: List[FeedbackResponse]
    total: int

class FeedbackUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern=r"^(confirmed|completed|rejected)$")
    corrected_content: Optional[str] = None
    admin_note: Optional[str] = None
```

- [ ] **Step 2: Create routers/feedback.py**

```python
import json
import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user, require_admin
from app.schemas.schemas import (
    FeedbackSubmit, FeedbackResponse, FeedbackListResponse, FeedbackUpdate
)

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
        created_at=str(row.created_at) if row.created_at else ""
    )


@router.post("", response_model=dict)
def submit_feedback(req: FeedbackSubmit, user: dict = Depends(get_current_user)):
    """User submits error feedback."""
    conn = get_connection()
    try:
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
                "user_id": user["id"]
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
                text("""SELECT f.*, u.username FROM feedbacks f
                    JOIN users u ON f.user_id = u.id
                    WHERE f.status = :status ORDER BY f.created_at DESC"""),
                {"status": status}
            ).fetchall()
        else:
            rows = conn.execute(
                text("""SELECT f.*, u.username FROM feedbacks f
                    JOIN users u ON f.user_id = u.id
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
    row = conn.execute(
        text("""SELECT f.*, u.username FROM feedbacks f
            JOIN users u ON f.user_id = u.id
            WHERE f.id = :id"""),
        {"id": feedback_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Feedback not found")
    return _feedback_from_row(row)
```

- [ ] **Step 3: Register feedback router in main.py**

```python
from app.routers import auth, documents, search, ask, users, catalog, feedback

app.include_router(feedback.router)
```

- [ ] **Step 4: Commit**

```bash
git add app/routers/feedback.py app/schemas/schemas.py app/main.py
git commit -m "feat: add feedback API — user submit, admin list/detail"
```

---

### Task 6: Feedback API — admin edit and vector re-index

**Files:**
- Modify: `app/routers/feedback.py`
- Modify: `app/services/vector_service.py`

- [ ] **Step 1: Add update_clause_vector to vector_service.py**

```python
def update_clause_vector(clause_id: int, new_content: str):
    """Replace a single clause's vector after admin edits content."""
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE clauses SET content = :content, is_corrected = 1 WHERE id = :id"),
            {"content": new_content, "id": clause_id}
        )
        new_vec = embed_texts([new_content])[0]
        conn.execute(
            text("DELETE FROM vss_clauses WHERE rowid = :rowid"),
            {"rowid": clause_id}
        )
        from app.services.vector_service import batch_insert_vectors
        batch_insert_vectors([clause_id], [new_vec])
        conn.commit()
    finally:
        conn.close()
```

Wait, that's a circular import since `batch_insert_vectors` is in the same file. Let me fix:

```python
def update_clause_vector(clause_id: int, new_content: str):
    """Replace a single clause's vector after admin edits content."""
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE clauses SET content = :content, is_corrected = 1 WHERE id = :id"),
            {"content": new_content, "id": clause_id}
        )
        new_vec = embed_texts([new_content])[0]
        conn.execute(
            text("DELETE FROM vss_clauses WHERE rowid = :rowid"),
            {"rowid": clause_id}
        )
        conn.execute(
            text("INSERT INTO vss_clauses (rowid, embedding) VALUES (:rowid, :embedding)"),
            {"rowid": clause_id, "embedding": json.dumps(new_vec)}
        )
        conn.commit()
    finally:
        conn.close()
```

- [ ] **Step 2: Add admin update endpoint to feedback.py**

Add to `app/routers/feedback.py`:

```python
from app.services.vector_service import update_clause_vector
from datetime import datetime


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

        # Build update fields
        updates = {"status": req.status, "admin_id": admin["id"], "id": feedback_id}

        if req.status == "completed" or req.status == "rejected":
            updates["processed_at"] = datetime.now()

        if req.admin_note is not None:
            updates["admin_note"] = req.admin_note

        # Update feedback record
        set_clauses = []
        for field in ["status", "admin_id", "admin_note", "processed_at"]:
            if field in updates:
                set_clauses.append(f"{field} = :{field}")

        if set_clauses:
            conn.execute(
                text(f"UPDATE feedbacks SET {', '.join(set_clauses)} WHERE id = :id"),
                updates
            )

        # If admin is correcting the clause content
        if req.corrected_content and req.status == "completed":
            update_clause_vector(feedback.clause_id, req.corrected_content)

        conn.commit()
    finally:
        conn.close()

    return {"message": "反馈已更新"}
```

- [ ] **Step 3: Add import for datetime and update_clause_vector**

At the top of `app/routers/feedback.py`, add:
```python
from datetime import datetime
from app.services.vector_service import update_clause_vector
```

- [ ] **Step 4: Commit**

```bash
git add app/routers/feedback.py app/services/vector_service.py
git commit -m "feat: add admin feedback edit with vector re-indexing"
```

---

### Task 7: Frontend — annotation on PDF preview + feedback form

**Files:**
- Modify: `app/static/js/app.js`
- Modify: `app/static/css/style.css`

- [ ] **Step 1: Add feedback button to preview header**

In `app/static/index.html`, in the `.preview-header`, add after the controls:

```html
<button class="preview-feedback-btn" id="preview-feedback-btn">纠错</button>
```

- [ ] **Step 2: Add annotation CSS**

In `style.css`:

```css
/* ── Preview Feedback ── */
.preview-feedback-btn {
  padding: 4px 12px;
  border: 1px solid var(--danger);
  border-radius: 4px;
  background: transparent;
  color: var(--danger);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: all var(--transition);
  margin-left: auto;
}

.preview-feedback-btn:hover {
  background: var(--danger-bg);
}

.preview-feedback-btn.active {
  background: var(--danger);
  color: #fff;
}

.preview-image-container.annotating {
  cursor: crosshair;
}

.annotation-box {
  position: absolute;
  border: 2px solid var(--danger);
  background: rgba(239, 68, 68, 0.12);
  pointer-events: none;
  z-index: 10;
}

.annotation-box .annotation-delete {
  position: absolute;
  top: -8px;
  right: -8px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--danger);
  color: #fff;
  border: none;
  font-size: 10px;
  cursor: pointer;
  display: none;
  align-items: center;
  justify-content: center;
  pointer-events: auto;
}

.annotation-box:hover .annotation-delete {
  display: flex;
}

/* ── Feedback Modal ── */
.feedback-modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.6);
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  animation: fadeIn 0.2s ease;
}

@keyframes fadeIn {
  from { opacity: 0; }
  to { opacity: 1; }
}

.feedback-modal {
  width: 480px;
  max-height: 80vh;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 28px;
  position: relative;
  overflow-y: auto;
  box-shadow: 0 16px 48px rgba(0, 0, 0, 0.4);
}

.feedback-modal h3 {
  font-size: 16px;
  margin-bottom: 20px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.feedback-modal h3::before {
  content: '';
  width: 3px;
  height: 18px;
  background: var(--danger);
  border-radius: 2px;
}

.feedback-modal .form-group {
  margin-bottom: 16px;
}

.feedback-modal .form-group label {
  display: block;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  margin-bottom: 4px;
}

.feedback-modal .form-group textarea {
  width: 100%;
  padding: 10px 14px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-family: var(--font-body);
  font-size: 14px;
  color: var(--text-primary);
  outline: none;
  resize: vertical;
  min-height: 80px;
  transition: border-color var(--transition);
}

.feedback-modal .form-group textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-glow);
}

.feedback-modal .modal-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 20px;
}

.annotation-thumb {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  overflow: hidden;
  margin-bottom: 16px;
  max-height: 200px;
  position: relative;
}

.annotation-thumb img {
  width: 100%;
  height: auto;
  display: block;
}
```

- [ ] **Step 3: Add annotation + feedback form JS**

In `app/static/js/app.js`, add after the preview event listeners:

```javascript
// ── Annotation & Feedback ──
const feedbackBtn = document.getElementById('preview-feedback-btn');
const imageContainer = document.getElementById('preview-image-container');
let annotations = [];
let isAnnotating = false;
let annotStart = null;

feedbackBtn.addEventListener('click', () => {
  if (!previewState) return;
  isAnnotating = !isAnnotating;
  feedbackBtn.classList.toggle('active');
  imageContainer.classList.toggle('annotating', isAnnotating);

  if (!isAnnotating && annotations.length > 0) {
    showFeedbackForm();
  }
});

imageContainer.addEventListener('mousedown', (e) => {
  if (!isAnnotating) return;
  const rect = imageContainer.getBoundingClientRect();
  annotStart = {
    x: (e.clientX - rect.left) / rect.width * 100,
    y: (e.clientY - rect.top) / rect.height * 100
  };
});

imageContainer.addEventListener('mousemove', (e) => {
  if (!isAnnotating || !annotStart) return;
  const rect = imageContainer.getBoundingClientRect();
  const currentX = (e.clientX - rect.left) / rect.width * 100;
  const currentY = (e.clientY - rect.top) / rect.height * 100;

  // Remove live preview box
  const liveBox = imageContainer.querySelector('.annotation-box-live');
  if (liveBox) liveBox.remove();

  const box = document.createElement('div');
  box.className = 'annotation-box annotation-box-live';
  box.style.left = Math.min(annotStart.x, currentX) + '%';
  box.style.top = Math.min(annotStart.y, currentY) + '%';
  box.style.width = Math.abs(currentX - annotStart.x) + '%';
  box.style.height = Math.abs(currentY - annotStart.y) + '%';
  imageContainer.appendChild(box);
});

imageContainer.addEventListener('mouseup', (e) => {
  if (!isAnnotating || !annotStart) return;
  const rect = imageContainer.getBoundingClientRect();
  const endX = (e.clientX - rect.left) / rect.width * 100;
  const endY = (e.clientY - rect.top) / rect.height * 100;

  const x1 = Math.min(annotStart.x, endX);
  const y1 = Math.min(annotStart.y, endY);
  const x2 = Math.max(annotStart.x, endX);
  const y2 = Math.max(annotStart.y, endY);

  // Remove live box
  const liveBox = imageContainer.querySelector('.annotation-box-live');
  if (liveBox) liveBox.remove();

  // Only add if big enough
  if (Math.abs(x2 - x1) < 1 || Math.abs(y2 - y1) < 1) {
    annotStart = null;
    return;
  }

  annotations.push({ x1, y1, x2, y2 });

  const box = document.createElement('div');
  box.className = 'annotation-box';
  box.style.left = x1 + '%';
  box.style.top = y1 + '%';
  box.style.width = (x2 - x1) + '%';
  box.style.height = (y2 - y1) + '%';

  const del = document.createElement('button');
  del.className = 'annotation-delete';
  del.textContent = '✕';
  del.addEventListener('click', (ev) => {
    ev.stopPropagation();
    const idx = Array.from(imageContainer.querySelectorAll('.annotation-box')).indexOf(box);
    if (idx >= 0) annotations.splice(idx, 1);
    box.remove();
  });
  box.appendChild(del);
  imageContainer.appendChild(box);

  annotStart = null;
});

function showFeedbackForm() {
  // Create modal overlay
  const overlay = document.createElement('div');
  overlay.className = 'feedback-modal-overlay';
  overlay.innerHTML = `
    <div class="feedback-modal">
      <h3>提交纠错反馈</h3>
      ${annotations.length > 0 ? `
      <div class="annotation-thumb">
        <img src="${previewImage.src}" style="width:100%">
        ${annotations.map(a => `<div style="position:absolute;left:${a.x1}%;top:${a.y1}%;width:${a.x2-a.x1}%;height:${a.y2-a.y1}%;border:2px solid var(--danger);background:rgba(239,68,68,0.12);pointer-events:none"></div>`).join('')}
      </div>` : ''}
      <div class="form-group">
        <label>错误描述 *</label>
        <textarea id="feedback-desc" placeholder="请描述识别错误的具体内容，如：第3行应将"looo0"改为"1000""></textarea>
      </div>
      <div class="form-group">
        <label>建议修正</label>
        <textarea id="feedback-correction" placeholder="如有建议的修正文本，请填写"></textarea>
      </div>
      <div class="modal-actions">
        <button class="btn btn-ghost btn-sm" id="feedback-cancel">取消</button>
        <button class="btn btn-primary btn-sm" id="feedback-submit">提交反馈</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);

  overlay.querySelector('#feedback-cancel').addEventListener('click', () => {
    overlay.remove();
  });

  overlay.querySelector('#feedback-submit').addEventListener('click', async () => {
    const desc = overlay.querySelector('#feedback-desc').value.trim();
    if (!desc) {
      showToast('请填写错误描述', 'error');
      return;
    }

    // Find the matching search result item
    const item = lastResults.find(r => r.doc_id === previewState.docId && r.page_number === previewState.pageNum);
    if (!item) {
      showToast('无法关联到搜索结果', 'error');
      return;
    }

    try {
      await API.request('POST', '/api/feedback', {
        clause_id: item.clause_id,
        doc_id: previewState.docId,
        page_number: previewState.pageNum,
        bboxes: annotations.length > 0 ? annotations.map(a => ({
          x1: Math.round(a.x1), y1: Math.round(a.y1),
          x2: Math.round(a.x2), y2: Math.round(a.y2)
        })) : null,
        description: desc,
        correction: overlay.querySelector('#feedback-correction').value.trim() || null
      });
      showToast('感谢您的反馈，我们会尽快处理', 'success');
      overlay.remove();
      // Reset annotation mode
      isAnnotating = false;
      feedbackBtn.classList.remove('active');
      imageContainer.classList.remove('annotating');
      imageContainer.querySelectorAll('.annotation-box').forEach(el => el.remove());
      annotations = [];
    } catch (e) {
      showToast('提交失败: ' + e.message, 'error');
    }
  });
}
```

- [ ] **Step 4: Commit**

```bash
git add app/static/index.html app/static/css/style.css app/static/js/app.js
git commit -m "feat: add PDF annotation and feedback form"
```

---

### Task 8: Frontend — admin feedback management tab

**Files:**
- Modify: `app/static/admin.html`
- Modify: `app/static/js/app.js`
- Modify: `app/static/css/style.css`

- [ ] **Step 1: Add feedback tab to admin sidebar**

In `admin.html`, add a third sidebar button:

```html
<button data-tab="feedback">
  <span class="nav-icon">&#x1F4DD;</span>
  反馈管理
</button>
```

- [ ] **Step 2: Add feedback tab content**

```html
<div class="tab-content" id="tab-feedback">
  <div class="admin-header">
    <h3>反馈管理</h3>
    <div style="display:flex;gap:8px">
      <select id="feedback-status-filter" style="padding:6px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px">
        <option value="">全部状态</option>
        <option value="pending">待确认</option>
        <option value="confirmed">已确认</option>
        <option value="completed">已完成</option>
        <option value="rejected">已驳回</option>
      </select>
    </div>
  </div>

  <!-- Feedback detail view (hidden by default) -->
  <div id="feedback-detail" style="display:none;margin-bottom:24px">
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
      <button class="btn btn-ghost btn-sm" id="feedback-back">← 返回列表</button>
      <span style="font-size:14px;font-weight:600;color:var(--text-primary)" id="feedback-detail-title">反馈详情</span>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
      <div class="upload-form" style="margin-bottom:0">
        <h3>反馈信息</h3>
        <div style="font-size:13px;color:var(--text-secondary);line-height:1.8">
          <p><strong>提交用户：</strong><span id="fd-username"></span></p>
          <p><strong>文档：</strong><span id="fd-document"></span></p>
          <p><strong>页码：</strong><span id="fd-page"></span></p>
          <p><strong>状态：</strong><span id="fd-status"></span></p>
          <p><strong>提交时间：</strong><span id="fd-time"></span></p>
          <p style="margin-top:12px"><strong>错误描述：</strong></p>
          <p id="fd-description" style="background:var(--bg);padding:12px;border-radius:6px;margin-top:4px"></p>
          <p style="margin-top:12px"><strong>建议修正：</strong></p>
          <p id="fd-correction" style="background:var(--bg);padding:12px;border-radius:6px;margin-top:4px"></p>
        </div>
      </div>
      <div class="upload-form" style="margin-bottom:0">
        <h3>条文内容</h3>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:8px">当前条文内容（可编辑）</div>
        <textarea id="fd-clause-content" style="width:100%;min-height:200px;padding:12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical"></textarea>
        <div class="form-group" style="margin-top:12px">
          <label>管理员备注</label>
          <textarea id="fd-admin-note" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical;min-height:60px"></textarea>
        </div>
        <div style="display:flex;gap:8px;margin-top:16px">
          <button class="btn btn-primary btn-sm" id="fd-btn-confirm" style="background:var(--info)">确认反馈</button>
          <button class="btn btn-primary btn-sm" id="fd-btn-complete">修改并完成</button>
          <button class="btn btn-ghost btn-sm" id="fd-btn-reject" style="color:var(--danger);border-color:var(--danger)">驳回</button>
        </div>
      </div>
    </div>
  </div>

  <table class="doc-table" id="feedback-table">
    <thead>
      <tr>
        <th>ID</th>
        <th>用户</th>
        <th>文档</th>
        <th>页码</th>
        <th>描述</th>
        <th>状态</th>
        <th>时间</th>
      </tr>
    </thead>
    <tbody id="feedback-table-body">
      <tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>
    </tbody>
  </table>
</div>
```

- [ ] **Step 3: Add feedback management JS**

In `app/static/js/app.js`, inside `initAdminPage()`, add:

```javascript
// ── Feedback Management ──
const feedbackTableBody = document.getElementById('feedback-table-body');
const feedbackDetail = document.getElementById('feedback-detail');
const feedbackBack = document.getElementById('feedback-back');
const feedbackStatusFilter = document.getElementById('feedback-status-filter');

let allFeedbacks = [];

async function loadFeedbacks() {
  feedbackTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
  const status = feedbackStatusFilter.value;
  try {
    const path = status ? `/api/feedback?status=${status}` : '/api/feedback';
    const data = await API.request('GET', path);
    allFeedbacks = data.feedbacks;
    if (data.feedbacks.length === 0) {
      feedbackTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">暂无反馈</td></tr>';
      return;
    }
    let html = '';
    for (const fb of data.feedbacks) {
      const statusMap = { pending: '待确认', confirmed: '已确认', completed: '已完成', rejected: '已驳回' };
      const statusClass = { pending: 'status-pending', confirmed: 'status-processing', completed: 'status-done', rejected: 'status-failed' };
      html += `
        <tr style="cursor:pointer" data-fb-id="${fb.id}">
          <td style="font-family:var(--font-mono);font-size:12px">#${fb.id}</td>
          <td>${escapeHtml(fb.username)}</td>
          <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis">文档 #${fb.doc_id}</td>
          <td style="font-family:var(--font-mono);font-size:12px">${fb.page_number || '-'}</td>
          <td style="max-width:250px;overflow:hidden;text-overflow:ellipsis">${escapeHtml(fb.description.substring(0, 50))}${fb.description.length > 50 ? '...' : ''}</td>
          <td><span class="status-badge ${statusClass[fb.status] || 'status-pending'}">${statusMap[fb.status] || fb.status}</span></td>
          <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-muted)">${fb.created_at || '-'}</td>
        </tr>
      `;
    }
    feedbackTableBody.innerHTML = html;

    // Click to view detail
    feedbackTableBody.querySelectorAll('tr[data-fb-id]').forEach(row => {
      row.addEventListener('click', () => {
        const fb = allFeedbacks.find(f => f.id === parseInt(row.dataset.fbId));
        if (fb) showFeedbackDetail(fb);
      });
    });
  } catch (e) {
    feedbackTableBody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--danger);padding:32px">加载失败</td></tr>`;
  }
}

async function showFeedbackDetail(fb) {
  feedbackTableBody.parentElement.style.display = 'none';
  feedbackDetail.style.display = 'block';

  document.getElementById('fd-username').textContent = fb.username;
  document.getElementById('fd-document').textContent = `文档 #${fb.doc_id}`;
  document.getElementById('fd-page').textContent = fb.page_number || '-';

  const statusMap = { pending: '待确认', confirmed: '已确认', completed: '已完成', rejected: '已驳回' };
  const statusClass = { pending: 'status-pending', confirmed: 'status-processing', completed: 'status-done', rejected: 'status-failed' };
  document.getElementById('fd-status').innerHTML = `<span class="status-badge ${statusClass[fb.status]}">${statusMap[fb.status]}</span>`;

  document.getElementById('fd-time').textContent = fb.created_at || '-';
  document.getElementById('fd-description').textContent = fb.description || '(无)';
  document.getElementById('fd-correction').textContent = fb.correction || '(无)';

  // Load clause content
  try {
    const searchData = await API.request('GET', `/api/documents`);
    const clausesResp = await API.request('POST', '/api/search', {
      query: '.',
      doc_id: fb.doc_id,
      top_k: 100
    });
    // Find matching clause
    const matching = clausesResp.results.find(r => r.clause_id === fb.clause_id);
    document.getElementById('fd-clause-content').value = matching ? matching.content : '(无法加载条文内容)';
  } catch (e) {
    document.getElementById('fd-clause-content').value = '(加载失败)';
  }

  // Action buttons
  const confirmBtn = document.getElementById('fd-btn-confirm');
  const completeBtn = document.getElementById('fd-btn-complete');
  const rejectBtn = document.getElementById('fd-btn-reject');

  confirmBtn.onclick = async () => {
    await API.request('PUT', `/api/feedback/${fb.id}`, { status: 'confirmed' });
    showToast('已标记为已确认', 'success');
    loadFeedbacks();
    feedbackBack.click();
  };

  completeBtn.onclick = async () => {
    const content = document.getElementById('fd-clause-content').value.trim();
    if (!content) { showToast('条文内容不能为空', 'error'); return; }
    const note = document.getElementById('fd-admin-note').value.trim() || null;
    await API.request('PUT', `/api/feedback/${fb.id}`, {
      status: 'completed',
      corrected_content: content,
      admin_note: note
    });
    showToast('修改已保存，搜索索引已更新', 'success');
    loadFeedbacks();
    feedbackBack.click();
  };

  rejectBtn.onclick = async () => {
    const note = document.getElementById('fd-admin-note').value.trim() || null;
    await API.request('PUT', `/api/feedback/${fb.id}`, { status: 'rejected', admin_note: note });
    showToast('已驳回', 'success');
    loadFeedbacks();
    feedbackBack.click();
  };
}

feedbackBack.addEventListener('click', () => {
  feedbackDetail.style.display = 'none';
  feedbackTableBody.parentElement.style.display = '';
});

feedbackStatusFilter.addEventListener('change', loadFeedbacks);
```

Then add to the startup section:

```javascript
loadFeedbacks();
```

- [ ] **Step 4: Commit**

```bash
git add app/static/admin.html app/static/js/app.js app/static/css/style.css
git commit -m "feat: add admin feedback management tab with review and edit workflow"
```

---

### Task 9: Generate page images for existing documents

**Files:**
- Create: `scripts/backfill_page_images.py`

- [ ] **Step 1: Create backfill script**

This script generates page images for already-processed documents that were processed before we added image saving.

```python
"""Backfill page images for existing documents."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

from app.config import validate_config, PAGE_IMAGES_DIR
validate_config()

import pymysql
from app.config import DB_HOST, DB_USER, DB_PASSWORD, DB_NAME

conn = pymysql.connect(host=DB_HOST, user=DB_USER, password=DB_PASSWORD, database=DB_NAME)
cur = conn.cursor()
cur.execute("SELECT id, file_path, page_count FROM documents WHERE status = 'done' AND id NOT IN (SELECT DISTINCT doc_id FROM clauses WHERE is_corrected = 1)")
docs = cur.fetchall()
cur.close()
conn.close()

for doc_id, file_path, page_count in docs:
    img_dir = PAGE_IMAGES_DIR / str(doc_id)
    if img_dir.exists() and len(list(img_dir.glob("*.jpg"))) >= (page_count or 0):
        logger.info("Doc %d: images already exist, skipping", doc_id)
        continue

    logger.info("Doc %d: generating images...", doc_id)
    img_dir.mkdir(parents=True, exist_ok=True)

    try:
        import fitz
        pdf = fitz.open(file_path)
        for i in range(len(pdf)):
            page = pdf[i]
            pix = page.get_pixmap(dpi=200)
            from PIL import Image
            import io
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.save(str(img_dir / f"{i+1}.jpg"), "JPEG", quality=85)
            if (i + 1) % 20 == 0:
                logger.info("Doc %d: %d/%d pages", doc_id, i + 1, len(pdf))
        pdf.close()
        logger.info("Doc %d: complete (%d pages)", doc_id, len(pdf))
    except Exception as e:
        logger.error("Doc %d: failed: %s", doc_id, e)
```

- [ ] **Step 2: Run the backfill script**

```bash
cd /path/to/project && python scripts/backfill_page_images.py
```

Expected output:
```
2026-05-10 [INFO] Doc 1: generating images...
2026-05-10 [INFO] Doc 1: 20/62 pages
2026-05-10 [INFO] Doc 1: 40/62 pages
2026-05-10 [INFO] Doc 1: 60/62 pages
2026-05-10 [INFO] Doc 1: complete (62 pages)
2026-05-10 [INFO] Doc 5: generating images...
...
```

- [ ] **Step 3: Commit**

```bash
git add scripts/backfill_page_images.py
git commit -m "feat: add backfill script for existing document page images"
```

---

## Spec Coverage Check

| Spec Requirement | Implemented In |
|---|---|
| Save page images during processing | Task 2 |
| GET /api/documents/{id}/page/{num} endpoint | Task 3 |
| Frontend PDF preview sidebar (60% width) | Task 4 |
| Zoom, navigation, keyboard shortcuts | Task 4 |
| Search schema includes doc_id | Task 4 |
| feedbacks table | Task 1 |
| POST /api/feedback (user submit) | Task 5 |
| GET /api/feedback (admin list) | Task 5 |
| GET /api/feedback/{id} (admin detail) | Task 5 |
| PUT /api/feedback/{id} (admin update) | Task 6 |
| Vector re-indexing on clause edit | Task 6 |
| PDF annotation (bbox on preview image) | Task 7 |
| Feedback form modal | Task 7 |
| Admin feedback management tab | Task 8 |
| Status workflow (pending→confirmed→completed/rejected) | Task 6 |
| Backfill for existing documents | Task 9 |
