# 企业信息管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade enterprise info management from single-entry text system to multi-company, multi-category system with structured fields and scanned document uploads.

**Architecture:** Add `companies` table and `company_id` FK to existing `company_info` table. Each `company_info` entry's `content` field stores a category-specific JSON structure for typed fields, and `file_paths` stores a field-keyed JSON object mapping logical field names to file paths. Admin UI dynamically renders forms per category with dedicated file upload controls per field. Bid generation filters company info by selected company.

**Tech Stack:** FastAPI + SQLAlchemy (raw sqlalchemy) + SQLite + vanilla JS

---
### Task 1: Database migration — companies table + company_info schema update

**Files:**
- Modify: `app/database.py`
- Create: (migration handled inline in config or startup)

- [ ] **Step 1: Add `companies` table definition in `app/database.py`**

After the existing `company_info` table definition, add:

```python
companies = Table(
    "companies", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(255), nullable=False),
    Column("created_at", DateTime, server_default=func.now()),
    Column("updated_at", DateTime, server_default=func.now(), onupdate=func.now()),
)
```

- [ ] **Step 2: Add `company_id` column to `company_info` table**

Find the company_info Table definition and add the column:

```python
company_info = Table(
    "company_info", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("company_id", Integer, ForeignKey("companies.id"), nullable=True),  # ADD
    Column("category", String(50), nullable=False),
    ...
```

Also update the `file_paths` column default to `"{}"` instead of `"[]"`:

```python
    Column("file_paths", Text, default="{}"),  # was: Text
```

- [ ] **Step 3: Create migration function in `app/config.py` or a startup migration**

Add a `run_migration()` call in `app/main.py` startup that:

```python
def run_migration():
    conn = get_connection()
    try:
        inspector = inspect(conn)
        tables = inspector.get_table_names()

        if "companies" not in tables:
            companies.create(conn)
            conn.execute(companies.insert().values(name="默认公司"))
            conn.commit()

        if "company_info" in tables:
            cols = [c["name"] for c in inspector.get_columns("company_info")]
            if "company_id" not in cols:
                conn.execute(text("ALTER TABLE company_info ADD COLUMN company_id INTEGER REFERENCES companies(id)"))
                # Assign existing rows to default company
                default = conn.execute(companies.select().limit(1)).fetchone()
                if default:
                    conn.execute(company_info.update().values(company_id=default.id))
                conn.commit()
    finally:
        conn.close()
```

Add import: `from sqlalchemy import inspect, text`

- [ ] **Step 4: Verify migration by starting the app**

Run: `python run.py` (or the dev command)
Expected: App starts without error, `companies` table exists, `company_info.company_id` column exists.

- [ ] **Step 5: Commit**

```bash
git add app/database.py app/main.py
git commit -m "feat: add companies table and company_id to company_info"
```

---
### Task 2: Backend companies CRUD

**Files:**
- Modify: `app/routers/bid.py`
- Modify: `app/schemas/schemas.py`

- [ ] **Step 1: Add Company schemas in `app/schemas/schemas.py`**

After the existing CompanyInfo* classes, add:

```python
class CompanyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)

class CompanyUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)

class CompanyResponse(BaseModel):
    id: int
    name: str
    created_at: str = ""
    updated_at: str = ""

class CompanyListResponse(BaseModel):
    items: List[CompanyResponse]
    total: int
```

- [ ] **Step 2: Add companies CRUD endpoints in `app/routers/bid.py`**

Before the existing Company Info CRUD section, add:

```python
# ── Companies CRUD Endpoints ──

@router.get("/companies", response_model=CompanyListResponse)
async def list_companies(user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        rows = conn.execute(companies.select().order_by(companies.c.name)).fetchall()
    finally:
        conn.close()
    items = [CompanyResponse(id=r.id, name=r.name, created_at=str(r.created_at or ""), updated_at=str(r.updated_at or "")) for r in rows]
    return CompanyListResponse(items=items, total=len(items))

@router.post("/companies", response_model=CompanyResponse)
async def create_company(req: CompanyCreate, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        conn.execute(companies.insert().values(name=req.name))
        conn.commit()
        row = conn.execute(companies.select().order_by(companies.c.id.desc()).limit(1)).fetchone()
        return CompanyResponse(id=row.id, name=row.name, created_at=str(row.created_at or ""), updated_at=str(row.updated_at or ""))
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.put("/companies/{company_id}", response_model=CompanyResponse)
async def update_company(company_id: int, req: CompanyUpdate, user: dict = Depends(get_current_user)):
    if not req.name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    conn = get_connection()
    try:
        result = conn.execute(companies.update().where(companies.c.id == company_id).values(name=req.name))
        conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="公司不存在")
        row = conn.execute(companies.select().where(companies.c.id == company_id)).fetchone()
        return CompanyResponse(id=row.id, name=row.name, created_at=str(row.created_at or ""), updated_at=str(row.updated_at or ""))
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.delete("/companies/{company_id}")
async def delete_company(company_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        conn.execute(company_info.delete().where(company_info.c.company_id == company_id))
        result = conn.execute(companies.delete().where(companies.c.id == company_id))
        conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="公司不存在")
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
    return {"detail": "已删除"}
```

