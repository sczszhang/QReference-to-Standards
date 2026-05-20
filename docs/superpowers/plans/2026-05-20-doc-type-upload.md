# 文档上传类型选择功能实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在上传文档功能中增加"文档类型"选择（规范、收费标准、规章制度、法律法规、合同模板、技术方案），列表页支持按类型筛选和颜色标签展示。

**Architecture:** 数据库增加 `doc_type` 字段，后端上传接口接收并校验类型参数（规范类型额外校验 GB/T 编号格式），前端上传表单增加类型下拉并根据类型动态切换标签文案，列表页增加类型列和前端筛选。

**Tech Stack:** FastAPI, SQLAlchemy, Vanilla JS, MySQL

---

## 文件变更概览

| 文件 | 操作 | 说明 |
|------|------|------|
| `app/database.py` | 修改 | `_ensure_columns` 添加 `doc_type` 字段迁移 |
| `app/schemas/schemas.py` | 修改 | `DocumentResponse` 增加 `doc_type` 字段 |
| `app/routers/documents.py` | 修改 | `/upload` 增加 `doc_type` 参数，调整编号验证逻辑 |
| `app/static/admin.html` | 修改 | 上传表单增加类型下拉、动态标签；列表增加类型列和筛选；注释批量上传 |
| `app/static/js/app.js` | 修改 | 上传传 `doc_type`、列表渲染类型标签、类型筛选逻辑 |
| `app/static/css/style.css` | 修改 | 增加 `.type-badge` 及各色变体样式 |
| `tests/test_integration.py` | 修改 | 修改现有上传测试，增加 `doc_type` 相关断言 |

---

### Task 1: 数据库迁移 — documents 表增加 doc_type 字段

**Files:**
- Modify: `app/database.py:341`

- [ ] **Step 1: 在 `_ensure_columns` 中添加 `doc_type` 字段迁移**

在 `app/database.py` 的 `_ensure_columns` 函数末尾（所有现有字段迁移之后），添加：

```python
    # ── documents: doc_type ──
    inspector = inspect(engine)
    doc_cols = [col["name"] for col in inspector.get_columns("documents")]
    conn = get_connection()
    try:
        if "doc_type" not in doc_cols:
            try:
                conn.execute(sa_text(
                    "ALTER TABLE documents ADD COLUMN doc_type VARCHAR(50) NOT NULL DEFAULT '规范'"
                ))
                conn.commit()
            except Exception as e:
                logger.warning("Failed to add doc_type on documents: %s", e)
                conn.rollback()
    finally:
        conn.close()
```

- [ ] **Step 2: 验证数据库变更**

运行应用初始化，检查 `doc_type` 字段是否已添加：

```bash
cd "D:/QReference to Standards"
python -c "
from app.database import init_db
init_db()
print('DB init OK')
"
```

Expected: `DB init OK`（无报错）

- [ ] **Step 3: Commit**

```bash
git add app/database.py
git commit -m "feat: add doc_type column to documents table"
```

---

### Task 2: 后端 API — 上传接口增加 doc_type 参数和类型校验

**Files:**
- Modify: `app/schemas/schemas.py:86-100`
- Modify: `app/routers/documents.py:19-22, 353-402`

- [ ] **Step 1: 修改 DocumentResponse schema 增加 doc_type**

在 `app/schemas/schemas.py` 的 `DocumentResponse` 中，在 `md_status` 之后增加：

```python
class DocumentResponse(BaseModel):
    id: int
    title: str
    code: Optional[str] = None
    description: Optional[str] = None
    filename: Optional[str] = None
    page_count: int
    pages_total: int = 0
    pages_processed: int = 0
    status: str
    created_at: str
    content_md: Optional[str] = None
    md_status: Optional[str] = None
    pages_md: Optional[str] = None
    pages_reviewed: int = 0
    doc_type: Optional[str] = None   # <-- 新增
```

- [ ] **Step 2: 在 documents.py 顶部定义文档类型白名单**

在 `app/routers/documents.py` 的 `_CODE_PATTERN` 之后添加：

```python
_DOC_TYPES = {"规范", "收费标准", "规章制度", "法律法规", "合同模板", "技术方案"}
```

- [ ] **Step 3: 修改 upload_document 接口**

将 `app/routers/documents.py` 的 `upload_document` 函数（约第 353 行开始）替换为：

