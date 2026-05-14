# Clause Review/Audit Feature Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add admin clause review/audit page with side-by-side page image + editable form, saving corrections as training samples.

**Architecture:** New API endpoints in documents.py → admin.html tab → JS review module. No DB changes needed (is_corrected column exists).

**Tech Stack:** FastAPI + vanilla JS + existing CSS

**Spec:** `docs/superpowers/specs/2026-05-14-clause-review-feature.md`

---

### Task 1: Backend — ClauseUpdateRequest schema + API endpoints

**Files:**
- Modify: `app/schemas/schemas.py` — add ClauseUpdateRequest
- Modify: `app/routers/documents.py` — add 4 endpoints

- [ ] **Step 1: Add ClauseUpdateRequest schema**

Append to `app/schemas/schemas.py`:

```python
from pydantic import BaseModel, Field

class ClauseUpdateRequest(BaseModel):
    clause_number: str | None = None
    clause_title: str | None = None
    content: str | None = None
    clause_type: str | None = None
    page_number: int | None = None
    keywords: str | None = None
    chapter_title: str | None = None
    is_corrected: bool | None = None
```

- [ ] **Step 2: Add clause list endpoint**

Append to `app/routers/documents.py` before the `delete_document` function:

```python
@router.get("/{doc_id}/clauses")
def list_clauses_for_review(
    doc_id: int,
    page: int | None = None,
    status: str | None = None,
    offset: int = 0,
    limit: int = 50,
    user: dict = Depends(require_admin)
):
    """List clauses for admin review."""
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
```

- [ ] **Step 3: Add single clause detail endpoint**

```python
@router.get("/clauses/{clause_id}")
def get_clause_detail(clause_id: int, user: dict = Depends(require_admin)):
    conn = get_connection()
    try:
        r = conn.execute(
            text("""SELECT c.*, d.title as doc_title, d.code as doc_code
                    FROM clauses c JOIN documents d ON c.doc_id = d.id
                    WHERE c.id = :id"""),
            {"id": clause_id}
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
```

- [ ] **Step 4: Add clause update endpoint**

```python
from app.schemas.schemas import ClauseUpdateRequest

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
            # Re-vectorize if content changed
            if "content" in updates:
                from app.services.vector_service import embed_texts, batch_insert_vectors
                vec = embed_texts([updates["content"]])
                batch_insert_vectors([clause_id], vec)

        return {"message": "Clause updated", "fields": list(updates.keys())}
    finally:
        conn.close()
```

- [ ] **Step 5: Add stats endpoint**

```python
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
```

- [ ] **Step 6: Verify syntax and commit**

```bash
"E:/ProgramData/envs/knowledge-base/python.exe" -c "import py_compile; py_compile.compile('app/routers/documents.py', doraise=True); py_compile.compile('app/schemas/schemas.py', doraise=True); print('OK')"
```

```bash
git add app/routers/documents.py app/schemas/schemas.py
git commit -m "feat: add clause review API endpoints (list/detail/update/stats)"
```

---

### Task 2: Frontend — Admin HTML + CSS layout

**Files:**
- Modify: `app/static/admin.html` — add tab and markup
- Modify: `app/static/css/style.css` — add review layout styles

- [ ] **Step 1: Add review tab to admin.html**

Insert after the existing tabs in admin.html's tab bar:

```html
<button class="admin-tab" data-tab="review">条款审核</button>
```

Insert after the existing tab panels in admin.html:

```html
<div class="admin-tab-panel" id="tab-review">
  <div class="review-container">
    <div class="review-toolbar">
      <select id="review-doc-select">
        <option value="">请选择规范...</option>
      </select>
      <input type="number" id="review-page-filter" placeholder="页码" min="1" style="width:70px">
      <select id="review-status-filter">
        <option value="">全部</option>
        <option value="uncorrected">未审核</option>
        <option value="corrected">已审核</option>
      </select>
      <span id="review-stats" class="review-stats"></span>
    </div>
    <div class="review-main">
      <div class="review-image-panel">
        <img id="review-page-image" src="" alt="原页面图片">
        <div class="review-image-controls">
          <button id="review-zoom-in">+</button>
          <button id="review-zoom-out">−</button>
          <button id="review-zoom-reset">重置</button>
        </div>
      </div>
      <div class="review-form-panel">
        <div class="review-form-header">
          <span id="review-clause-label">条款 #—</span>
          <span id="review-corrected-badge" class="badge-corrected" style="display:none">已审核</span>
        </div>
        <div class="review-form-fields">
          <label>编号 <input type="text" id="review-clause-number"></label>
          <label>标题 <input type="text" id="review-clause-title"></label>
          <label>类型
            <select id="review-clause-type">
              <option value="normal">正文</option>
              <option value="meta">元数据</option>
              <option value="appendix">附录</option>
            </select>
          </label>
          <label>页码 <input type="number" id="review-page-number" min="1"></label>
          <label>章节 <input type="text" id="review-chapter-title"></label>
          <label>关键词 <input type="text" id="review-keywords" placeholder="逗号分隔"></label>
          <label>正文
            <textarea id="review-content" rows="8"></textarea>
          </label>
        </div>
        <div class="review-form-actions">
          <button id="review-prev-btn" class="btn">← 上一条</button>
          <button id="review-save-btn" class="btn btn-primary">保存 (Ctrl+S)</button>
          <button id="review-next-btn" class="btn">下一条 →</button>
        </div>
        <div class="review-progress" id="review-progress"></div>
      </div>
    </div>
    <div class="review-clause-list" id="review-clause-list"></div>
  </div>
</div>
```