Add the imports at top of file:

```python
from app.database import get_connection, company_info, companies  # add "companies"
from app.schemas.schemas import (
    ...,
    CompanyCreate, CompanyUpdate, CompanyResponse, CompanyListResponse,  # ADD
)
```

- [ ] **Step 3: Commit**

```bash
git add app/schemas/schemas.py app/routers/bid.py
git commit -m "feat: add companies CRUD endpoints"
```

---
### Task 3: Update company_info API for company_id and structured file_paths

**Files:**
- Modify: `app/routers/bid.py`
- Modify: `app/schemas/schemas.py`

- [ ] **Step 1: Update CompanyInfoCreate/Update/Response schemas**

In `app/schemas/schemas.py`, update the schema classes:

```python
class CompanyInfoCreate(BaseModel):
    company_id: Optional[int] = None
    category: str = Field(..., pattern=r"^(basic_info|personnel|qualification|award|performance|other)$")
    title: str = Field(..., min_length=1, max_length=255)
    content: str = "{}"
    file_paths: str = "{}"
    sort_order: int = 0

class CompanyInfoUpdate(BaseModel):
    company_id: Optional[int] = None
    category: Optional[str] = Field(None, pattern=r"^(basic_info|personnel|qualification|award|performance|other)$")
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    content: Optional[str] = None
    file_paths: Optional[str] = None
    sort_order: Optional[int] = None
    # Add clear_files field to allow removing files
    clear_files: Optional[List[str]] = None  # list of field keys to clear

class CompanyInfoResponse(BaseModel):
    id: int
    company_id: Optional[int] = None
    category: str
    title: str
    content: str = "{}"
    file_paths: str = "{}"
    sort_order: int = 0
    created_at: str = ""
    updated_at: str = ""
```

- [ ] **Step 2: Update company_info list endpoint with company_id filter**

In `app/routers/bid.py`, modify `list_company_info`:

```python
@router.get("/company-info", response_model=CompanyInfoListResponse)
async def list_company_info(
    category: str = None,
    company_id: int = None,
    user: dict = Depends(get_current_user),
):
    conn = get_connection()
    try:
        query = company_info.select()
        conditions = []
        if category:
            conditions.append(company_info.c.category == category)
        if company_id:
            conditions.append(company_info.c.company_id == company_id)
        if conditions:
            query = query.where(*conditions)
        rows = conn.execute(query.order_by(company_info.c.sort_order)).fetchall()
    finally:
        conn.close()
    ...
```

- [ ] **Step 3: Update upload endpoint for field_key-based uploads**

Replace the existing `upload_company_doc` function:

```python
@router.post("/company-info/{item_id}/upload/{field_key}")
async def upload_company_doc(
    item_id: int,
    field_key: str,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    """Upload a scanned document for a specific field of a company info entry."""
    # Validate field_key is alphanumeric + underscore
    if not re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', field_key):
        raise HTTPException(status_code=400, detail="无效的字段名")

    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")

        company_id = row.company_id or 0
        # Save file to company-specific directory
        ext = Path(file.filename).suffix if file.filename else ".pdf"
        dest_dir = COMPANY_DOCS_DIR / str(company_id) / str(item_id)
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Remove old file for this field_key
        existing = json.loads(row.file_paths) if row.file_paths else {}
        old_path = existing.get(field_key)
        if old_path:
            Path(old_path).unlink(missing_ok=True)

        filename = f"{field_key}{ext}"
        dest = dest_dir / filename
        content = await file.read()
        dest.write_bytes(content)

        # Update file_paths
        existing[field_key] = str(dest)
        conn.execute(
            company_info.update().where(company_info.c.id == item_id).values(
                file_paths=json.dumps(existing, ensure_ascii=False)
            )
        )
        conn.commit()

        return {"detail": "上传成功", "field_key": field_key, "path": str(dest)}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
```

Add import at top: `import re`

- [ ] **Step 4: Add endpoint to delete a specific file by field_key**