```python
@router.post("/upload", response_model=DocumentResponse)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(...),
    code: str = Form(...),
    description: str = Form(""),
    doc_type: str = Form("规范"),
    user: dict = Depends(require_admin)
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    if doc_type not in _DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"无效的文档类型，可选：{', '.join(sorted(_DOC_TYPES))}")

    if not code or not code.strip():
        raise HTTPException(status_code=400, detail="文档编号不能为空")

    if doc_type == "规范" and not _CODE_PATTERN.match(code):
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
```

关键变更点：
- `code: str = Form(...)` 从 `Form("")` 改为必填
- 增加 `doc_type` 参数和白名单校验
- 编号非空校验（所有类型）
- GB/T 格式校验仅在 `doc_type == "规范"` 时执行
- INSERT 语句增加 `doc_type` 字段
- 返回 `DocumentResponse` 时带上 `doc_type`

- [ ] **Step 4: 修改 _doc_from_row 辅助函数**

在 `app/routers/documents.py` 的 `_doc_from_row` 函数中，在 `pages_reviewed` 之后增加：

```python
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
        doc_type=getattr(row, "doc_type", "规范"),   # <-- 新增
    )
```

- [ ] **Step 5: 运行后端测试验证**

```bash
cd "D:/QReference to Standards"
pytest tests/test_integration.py::TestDocuments::test_upload_pdf -xvs
```

Expected: PASS（但可能因缺少 doc_type 参数而失败，见下一步测试修改）

- [ ] **Step 6: Commit**

```bash
git add app/schemas/schemas.py app/routers/documents.py
git commit -m "feat: add doc_type to upload API with type-aware validation"
```

---

### Task 3: 测试 — 修改现有测试并增加 doc_type 用例

**Files:**
- Modify: `tests/test_integration.py:113-180`

- [ ] **Step 1: 修改 test_upload_pdf 测试**

将 `tests/test_integration.py` 的 `test_upload_pdf` 替换为：

```python
    def test_upload_pdf(self, client, auth_header):
        """Upload a PDF → 200 + document info with pending status."""
        pdf_content = b"%PDF-1.4 fake pdf content for testing"
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={
                "title": "测试规范",
                "code": "GB/T 9999-2023",
                "doc_type": "规范",
            },
            files={"file": ("test.pdf", pdf_content, "application/pdf")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "测试规范"
        assert data["code"] == "GB/T 9999-2023"
        assert data["doc_type"] == "规范"
        assert data["status"] == "pending"
        assert data["id"] > 0
```

- [ ] **Step 2: 修改 test_get_document_by_id 测试**

在 `test_get_document_by_id` 的断言中增加 `doc_type`：

```python
    def test_get_document_by_id(self, client, auth_header):
        """Upload then GET by id → full document info."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "单文档查询测试", "code": "GB/T 9999-2023", "doc_type": "规范"},
            files={"file": ("doc.pdf", b"%PDF-1.4 content", "application/pdf")},
        )
        doc_id = resp.json()["id"]

        resp = client.get(f"/api/documents/{doc_id}", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "单文档查询测试"
        assert data["code"] == "GB/T 9999-2023"
        assert data["doc_type"] == "规范"
        assert data["id"] == doc_id
```

- [ ] **Step 3: 修改 test_get_document_status 和 test_list_after_upload**

这两个测试中上传请求也需要加上 `code` 和 `doc_type`：

`test_get_document_status`：
```python
    def test_get_document_status(self, client, auth_header):
        """GET document status endpoint."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "状态测试", "code": "STATUS-001", "doc_type": "收费标准"},
            files={"file": ("status.pdf", b"%PDF", "application/pdf")},
        )
        doc_id = resp.json()["id"]

        resp = client.get(f"/api/documents/{doc_id}/status", headers=auth_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == doc_id
        assert data["status"] == "done"
```

`test_list_after_upload`：
```python
    def test_list_after_upload(self, client, auth_header):
        """Upload a document, then list → total>=1."""
        client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "列表测试", "code": "LIST-001", "doc_type": "规章制度"},
            files={"file": ("list.pdf", b"%PDF", "application/pdf")},
        )
        resp = client.get("/api/documents", headers=auth_header)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1
```

- [ ] **Step 4: 增加非规范类型上传测试**

在 `TestDocuments` 类中增加新测试：