- [ ] **Step 2: Add CSS styles**

Append to `app/static/css/style.css`:

```css
/* ── Clause Review ── */
.review-container { display: flex; flex-direction: column; height: calc(100vh - 200px); }
.review-toolbar { display: flex; gap: 10px; align-items: center; padding: 12px 16px; background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle); flex-shrink: 0; }
.review-toolbar select, .review-toolbar input { padding: 6px 10px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: 13px; }
.review-stats { margin-left: auto; font-size: 13px; color: var(--text-secondary); }
.review-main { display: flex; flex: 1; overflow: hidden; }
.review-image-panel { flex: 1; position: relative; background: #1a1a2e; display: flex; align-items: center; justify-content: center; overflow: hidden; }
.review-image-panel img { max-width: 100%; max-height: 100%; object-fit: contain; transition: transform 0.2s; }
.review-image-controls { position: absolute; bottom: 12px; right: 12px; display: flex; gap: 4px; }
.review-image-controls button { width: 32px; height: 32px; border: 1px solid rgba(255,255,255,0.2); background: rgba(0,0,0,0.6); color: #fff; border-radius: 4px; cursor: pointer; font-size: 14px; }
.review-form-panel { width: 420px; flex-shrink: 0; display: flex; flex-direction: column; border-left: 1px solid var(--border); background: var(--bg-surface); }
.review-form-header { display: flex; justify-content: space-between; align-items: center; padding: 12px 16px; border-bottom: 1px solid var(--border-subtle); }
.review-form-header span { font-weight: 600; }
.badge-corrected { font-size: 11px; padding: 2px 8px; border-radius: 10px; background: #10b981; color: #fff; }
.review-form-fields { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.review-form-fields label { font-size: 12px; color: var(--text-secondary); display: flex; flex-direction: column; gap: 4px; }
.review-form-fields input, .review-form-fields select, .review-form-fields textarea { padding: 8px 10px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: 13px; font-family: inherit; }
.review-form-fields textarea { resize: vertical; min-height: 200px; line-height: 1.6; }
.review-form-actions { display: flex; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--border-subtle); }
.review-form-actions .btn { flex: 1; padding: 8px; text-align: center; border: 1px solid var(--border); border-radius: var(--radius-sm); cursor: pointer; font-size: 13px; background: var(--bg); color: var(--text); }
.review-form-actions .btn-primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.review-form-actions .btn-primary:hover { opacity: 0.9; }
.review-progress { padding: 8px 16px; font-size: 12px; color: var(--text-secondary); text-align: center; border-top: 1px solid var(--border-subtle); }
.review-clause-list { display: flex; flex-wrap: wrap; gap: 4px; padding: 8px 16px; overflow-y: auto; max-height: 80px; border-top: 1px solid var(--border-subtle); background: var(--bg-surface); }
.review-clause-item { width: 28px; height: 28px; display: flex; align-items: center; justify-content: center; font-size: 11px; border: 1px solid var(--border); border-radius: 4px; cursor: pointer; background: var(--bg); color: var(--text-secondary); }
.review-clause-item.current { border-color: var(--accent); color: var(--accent); font-weight: 700; }
.review-clause-item.corrected { background: #10b98120; border-color: #10b981; color: #10b981; }
```

- [ ] **Step 3: Commit**

```bash
git add app/static/admin.html app/static/css/style.css
git commit -m "feat: add clause review UI markup and styles"
```

---

### Task 3: Frontend — JavaScript review module

**Files:**
- Modify: `app/static/js/app.js` — add review module

- [ ] **Step 1: Add review state and helper functions**