```python
@router.delete("/company-info/{item_id}/files/{field_key}")
async def delete_company_file(
    item_id: int,
    field_key: str,
    user: dict = Depends(get_current_user),
):
    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")

        existing = json.loads(row.file_paths) if row.file_paths else {}
        old_path = existing.pop(field_key, None)
        if old_path:
            Path(old_path).unlink(missing_ok=True)

        conn.execute(
            company_info.update().where(company_info.c.id == item_id).values(
                file_paths=json.dumps(existing, ensure_ascii=False)
            )
        )
        conn.commit()
        return {"detail": "已删除"}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
```

- [ ] **Step 5: Update `get_company_info()` in `bid_service.py` to accept company_id**

```python
def get_company_info(company_id: int = None) -> dict:
    """Fetch all company info from the database, grouped by category."""
    conn = get_connection()
    try:
        query = company_info.select()
        if company_id:
            query = query.where(company_info.c.company_id == company_id)
        rows = conn.execute(query.order_by(company_info.c.category, company_info.c.sort_order)).fetchall()
    finally:
        conn.close()
    ...
```

And update the `_format_company_info_for_prompt` function to format structured content:

```python
def _format_company_info_for_prompt(company_info_dict: dict) -> str:
    """Format company info into a readable text block for LLM prompts."""
    if not company_info_dict:
        return ""
    parts = []
    for cat, items in company_info_dict.items():
        cat_label = CATEGORY_LABELS.get(cat, cat)
        parts.append(f"\n## {cat_label}")
        for item in items:
            parts.append(f"\n### {item['title']}")
            # Parse structured content
            content = item.get("content", "") or "{}"
            try:
                fields = json.loads(content) if isinstance(content, str) else content
            except json.JSONDecodeError:
                fields = {"内容": content}
            for k, v in fields.items():
                if v:
                    parts.append(f"- {k}: {v}")
            # Note attached files
            file_paths = item.get("file_paths", [])
            if file_paths:
                parts.append(f"- 附件: {', '.join(file_paths.keys())}")
    return "\n".join(parts)
```

**IMPORTANT:** Remove the `@functools.lru_cache` decorator from `get_company_info()` since the result now depends on company_id.

- [ ] **Step 6: Commit**

```bash
git add app/schemas/schemas.py app/routers/bid.py app/services/bid_service.py
git commit -m "feat: update company_info API for company_id and structured file upload"
```

---
### Task 4: Admin UI — company selector + company management

**Files:**
- Modify: `app/static/admin.html`
- Modify: `app/static/js/app.js`

- [ ] **Step 1: Add company selector UI in `admin.html`**

After the sidebar nav and before the tab-content div, add a company selector bar in the company tab content area:

In the company tab section, at the top:
```html
<div class="tab-content" id="tab-company">
  <div class="admin-header">
    <h3>企业信息管理</h3>
    <span style="font-size:12px;color:var(--text-muted)">预置企业信息，生成标书时自动关联</span>
  </div>

  <!-- Company selector -->
  <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px;padding:12px 16px;background:var(--bg-card);border:1px solid var(--border);border-radius:8px">
    <label style="font-size:13px;font-weight:600;white-space:nowrap">当前公司:</label>
    <select id="company-selector" style="flex:1;max-width:300px;padding:6px 10px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);border-radius:4px;font-size:13px">
      <option value="">加载中...</option>
    </select>
    <button class="btn btn-sm btn-ghost" onclick="showAddCompanyDialog()">+ 新增公司</button>
  </div>
  ...
```

- [ ] **Step 2: Add company CRUD functions in `app.js`**

```javascript
let _currentCompanyId = null;
let _companies = [];

async function loadCompanies() {
  try {
    const data = await API.request('GET', '/api/bid/companies');
    _companies = data.items || [];
    const selector = document.getElementById('company-selector');
    if (!selector) return;
    selector.innerHTML = _companies.map(c =>
      `<option value="${c.id}">${escapeHtml(c.name)}</option>`
    ).join('');
    // Restore last selection or pick first
    const saved = localStorage.getItem('_selectedCompanyId');
    if (saved && _companies.some(c => c.id == saved)) {
      selector.value = saved;
    }
    _currentCompanyId = parseInt(selector.value) || null;
    selector.addEventListener('change', () => {
      _currentCompanyId = parseInt(selector.value) || null;
      localStorage.setItem('_selectedCompanyId', _currentCompanyId);
      switchCompanyCategory(document.querySelector('.company-cat-btn.active')?.dataset.cat || 'basic_info');
    });
    // Trigger initial load
    if (_currentCompanyId) {
      switchCompanyCategory('basic_info');
    }
  } catch (e) {
    console.error('Failed to load companies:', e);
  }
}

function showAddCompanyDialog() {
  const name = prompt('请输入公司名称：');
  if (!name || !name.trim()) return;
  API.request('POST', '/api/bid/companies', { name: name.trim() }).then(() => {
    showToast('公司已添加', 'success');
    loadCompanies();
  }).catch(e => showToast('添加失败: ' + e.message, 'error'));
}
```