```python
    def test_upload_non_standard_type(self, client, auth_header):
        """Upload with non-standard doc_type → success, no GB/T validation."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "收费标准文件", "code": "收费标准-2024-001", "doc_type": "收费标准"},
            files={"file": ("fee.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["doc_type"] == "收费标准"
        assert data["code"] == "收费标准-2024-001"

    def test_upload_standard_with_bad_code(self, client, auth_header):
        """Upload 规范 with invalid code format → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "错误编号", "code": "BAD-CODE", "doc_type": "规范"},
            files={"file": ("bad.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "格式不正确" in resp.json()["detail"]

    def test_upload_missing_code(self, client, auth_header):
        """Upload without code → 400 (all types require code)."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "缺少编号", "doc_type": "规章制度"},
            files={"file": ("nocode.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "编号不能为空" in resp.json()["detail"]

    def test_upload_invalid_doc_type(self, client, auth_header):
        """Upload with invalid doc_type → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "错误类型", "code": "CODE-001", "doc_type": "不存在的类型"},
            files={"file": ("badtype.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 400
        assert "无效的文档类型" in resp.json()["detail"]
```

- [ ] **Step 5: 修改 test_upload_non_pdf_rejected 测试**

由于现在 `code` 是必填的，需要给这个测试也加上 `code`：

```python
    def test_upload_non_pdf_rejected(self, client, auth_header):
        """Upload a non-PDF file → 400."""
        resp = client.post(
            "/api/documents/upload",
            headers=auth_header,
            data={"title": "bad file", "code": "BAD-001", "doc_type": "规范"},
            files={"file": ("test.txt", b"not a pdf", "text/plain")},
        )
        assert resp.status_code == 400
        assert "pdf" in resp.json()["detail"].lower()
```

- [ ] **Step 6: 运行全部文档相关测试**

```bash
cd "D:/QReference to Standards"
pytest tests/test_integration.py::TestDocuments -xvs
```

Expected: 全部 PASS

- [ ] **Step 7: Commit**

```bash
git add tests/test_integration.py
git commit -m "test: add doc_type validation tests"
```

---

### Task 4: 前端 — 上传表单增加类型选择和动态标签

**Files:**
- Modify: `app/static/admin.html:69-104`
- Modify: `app/static/js/app.js`（上传表单相关代码）

- [ ] **Step 1: 修改 admin.html 上传表单**

将 `app/static/admin.html` 中 id 为 `upload-form` 的表单替换为：

```html
          <!-- Upload Form -->
          <form class="upload-form" id="upload-form" style="margin-bottom:24px">
            <h3>上传新文档</h3>
            <div class="form-row">
              <div class="form-group">
                <label>文档类型 *</label>
                <select name="doc_type" id="upload-doc-type" required style="padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:8px;color:var(--text-primary);font-size:14px;font-family:var(--font-body);outline:none">
                  <option value="规范">规范</option>
                  <option value="收费标准">收费标准</option>
                  <option value="规章制度">规章制度</option>
                  <option value="法律法规">法律法规</option>
                  <option value="合同模板">合同模板</option>
                  <option value="技术方案">技术方案</option>
                </select>
              </div>
            </div>
            <div class="form-row">
              <div class="form-group">
                <label id="upload-title-label">规范名称 *</label>
                <input type="text" name="title" required placeholder="如：1:500 1:1000 1:2000地形图图式">
              </div>
              <div class="form-group">
                <label id="upload-code-label">规范编号 *</label>
                <input type="text" name="code" required placeholder="如：GB/T 7929-2017">
              </div>
            </div>
            <div class="form-group">
              <label>描述</label>
              <input type="text" name="description" placeholder="文档内容简介（可选）">
            </div>
            <div class="form-group">
              <label>PDF 文件 *</label>
              <input type="file" name="file" accept=".pdf" required>
            </div>
            <button type="submit" class="btn btn-primary" style="width:auto">上传并处理</button>
            <span style="font-size:12px;color:var(--text-muted);margin-left:12px">上传后自动进行 OCR 识别和向量索引</span>
          </form>
```

- [ ] **Step 2: 注释掉批量上传区域**

将 `app/static/admin.html` 中批量上传的 `div` 用 HTML 注释包裹：

```html
          <!-- Batch Upload (temporarily disabled)
          <div class="upload-form">
            ...
          </div>
          -->
```

即把第 93-104 行包裹在 `<!-- ... -->` 中。

- [ ] **Step 3: 在 app.js 中添加上传表单类型切换逻辑**