Insert before the closing `</script>` or in the main app.js file (add new section `// ── Clause Review ──`):

```javascript
// ── Clause Review ──

let reviewState = {
  docId: null,
  clauses: [],
  currentIndex: 0,
  zoomLevel: 1,
};

const review = {
  get current() { return reviewState.clauses[reviewState.currentIndex]; },
};

async function loadReviewDocs() {
  const resp = await api.get('/api/documents');
  if (!resp.ok) return;
  const data = await resp.json();
  const sel = document.getElementById('review-doc-select');
  sel.innerHTML = '<option value="">请选择规范...</option>';
  for (const doc of data.documents || []) {
    if (doc.status === 'done') {
      sel.innerHTML += `<option value="${doc.id}">${escapeHtml(doc.code + ' ' + doc.title)}</option>`;
    }
  }
}

async function openReviewDocument(docId) {
  reviewState.docId = docId;
  reviewState.currentIndex = 0;
  reviewState.zoomLevel = 1;

  // Load all clauses
  const resp = await api.get(`/api/documents/${docId}/clauses?limit=500`);
  if (!resp.ok) return;
  const data = await resp.json();
  reviewState.clauses = data.items;
  reviewState.currentIndex = 0;

  // Update stats
  const statsResp = await api.get(`/api/documents/${docId}/clauses/stats`);
  if (statsResp.ok) {
    const stats = await statsResp.json();
    document.getElementById('review-stats').textContent =
      `共 ${stats.total} 条，已审核 ${stats.corrected} 条`;
  }

  renderClauseList();
  loadReviewClause(0);
}

function renderClauseList() {
  const container = document.getElementById('review-clause-list');
  let html = '';
  for (let i = 0; i < reviewState.clauses.length; i++) {
    const c = reviewState.clauses[i];
    const cls = [
      'review-clause-item',
      i === reviewState.currentIndex ? 'current' : '',
      c.is_corrected ? 'corrected' : '',
    ].filter(Boolean).join(' ');
    html += `<div class="${cls}" data-index="${i}" title="pg${c.page_number} ${c.clause_number}">${c.page_number}</div>`;
  }
  container.innerHTML = html;

  // Click handlers
  container.querySelectorAll('.review-clause-item').forEach(el => {
    el.addEventListener('click', () => {
      const idx = parseInt(el.dataset.index);
      loadReviewClause(idx);
    });
  });
}

function loadReviewClause(index) {
  reviewState.currentIndex = index;
  const c = reviewState.current;

  // Update page image
  const img = document.getElementById('review-page-image');
  img.src = `/api/documents/${reviewState.docId}/page/${c.page_number}?t=${Date.now()}`;
  img.style.transform = `scale(${reviewState.zoomLevel})`;

  // Fill form
  document.getElementById('review-clause-label').textContent = `条款 #${c.id}`;
  document.getElementById('review-clause-number').value = c.clause_number;
  document.getElementById('review-clause-title').value = c.clause_title;
  document.getElementById('review-content').value = c.content;
  document.getElementById('review-clause-type').value = c.clause_type;
  document.getElementById('review-page-number').value = c.page_number;
  document.getElementById('review-keywords').value = c.keywords;
  document.getElementById('review-chapter-title').value = c.chapter_title;

  const badge = document.getElementById('review-corrected-badge');
  badge.style.display = c.is_corrected ? 'inline' : 'none';

  // Progress
  document.getElementById('review-progress').textContent =
    `第 ${index + 1} / ${reviewState.clauses.length} 条`;

  // Update list highlight
  renderClauseList();
  document.getElementById('review-prev-btn').disabled = index === 0;
  document.getElementById('review-next-btn').disabled = index >= reviewState.clauses.length - 1;
}

async function saveReviewClause() {
  const c = reviewState.current;
  if (!c) return;

  const body = {
    clause_number: document.getElementById('review-clause-number').value,
    clause_title: document.getElementById('review-clause-title').value,
    content: document.getElementById('review-content').value,
    clause_type: document.getElementById('review-clause-type').value,
    page_number: parseInt(document.getElementById('review-page-number').value) || c.page_number,
    keywords: document.getElementById('review-keywords').value,
    chapter_title: document.getElementById('review-chapter-title').value,
    is_corrected: true,
  };

  const resp = await api.put(`/api/documents/clauses/${c.id}`, body);
  if (resp.ok) {
    c.is_corrected = true;
    Object.assign(c, body);
    loadReviewClause(reviewState.currentIndex);
    // Auto-advance to next
    if (reviewState.currentIndex < reviewState.clauses.length - 1) {
      setTimeout(() => loadReviewClause(reviewState.currentIndex + 1), 300);
    }
  } else {
    alert('保存失败');
  }
}