- [ ] **Step 3: Wire company loading into `initCompanyInfo`**

Modify the existing initCompanyInfo to call loadCompanies first:

```javascript
function initCompanyInfo() {
  loadCompanies();
  // existing category switching code ...
}
```

- [ ] **Step 4: Update all company info API calls to include company_id**

In `loadCompanyItems()`:
```javascript
const data = await API.request('GET', `/api/bid/company-info?category=${_companyCategory}${_currentCompanyId ? '&company_id=' + _currentCompanyId : ''}`);
```

In `saveCompanyItem()`:
```javascript
await API.request('POST', '/api/bid/company-info', {
  company_id: _currentCompanyId,
  category: _companyCategory,
  title,
  content: content || '{}',
  file_paths: '{}',
  sort_order: sortOrder,
});
```

- [ ] **Step 5: Commit**

```bash
git add app/static/admin.html app/static/js/app.js
git commit -m "feat: add company selector and company management to admin UI"
```

---
### Task 5: Admin UI — category-specific forms with file upload

**Files:**
- Modify: `app/static/admin.html`
- Modify: `app/static/js/app.js`

- [ ] **Step 1: Define category field configs in `app.js`**

```javascript
const COMPANY_CATEGORY_CONFIG = {
  basic_info: {
    label: '单位概况',
    fields: [
      { key: 'content', label: '详细内容', type: 'textarea' },
    ],
    fileFields: [],
  },
  personnel: {
    label: '人员信息',
    fields: [
      { key: 'title', label: '姓名', type: 'text' },
    ],
    fileFields: [
      { key: 'id_card_front', label: '身份证正面', accept: 'image/*,.pdf' },
      { key: 'id_card_back', label: '身份证反面', accept: 'image/*,.pdf' },
      { key: 'title_cert', label: '职称证书', accept: 'image/*,.pdf' },
      { key: 'practice_cert', label: '执业资格证书', accept: 'image/*,.pdf' },
      { key: 'degree_cert', label: '学历学位证书', accept: 'image/*,.pdf' },
    ],
  },
  qualification: {
    label: '资质证书',
    fields: [
      { key: 'grade', label: '资质等级', type: 'text', placeholder: '如：甲级、乙级' },
      { key: 'description', label: '资质内容', type: 'textarea', placeholder: '如：工程测量甲级资质' },
    ],
    fileFields: [
      { key: 'cert_file', label: '资质证书扫描件', accept: 'image/*,.pdf' },
    ],
  },
  award: {
    label: '获奖情况',
    fields: [
      { key: 'project', label: '项目名称', type: 'text' },
      { key: 'award_name', label: '奖项名称', type: 'text' },
      { key: 'issuer', label: '颁发单位', type: 'text' },
    ],
    fileFields: [
      { key: 'cert_file', label: '获奖证书扫描件', accept: 'image/*,.pdf' },
    ],
  },
  performance: {
    label: '过往业绩',
    fields: [
      { key: 'contract_name', label: '合同名称', type: 'text' },
      {
        key: 'contract_type', label: '合同类型', type: 'select',
        options: [
          { value: '承揽', label: '承揽合同（公司承接业务）' },
          { value: '委托', label: '委托合同（公司发包出去）' },
        ],
      },
      { key: 'amount', label: '合同金额', type: 'text', placeholder: '如：500000' },
      { key: 'sign_date', label: '签订时间', type: 'text', placeholder: '如：2025-03-15' },
      { key: 'client_name', label: '甲方名称', type: 'text', dependsOn: { field: 'contract_type', value: '承揽' } },
      { key: 'delegate_name', label: '乙方名称', type: 'text', dependsOn: { field: 'contract_type', value: '委托' } },
    ],
    fileFields: [
      { key: 'contract_file', label: '合同扫描件', accept: 'image/*,.pdf' },
    ],
  },
  other: {
    label: '其他',
    fields: [
      { key: 'content', label: '内容', type: 'textarea' },
    ],
    fileFields: [],
  },
};
```

- [ ] **Step 2: Replace the static form in `admin.html` with a dynamic section**

Replace the form section with a container that JS fills dynamically:

```html
<div class="upload-form" style="margin-bottom:20px">
  <h3 id="company-form-title">添加条目</h3>
  <div id="company-form-fields"></div>
  <div id="company-file-fields" style="margin-top:12px"></div>
  <div class="form-group" style="margin-top:12px">
    <label>排序</label>
    <input type="number" id="company-sort-input" value="0" style="width:80px">
  </div>
  <div style="display:flex;gap:8px;margin-top:12px">
    <button class="btn btn-primary" id="company-save-btn" style="width:auto">保存</button>
    <button class="btn btn-ghost btn-sm" id="company-cancel-btn" style="display:none">取消编辑</button>
  </div>
</div>
```

- [ ] **Step 3: Add renderForm() function in `app.js`**

```javascript
function renderCompanyForm(category, editData = null) {
  const config = COMPANY_CATEGORY_CONFIG[category];
  if (!config) return;

  const fieldsContainer = document.getElementById('company-form-fields');
  const fileContainer = document.getElementById('company-file-fields');

  // Render text/select fields
  let html = '';
  for (const field of config.fields) {
    const value = editData ? (editData.content ? (JSON.parse(editData.content)[field.key] || '') : '') : '';
    if (field.type === 'select') {
      const opts = field.options.map(o =>
        `<option value="${o.value}" ${value === o.value ? 'selected' : ''}>${o.label}</option>`
      ).join('');
      html += `<div class="form-group" id="field-group-${field.key}">
        <label>${field.label}</label>
        <select id="field-${field.key}" class="company-dynamic-field" style="width:100%;padding:6px 10px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);border-radius:4px;font-size:13px">${opts}</select>
      </div>`;
    } else {
      const placeholder = field.placeholder || '';
      if (field.type === 'textarea') {
        html += `<div class="form-group" id="field-group-${field.key}">
          <label>${field.label}</label>
          <textarea id="field-${field.key}" class="company-dynamic-field" rows="3" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical" placeholder="${placeholder}">${value}</textarea>
        </div>`;
      } else {
        html += `<div class="form-group" id="field-group-${field.key}">
          <label>${field.label}</label>
          <input type="text" id="field-${field.key}" class="company-dynamic-field" value="${value}" placeholder="${placeholder}" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);font-size:13px;outline:none;border-radius:4px">
        </div>`;
      }
    }
  }
  fieldsContainer.innerHTML = html;

  // Render file upload fields
  let fileHtml = '';
  const filePaths = editData ? (() => { try { return JSON.parse(editData.file_paths || '{}'); } catch { return {}; } })() : {};
  for (const ff of config.fileFields) {
    const uploaded = filePaths[ff.key];
    fileHtml += `<div class="form-group" style="margin-bottom:8px">
      <label style="display:block;font-size:13px;margin-bottom:4px">${ff.label}</label>
      <div style="display:flex;align-items:center;gap:8px">
        <input type="file" id="file-${ff.key}" accept="${ff.accept}" style="font-size:12px" ${editData ? `data-edit-id="${editData.id}"` : ''}>
        <span id="file-status-${ff.key}" style="font-size:12px;color:${uploaded ? 'var(--success)' : 'var(--text-muted)'}">${uploaded ? '✓ 已上传' : '未上传'}</span>
        ${uploaded ? `<button class="btn btn-xs btn-ghost" onclick="previewCompanyFile(${editData.id}, '${ff.key}')">预览</button>
        <button class="btn btn-xs btn-danger" onclick="deleteCompanyFile(${editData.id}, '${ff.key}')">删除</button>` : ''}
      </div>
    </div>`;
  }
  fileContainer.innerHTML = fileHtml;

  // Handle contract type dependency visibility
  if (category === 'performance') {
    const typeSelect = document.getElementById('field-contract_type');
    if (typeSelect) {
      const toggleFields = () => {
        const val = typeSelect.value;
        const clientGroup = document.getElementById('field-group-client_name');
        const delegateGroup = document.getElementById('field-group-delegate_name');
        if (clientGroup) clientGroup.style.display = val === '承揽' ? '' : 'none';
        if (delegateGroup) delegateGroup.style.display = val === '委托' ? '' : 'none';
      };
      typeSelect.addEventListener('change', toggleFields);
      toggleFields();
    }
  }
}
```

- [ ] **Step 4: Add file preview and delete functions**