在 `app.js` 中找到 `initAdminPage` 函数（或在 `upload-form` 事件监听附近），添加以下代码：

```javascript
  // 上传表单类型切换：动态调整标签文案
  const docTypeSelect = document.getElementById('upload-doc-type');
  if (docTypeSelect) {
    docTypeSelect.addEventListener('change', function() {
      const isStandard = this.value === '规范';
      document.getElementById('upload-title-label').textContent = isStandard ? '规范名称 *' : '文档名称 *';
      document.getElementById('upload-code-label').textContent = isStandard ? '规范编号 *' : '文档编号 *';
      document.querySelector('input[name="code"]').placeholder = isStandard ? '如：GB/T 7929-2017' : '请输入文档编号';
    });
  }
```

这段代码应放在 `initAdminPage` 函数中、上传表单 `submit` 事件监听器之前或之后。

- [ ] **Step 4: 修改 app.js 中的 uploadDocument 调用**

找到 `initAdminPage` 中 `upload-form` 的 `submit` 事件处理，确保 `formData` 包含 `doc_type`：

```javascript
  document.getElementById('upload-form').addEventListener('submit', async function(e) {
    e.preventDefault();
    const formData = new FormData(this);
    // doc_type 已包含在 form 中，无需额外添加
    try {
      const data = await API.uploadDocument(formData);
      showToast('上传成功：' + data.title, 'success');
      this.reset();
      // 重置标签回默认值
      document.getElementById('upload-title-label').textContent = '规范名称 *';
      document.getElementById('upload-code-label').textContent = '规范编号 *';
      document.querySelector('input[name="code"]').placeholder = '如：GB/T 7929-2017';
      document.getElementById('upload-doc-type').value = '规范';
      loadDocuments();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
```

如果原有代码已使用 `new FormData(this)`，则 `doc_type` 会自动包含（因为 select 的 name 是 `doc_type`）。只需确保表单重置时恢复默认标签即可。

- [ ] **Step 5: Commit**

```bash
git add app/static/admin.html app/static/js/app.js
git commit -m "feat: add doc_type selector to upload form with dynamic labels"
```

---

### Task 5: 前端 — 文档列表增加类型列、颜色标签和类型筛选

**Files:**
- Modify: `app/static/admin.html:107-124`
- Modify: `app/static/js/app.js`（文档列表渲染相关代码）
- Modify: `app/static/css/style.css`

- [ ] **Step 1: 修改 admin.html 文档列表表头和筛选区域**

将 `app/static/admin.html` 中文档列表区域（约第 107-124 行）替换为：

```html
          <!-- Document Table -->
          <div style="margin-top:28px">
            <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
              <select id="doc-type-filter" style="padding:8px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px">
                <option value="">全部类型</option>
                <option value="规范">规范</option>
                <option value="收费标准">收费标准</option>
                <option value="规章制度">规章制度</option>
                <option value="法律法规">法律法规</option>
                <option value="合同模板">合同模板</option>
                <option value="技术方案">技术方案</option>
              </select>
            </div>
            <table class="doc-table">
              <thead>
                <tr>
                  <th>文档名称</th>
                  <th>文档编号</th>
                  <th>类型</th>
                  <th>页数</th>
                  <th>状态 / 进度</th>
                  <th>上传时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody id="doc-table-body">
                <tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>
              </tbody>
            </table>
          </div>
```

变更点：
- 表头"规范名称"→"文档名称"，"规范编号"→"文档编号"
- 增加"类型"列（在编号之后）
- 增加类型筛选下拉框（表格上方）
- `colspan` 从 6 改为 7

- [ ] **Step 2: 在 app.js 中增加类型标签颜色映射和渲染逻辑**

在 `app.js` 的 `API` 对象之后（或 `initAdminPage` 之前），添加：

```javascript
const DOC_TYPE_COLORS = {
  '规范': '#F97316',
  '收费标准': '#22C55E',
  '规章制度': '#3B82F6',
  '法律法规': '#A855F7',
  '合同模板': '#06B6D4',
  '技术方案': '#6B7280',
};

function renderDocTypeBadge(type) {
  const color = DOC_TYPE_COLORS[type] || '#6B7280';
  return `<span class="type-badge" style="background:${color}20;color:${color};border:1px solid ${color}40">${escapeHtml(type || '规范')}</span>`;
}
```