function reviewNav(direction) {
  const newIdx = reviewState.currentIndex + direction;
  if (newIdx >= 0 && newIdx < reviewState.clauses.length) {
    loadReviewClause(newIdx);
  }
}

function reviewZoom(factor) {
  reviewState.zoomLevel = Math.max(0.5, Math.min(3, reviewState.zoomLevel + factor));
  document.getElementById('review-page-image').style.transform = `scale(${reviewState.zoomLevel})`;
}

function reviewZoomReset() {
  reviewState.zoomLevel = 1;
  document.getElementById('review-page-image').style.transform = 'scale(1)';
}

// Event bindings (called on DOM ready or in existing init)
function initReviewModule() {
  document.getElementById('review-doc-select').addEventListener('change', e => {
    if (e.target.value) openReviewDocument(parseInt(e.target.value));
  });
  document.getElementById('review-page-filter').addEventListener('change', e => {
    const pg = parseInt(e.target.value);
    if (pg && reviewState.clauses.length) {
      const idx = reviewState.clauses.findIndex(c => c.page_number >= pg);
      if (idx >= 0) loadReviewClause(idx);
    }
  });
  document.getElementById('review-status-filter').addEventListener('change', e => {
    // Reload clauses with status filter
    const status = e.target.value;
    if (reviewState.docId) {
      api.get(`/api/documents/${reviewState.docId}/clauses?limit=500&status=${status}`)
        .then(r => r.json())
        .then(data => {
          reviewState.clauses = data.items;
          reviewState.currentIndex = 0;
          renderClauseList();
          if (data.items.length) loadReviewClause(0);
        });
    }
  });
  document.getElementById('review-save-btn').addEventListener('click', saveReviewClause);
  document.getElementById('review-prev-btn').addEventListener('click', () => reviewNav(-1));
  document.getElementById('review-next-btn').addEventListener('click', () => reviewNav(1));
  document.getElementById('review-zoom-in').addEventListener('click', () => reviewZoom(0.25));
  document.getElementById('review-zoom-out').addEventListener('click', () => reviewZoom(-0.25));
  document.getElementById('review-zoom-reset').addEventListener('click', reviewZoomReset);

  // Keyboard shortcuts
  document.addEventListener('keydown', e => {
    if (!document.getElementById('tab-review')?.classList.contains('active')) return;
    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
      e.preventDefault();
      saveReviewClause();
    }
    if (e.key === 'ArrowLeft' && !e.target.closest('input,textarea')) reviewNav(-1);
    if (e.key === 'ArrowRight' && !e.target.closest('input,textarea')) reviewNav(1);
  });

  // Load document list on tab activation
  document.querySelector('[data-tab="review"]')?.addEventListener('click', () => {
    loadReviewDocs();
  });
}

// Initialize on page load
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initReviewModule);
} else {
  initReviewModule();
}
```

- [ ] **Step 2: Verify the admin page loads correctly**

Start server and check:
```bash
curl -s http://localhost:8000/static/admin.html | grep "条款审核"
```

Expected: should find the new tab markup.

- [ ] **Step 3: Commit**

```bash
git add app/static/js/app.js
git commit -m "feat: add clause review JavaScript module"
```

---

### Task 4: Integration test

- [ ] **Step 1: Start server and test API endpoints**

```bash
DB_USER=root DB_PASSWORD=qwer1234 DB_HOST=localhost DB_PORT=3306 DB_NAME=knowledge_base \
  "E:/ProgramData/envs/knowledge-base/python.exe" run.py 8000 &
sleep 10
```

- [ ] **Step 2: Test clause list API**

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}' | python -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/documents/9/clauses?limit=3" | python -c "import sys,json; d=json.load(sys.stdin); print(f'total={d[\"total\"]}, items={len(d[\"items\"])}')"
```

Expected: `total=89, items=3`

- [ ] **Step 3: Test clause update API**

```bash
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"clause_number":"5.3.2","is_corrected":true}' \
  "http://localhost:8000/api/documents/clauses/5255" | python -c "import sys,json; print(json.load(sys.stdin))"
```

Expected: `{"message":"Clause updated","fields":["clause_number","is_corrected"]}`

- [ ] **Step 4: Test stats API**

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/documents/9/clauses/stats" | python -c "import sys,json; print(json.load(sys.stdin))"
```

Expected: total=89, corrected >= 1

- [ ] **Step 5: Commit if any fixes made**

```bash
git add -A && git commit -m "test: verify clause review API endpoints"
```