```javascript
function previewCompanyFile(entryId, fieldKey) {
  // Open the file in a new tab - the backend serves from data/ directory
  // For now, use the stored file path
  const items = document.querySelectorAll('.company-item');
  // We'll enhance this with a dedicated preview endpoint
  showToast('预览功能开发中', 'info');
}

async function deleteCompanyFile(entryId, fieldKey) {
  if (!confirm('确定删除此文件？')) return;
  try {
    await API.request('DELETE', `/api/bid/company-info/${entryId}/files/${fieldKey}`);
    showToast('已删除', 'success');
    // Refresh the current item edit state
    const editData = window._companyEditData;
    if (editData && editData.id === entryId) {
      renderCompanyForm(document.querySelector('.company-cat-btn.active').dataset.cat, editData);
    }
    loadCompanyItems();
  } catch (e) {
    showToast('删除失败: ' + e.message, 'error');
  }
}
```

- [ ] **Step 5: Update saveCompanyItem to collect dynamic fields**

```javascript
async function saveCompanyItem() {
  const activeBtn = document.querySelector('.company-cat-btn.active');
  const category = activeBtn ? activeBtn.dataset.cat : 'basic_info';
  const config = COMPANY_CATEGORY_CONFIG[category];

  // Collect title from the form - for personnel, title = name
  const titleField = document.getElementById('field-title');
  let title;
  if (titleField) {
    title = titleField.value.trim();
  } else {
    title = document.getElementById('company-title-input').value.trim();
  }

  if (!title) {
    showToast('请输入名称/标题', 'error');
    return;
  }

  // Collect structured content
  const content = {};
  for (const field of config.fields) {
    if (field.key === 'title') continue; // title is stored separately
    const el = document.getElementById(`field-${field.key}`);
    if (el) content[field.key] = el.value.trim();
  }

  // Check for dependency fields
  if (category === 'performance' && content.contract_type === '承揽') {
    delete content.delegate_name;
  } else if (category === 'performance' && content.contract_type === '委托') {
    delete content.client_name;
  }

  const sortOrder = parseInt(document.getElementById('company-sort-input').value) || 0;

  try {
    if (_companyEditId) {
      await API.request('PUT', `/api/bid/company-info/${_companyEditId}`, {
        category,
        title,
        content: JSON.stringify(content, null, 2),
        sort_order: sortOrder,
      });
      showToast('已更新', 'success');
    } else {
      const result = await API.request('POST', '/api/bid/company-info', {
        company_id: _currentCompanyId,
        category,
        title,
        content: JSON.stringify(content, null, 2),
        file_paths: '{}',
        sort_order: sortOrder,
      });
      showToast('已添加', 'success');
    }
    _companyEditId = null;
    resetCompanyForm();
    loadCompanyItems();
  } catch (e) {
    showToast('保存失败: ' + e.message, 'error');
  }
}
```

- [ ] **Step 6: Update loadCompanyItems to show structured fields + file indicators**

```javascript
async function loadCompanyItems() {
  const container = document.getElementById('company-items-list');
  if (!container) return;
  container.innerHTML = '<p style="color:var(--text-muted);font-size:14px">加载中...</p>';

  try {
    const data = await API.request('GET', `/api/bid/company-info?category=${_companyCategory}${_currentCompanyId ? '&company_id=' + _currentCompanyId : ''}`);
    const items = data.items || [];

    if (items.length === 0) {
      container.innerHTML = '<p style="color:var(--text-muted);font-size:14px;text-align:center;padding:32px">暂无数据，请在上方添加</p>';
      return;
    }

    let html = '';
    for (const item of items) {
      const content = (() => { try { return JSON.parse(item.content || '{}'); } catch { return {}; } })();
      const filePaths = (() => { try { return JSON.parse(item.file_paths || '{}'); } catch { return {}; } })();
      const config = COMPANY_CATEGORY_CONFIG[_companyCategory];

      // Build content summary
      let summaryParts = [];
      if (config) {
        for (const field of config.fields) {
          if (field.key === 'title') continue;
          const val = content[field.key];
          if (val) summaryParts.push(`${field.label}: ${val}`);
        }
      }
      const summary = summaryParts.join(' | ');

      // Build file status indicators
      let fileStatusHtml = '';
      if (config) {
        fileStatusHtml = config.fileFields.map(ff => {
          const uploaded = !!filePaths[ff.key];
          return `<span style="font-size:11px;margin-right:8px;color:${uploaded ? 'var(--success)' : 'var(--text-muted)'}">${uploaded ? '✓' : '○'} ${ff.label}</span>`;
        }).join('');
      }

      html += `<div class="company-item">
        <div style="display:flex;justify-content:space-between;align-items:flex-start">
          <div>
            <strong style="font-size:15px;color:var(--text-primary)">${escapeHtml(item.title)}</strong>
            ${summary ? `<div style="font-size:13px;color:var(--text-secondary);margin-top:4px">${escapeHtml(summary)}</div>` : ''}
            ${fileStatusHtml ? `<div style="font-size:12px;margin-top:4px">${fileStatusHtml}</div>` : ''}
          </div>
          <div style="display:flex;gap:8px;flex-shrink:0">
            <button class="btn btn-ghost btn-xs" onclick="editCompanyItem(${item.id})">编辑</button>
            <button class="btn btn-danger btn-xs" onclick="deleteCompanyItem(${item.id})">删除</button>
          </div>
        </div>
      </div>`;
    }
    container.innerHTML = html;
  } catch (e) {
    container.innerHTML = `<p style="color:var(--danger);font-size:14px">加载失败: ${escapeHtml(e.message)}</p>`;
  }
}
```