- [ ] **Step 3: 修改 loadDocuments 和渲染逻辑**

在 `app.js` 的 `initAdminPage` 中，找到渲染文档列表的代码。假设当前渲染函数类似于：

```javascript
  async function loadDocuments() {
    const tbody = document.getElementById('doc-table-body');
    try {
      const data = await API.getDocuments();
      const docs = data.documents || [];
      // 保存到全局供筛选使用
      window._allDocuments = docs;
      renderDocumentRows(docs);
    } catch (e) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载失败</td></tr>';
    }
  }

  function renderDocumentRows(docs) {
    const tbody = document.getElementById('doc-table-body');
    if (docs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">暂无文档</td></tr>';
      return;
    }
    tbody.innerHTML = docs.map(doc => {
      const statusClass = doc.status === 'done' ? 'status-done' : doc.status === 'error' ? 'status-error' : 'status-pending';
      const statusText = { pending: '等待中', processing: '处理中', done: '已完成', error: '出错' }[doc.status] || doc.status;
      return `<tr>
        <td>${escapeHtml(doc.title)}</td>
        <td>${escapeHtml(doc.code || '')}</td>
        <td>${renderDocTypeBadge(doc.doc_type)}</td>
        <td>${doc.page_count || 0}</td>
        <td><span class="status-badge ${statusClass}">${statusText}</span></td>
        <td>${escapeHtml(doc.created_at ? doc.created_at.split('T')[0] : '')}</td>
        <td>
          <button class="btn btn-ghost btn-xs" onclick="viewDocument(${doc.id})">查看</button>
          <button class="btn btn-ghost btn-xs" onclick="deleteDocument(${doc.id})">删除</button>
        </td>
      </tr>`;
    }).join('');
  }
```

注意：如果原有 `loadDocuments` 函数已经存在，只需修改其中的渲染部分，增加 `doc.doc_type` 列和 `renderDocTypeBadge` 调用。同时确保 `colspan` 从 6 改为 7。

- [ ] **Step 4: 添加类型筛选事件监听**

在 `initAdminPage` 中添加：

```javascript
  const typeFilter = document.getElementById('doc-type-filter');
  if (typeFilter) {
    typeFilter.addEventListener('change', function() {
      const filter = this.value;
      const docs = window._allDocuments || [];
      if (!filter) {
        renderDocumentRows(docs);
      } else {
        renderDocumentRows(docs.filter(d => d.doc_type === filter));
      }
    });
  }
```

- [ ] **Step 5: 在 style.css 中添加类型标签样式**

在 `app/static/css/style.css` 末尾添加：

```css
.type-badge {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 10px;
  white-space: nowrap;
}
```

- [ ] **Step 6: 启动服务并验证前端**

```bash
cd "D:/QReference to Standards"
python run.py &
```

在浏览器中打开 http://localhost:8000/static/admin.html，验证：
1. 上传表单有"文档类型"下拉
2. 切换类型时标签文案变化
3. 列表显示"类型"列，有颜色标签
4. 类型筛选下拉可以过滤列表

- [ ] **Step 7: Commit**

```bash
git add app/static/admin.html app/static/js/app.js app/static/css/style.css
git commit -m "feat: add doc_type display and filter to document list"
```

---

## 自审检查

**1. Spec coverage：**
- ✅ 数据库增加 `doc_type` 字段 → Task 1
- ✅ 后端上传接口增加 `doc_type` 参数 → Task 2
- ✅ 编号验证按类型区分 → Task 2 Step 3
- ✅ 前端上传表单增加类型选择 → Task 4
- ✅ 动态标签切换 → Task 4 Step 3
- ✅ 列表显示类型列和颜色标签 → Task 5
- ✅ 列表类型筛选 → Task 5 Step 4
- ✅ 批量上传注释 → Task 4 Step 2
- ✅ 测试覆盖 → Task 3

**2. Placeholder scan：** 无 TBD/TODO/"implement later"。

**3. Type consistency：**
- `doc_type` 在 schema、API、前端、数据库中名称一致
- `_DOC_TYPES` 集合包含的 6 种类型与前端下拉、筛选选项一致
- `DocumentResponse.doc_type` 为 `Optional[str]`，与数据库允许 NULL 兼容（但默认 NOT NULL）

---

## 执行方式

Plan complete and saved to `docs/superpowers/plans/2026-05-20-doc-type-upload.md`. Two execution options:

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

Which approach?