- [ ] **Step 7: Update editCompanyItem to use the new form renderer**

```javascript
async function editCompanyItem(id) {
  try {
    const data = await API.request('GET', `/api/bid/company-info${_currentCompanyId ? '?company_id=' + _currentCompanyId : ''}`);
    const item = data.items.find(i => i.id === id);
    if (!item) { showToast('未找到条目', 'error'); return; }

    _companyEditId = id;
    _companyEditData = item;

    // Switch to the correct category tab
    document.querySelectorAll('.company-cat-btn').forEach(b => {
      b.classList.toggle('active', b.dataset.cat === item.category);
    });
    _companyCategory = item.category;

    // Render form with edit data
    renderCompanyForm(item.category, item);
    document.getElementById('company-sort-input').value = item.sort_order || 0;
    updateCompanyFormTitle();
    document.getElementById('company-cancel-btn').style.display = '';

    document.querySelector('.upload-form').scrollIntoView({ behavior: 'smooth' });
  } catch (e) {
    showToast('加载失败: ' + e.message, 'error');
  }
}
```

- [ ] **Step 8: Update resetCompanyForm**

```javascript
function resetCompanyForm() {
  _companyEditId = null;
  _companyEditData = null;
  const activeBtn = document.querySelector('.company-cat-btn.active');
  if (activeBtn) {
    renderCompanyForm(activeBtn.dataset.cat);
  }
  document.getElementById('company-sort-input').value = '0';
  updateCompanyFormTitle();
}
```

- [ ] **Step 9: Wire file upload on save — add file upload after saving entry**

In the file upload controls, add onchange handlers that upload as soon as a file is selected:

```javascript
// Add this to renderCompanyForm's file rendering loop
// After generating file upload HTML, add JS event listeners

// In renderCompanyForm, after setting fileContainer.innerHTML:
for (const ff of config.fileFields) {
  const input = document.getElementById(`file-${ff.key}`);
  if (input) {
    input.addEventListener('change', async function() {
      if (!this.files || !this.files[0]) return;
      const editId = this.dataset.editId;
      if (!editId) {
        showToast('请先保存条目，再上传文件', 'info');
        this.value = '';
        return;
      }
      const formData = new FormData();
      formData.append('file', this.files[0]);
      try {
        await API.upload(`/api/bid/company-info/${editId}/upload/${ff.key}`, formData);
        showToast(`${ff.label}上传成功`, 'success');
        document.getElementById(`file-status-${ff.key}`).textContent = '✓ 已上传';
        document.getElementById(`file-status-${ff.key}`).style.color = 'var(--success)';
        loadCompanyItems();
      } catch (e) {
        showToast('上传失败: ' + e.message, 'error');
      }
    });
  }
}
```

Need to add an `API.upload` method in the API helper:

```javascript
// In the API helper, add:
static async upload(url, formData) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Authorization': `Bearer ${getToken()}` },
    body: formData,
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(err.detail || 'Upload failed');
  }
  return response.json();
}
```

- [ ] **Step 10: Commit**

```bash
git add app/static/admin.html app/static/js/app.js
git commit -m "feat: add category-specific dynamic forms with file upload UI"
```

---
### Task 6: File serving — preview uploaded files

**Files:**
- Modify: `app/routers/bid.py`

- [ ] **Step 1: Add file preview endpoint**

```python
@router.get("/company-info/{item_id}/files/{field_key}")
async def get_company_file(
    item_id: int,
    field_key: str,
    user: dict = Depends(get_current_user),
):
    """Serve a scanned document for preview/download."""
    conn = get_connection()
    try:
        row = conn.execute(
            company_info.select().where(company_info.c.id == item_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="条目不存在")
        file_paths = json.loads(row.file_paths) if row.file_paths else {}
        path = file_paths.get(field_key)
        if not path:
            raise HTTPException(status_code=404, detail="文件不存在")
        if not Path(path).exists():
            raise HTTPException(status_code=404, detail="文件已丢失")
    finally:
        conn.close()

    return FileResponse(path)
```

Add import: `from fastapi.responses import FileResponse`

- [ ] **Step 2: Update previewCompanyFile to use the endpoint**

```javascript
function previewCompanyFile(entryId, fieldKey) {
  window.open(`/api/bid/company-info/${entryId}/files/${fieldKey}`, '_blank');
}
```

- [ ] **Step 3: Commit**

```bash
git add app/routers/bid.py app/static/js/app.js
git commit -m "feat: add file preview endpoint for company docs"
```

---
### Task 7: Bid integration — company-aware info injection

**Files:**
- Modify: `app/services/bid_service.py`
- Modify: `app/routers/bid.py`

- [ ] **Step 1: Update `_format_company_info_for_prompt` to display structured data nicely**

```python
def _format_company_info_for_prompt(company_info_dict: dict) -> str:
    """Format company info into a readable text block for LLM prompts."""
    if not company_info_dict:
        return ""
    parts = []
    for cat in ["basic_info", "personnel", "qualification", "award", "performance"]:
        items = company_info_dict.get(cat, [])
        if not items:
            continue
        cat_label = CATEGORY_LABELS.get(cat, cat)
        parts.append(f"\n=== {cat_label} ===")
        for item in items:
            parts.append(f"\n## {item['title']}")
            content = item.get("content", "{}")
            try:
                fields = json.loads(content) if isinstance(content, str) else content
            except json.JSONDecodeError:
                fields = {"内容": content}
            for k, v in fields.items():
                if v:
                    parts.append(f"- {k}: {v}")
            # Note available attachments - LLM can mention them exist
            file_paths = item.get("file_paths", {})
            if file_paths:
                parts.append(f"- 附件: {', '.join(file_paths.keys())}")
    return "\n".join(parts)
```

- [ ] **Step 2: Update bid generation routes to accept company_id**

In `app/routers/bid.py`, update the routes that call `get_company_info()`:

For the single chapter generation (around line 147):
```python
company_info_dict = get_company_info(company_id=req.company_id)  # add company_id to request schema
```

For all-chapters generation (around line 194):
```python
company_info_dict = get_company_info(company_id=req.company_id)
```

- [ ] **Step 3: Add company_id to bid request schemas**

In `app/schemas/schemas.py`, find the chapter/generation request schemas and add company_id:

```python
class ChapterGenerateRequest(BaseModel):
    session_id: str
    chapter_title: str
    chapter_index: int
    total_chapters: int
    company_id: Optional[int] = None  # ADD

class AllChaptersRequest(BaseModel):
    session_id: str
    company_id: Optional[int] = None  # ADD
```

- [ ] **Step 4: Commit**

```bash
git add app/services/bid_service.py app/routers/bid.py app/schemas/schemas.py
git commit -m "feat: integrate company-aware info injection into bid generation"
```

---
### Task 8: Data migration utility

**Files:**
- Create: `scripts/migrate_company_info.py`

- [ ] **Step 1: Create migration script for existing data**

```python
"""Migrate existing company_info data to the new structure.

- Assign all existing entries to company_id=1 (default company)
- Convert file_paths from JSON array to JSON object
- Migrate physical files to new directory structure
"""
import json
import shutil
from pathlib import Path

from app.database import get_connection, company_info


def migrate():
    conn = get_connection()
    try:
        rows = conn.execute(company_info.select()).fetchall()
        for row in rows:
            # Convert file_paths from array to object
            old_paths = json.loads(row.file_paths) if row.file_paths else []
            new_paths = {}
            if isinstance(old_paths, list):
                for i, p in enumerate(old_paths):
                    key = f"file_{i}"
                    src = Path(p)
                    if src.exists():
                        company_id = row.company_id or 1
                        dest_dir = Path("data/company_docs") / str(company_id) / str(row.id)
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest = dest_dir / f"{key}{src.suffix}"
                        shutil.copy2(src, dest)
                        new_paths[key] = str(dest)
                    else:
                        new_paths[key] = str(p)

                conn.execute(
                    company_info.update().where(company_info.c.id == row.id).values(
                        file_paths=json.dumps(new_paths, ensure_ascii=False),
                        company_id=row.company_id or 1,
                    )
                )
                conn.commit()
                print(f"  Migrated entry {row.id}: {row.title}")
        print(f"Migration complete: {len(rows)} entries processed")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
```

- [ ] **Step 2: Run the migration**

```bash
python scripts/migrate_company_info.py
```

Expected: Existing entries updated to new file_paths format and company_id assigned.

- [ ] **Step 3: Commit**

```bash
git add scripts/migrate_company_info.py
git commit -m "feat: add company info data migration script"
```
