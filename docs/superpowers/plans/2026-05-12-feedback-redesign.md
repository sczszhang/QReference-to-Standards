# 纠错功能重新设计 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将纠错功能从画标注框改为填写位置描述提交，管理员处理时左侧 PDF 原图对照、右侧可编辑文本修改

**Architecture:** 前后端分离（FastAPI + 原生 JS）。后端改 schema 和 API 移除 bboxes、新增 location；前端重写用户纠错表单和管理员反馈详情页布局。

**Tech Stack:** FastAPI, SQLAlchemy, 原生 HTML/CSS/JS

---

### Task 1: Schema 层 — 更新 FeedbackSubmit 和 FeedbackResponse

**Files:**
- Modify: `app/schemas/schemas.py:111-131`

- [ ] **Step 1: 修改 FeedbackSubmit — 移除 bboxes、新增 location**

```python
class FeedbackSubmit(BaseModel):
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    location: str = Field(..., min_length=1, max_length=2000)
    description: str = Field(..., min_length=1, max_length=2000)
    correction: Optional[str] = Field(None, max_length=2000)
```

- [ ] **Step 2: 修改 FeedbackResponse — 移除 bbox_json、新增 location**

```python
class FeedbackResponse(BaseModel):
    id: int
    clause_id: int
    doc_id: int
    page_number: Optional[int] = None
    location: Optional[str] = None
    description: str
    correction: Optional[str] = None
    status: str
    username: str
    clause_content: Optional[str] = None
    created_at: str
```

---

### Task 2: 数据库 — feedbacks 表增加 location 列

**Files:**
- Modify: `app/database.py:98-107`

- [ ] **Step 1: 更新 feedbacks 表定义 — 移除 bbox_json、新增 location**

```python
feedbacks = Table(
    "feedbacks", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("clause_id", Integer, ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("page_number", Integer),
    Column("location", Text),             # 新增：用户描述的错误位置
    Column("description", Text, nullable=False),
    Column("correction", Text),
    Column("status", String(50), server_default=sa_text("'pending'")),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="SET NULL")),
    Column("admin_id", Integer, ForeignKey("users.id")),
    Column("admin_note", Text),
    Column("created_at", DateTime, server_default=func.now()),
    Column("processed_at", DateTime),
)
```

- [ ] **Step 2: 在 _ensure_columns() 中添加 location 列迁移逻辑**

```python
# ── feedbacks: location ──
fb_cols = [col["name"] for col in inspector.get_columns("feedbacks")]
if "location" not in fb_cols:
    conn = get_connection()
    try:
        conn.execute(sa_text(
            "ALTER TABLE feedbacks ADD COLUMN location TEXT"
        ))
        conn.commit()
    finally:
        conn.close()
```

---

### Task 3: 后端 API — 更新 submit_feedback 路由

**Files:**
- Modify: `app/routers/feedback.py:33-62`

- [ ] **Step 1: 修改 submit_feedback — 移除 bbox_json、写入 location**

```python
@router.post("", response_model=dict)
def submit_feedback(req: FeedbackSubmit, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        user_row = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": user["username"]}
        ).fetchone()
        if not user_row:
            raise HTTPException(status_code=401, detail="User not found")

        conn.execute(
            text("""INSERT INTO feedbacks
                (clause_id, doc_id, page_number, location, description, correction, user_id)
                VALUES (:clause_id, :doc_id, :page_number, :location, :description, :correction, :user_id)"""),
            {
                "clause_id": req.clause_id,
                "doc_id": req.doc_id,
                "page_number": req.page_number,
                "location": req.location,
                "description": req.description,
                "correction": req.correction,
                "user_id": user_row.id
            }
        )
        conn.commit()
    finally:
        conn.close()
    return {"message": "感谢您的反馈，我们会尽快处理"}
```

- [ ] **Step 2: 修改 _feedback_from_row — 移除 bbox_json、新增 location**

```python
def _feedback_from_row(row) -> FeedbackResponse:
    return FeedbackResponse(
        id=row.id,
        clause_id=row.clause_id,
        doc_id=row.doc_id,
        page_number=row.page_number,
        location=row.location,
        description=row.description,
        correction=row.correction,
        status=row.status,
        username=row.username,
        clause_content=getattr(row, "clause_content", None),
        created_at=str(row.created_at) if row.created_at else ""
    )
```

---

### Task 4: 前端 — 重写用户纠错提交流程

**Files:**
- Modify: `app/static/js/app.js:395-550`
- Modify: `app/static/index.html:57-82`

- [ ] **Step 1: 从 index.html 预览面板移除标注相关元素**

`index.html` 中：
- 移除 `preview-annot-layer` 整个 div（含 id 为 `preview-annot-layer` 的元素）
- 保留 `preview-image-container` 但将其内容简化为直接包含 img

改后结构：
```html
<div class="preview-image-container" id="preview-image-container">
  <img id="preview-image" class="preview-image" alt="PDF 页面预览">
</div>
```

- [ ] **Step 2: app.js — 移除所有标注相关代码**

删除以下内容（约 lines 395-485）：
- `imageContainer`, `annotLayer` DOM 引用
- `annotations`, `isAnnotating`, `annotStart` 状态变量
- `activateAnnotationMode()`, `resetAnnotationMode()` 函数
- `mousedown`, `mousemove`, `mouseup` 事件监听器
- `showFeedbackForm()` 函数及其内部所有代码
- 卡片点击事件中 `.feedback-link` 相关的 `e.stopPropagation()`

- [ ] **Step 3: app.js — 重写纠错按钮点击逻辑**

点击纠错 → 打开预览 + 在预览面板下方嵌入表单：

```javascript
// Feedback link click handler — open preview + show form
resultsContainer.querySelectorAll('.feedback-link').forEach((link, index) => {
  link.addEventListener('click', async (e) => {
    e.stopPropagation();
    const item = lastResults[index];
    if (!item || !item.page_number) return;
    await openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
    showFeedbackForm(item);
  });
});
```

- [ ] **Step 4: app.js — 实现 showFeedbackForm 函数**

在预览面板下方嵌入表单（替换旧的标注框表单）：

```javascript
function showFeedbackForm(item) {
  // Remove existing form if any
  const existing = document.getElementById('inline-feedback-form');
  if (existing) existing.remove();

  const form = document.createElement('div');
  form.id = 'inline-feedback-form';
  form.style.cssText = 'padding:16px;border-top:1px solid var(--border);background:var(--bg-card)';
  form.innerHTML = `
    <div style="font-size:13px;font-weight:600;margin-bottom:12px;color:var(--danger);display:flex;align-items:center;gap:6px">
      <span>提交纠错</span>
    </div>
    <div style="margin-bottom:10px">
      <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px">错误位置 *</label>
      <textarea id="fb-location" style="width:100%;padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical;min-height:60px" placeholder="如：第3段第2行，&quot;1:500&quot;写成了&quot;1:600&quot;"></textarea>
    </div>
    <div style="margin-bottom:12px">
      <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px">修正建议</label>
      <textarea id="fb-correction" style="width:100%;padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical;min-height:60px" placeholder="应改为..."></textarea>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end">
      <button class="btn btn-ghost btn-sm" id="fb-cancel">取消</button>
      <button class="btn btn-primary btn-sm" id="fb-submit" style="background:var(--danger);box-shadow:none">提交纠错</button>
    </div>
  `;
  document.getElementById('preview-panel').appendChild(form);

  document.getElementById('fb-cancel').addEventListener('click', () => {
    form.remove();
  });

  document.getElementById('fb-submit').addEventListener('click', async () => {
    const location = document.getElementById('fb-location').value.trim();
    if (!location) {
      showToast('请填写错误位置', 'error');
      return;
    }
    try {
      await API.request('POST', '/api/feedback', {
        clause_id: item.clause_id,
        doc_id: item.doc_id,
        page_number: item.page_number,
        location: location,
        description: location,
        correction: document.getElementById('fb-correction').value.trim() || null
      });
      showToast('感谢您的反馈，我们会尽快处理', 'success');
      form.remove();
    } catch (e) {
      showToast('提交失败: ' + e.message, 'error');
    }
  });
}
```

- [ ] **Step 5: 修改卡片点击事件 — 移除 feedback-link 的 stopPropagation**

```javascript
resultsContainer.querySelectorAll('.result-card').forEach((card, index) => {
  card.addEventListener('click', (e) => {
    if (e.target.closest('.preview-link')) return;
    // feedback-link 有自己的 handler，不需要在这里排除
    const item = lastResults[index];
    if (!item || !item.page_number) return;
    openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
  });
});
```

- [ ] **Step 6: 移除 openPreview 函数中对 annotLayer 的引用**

`openPreview` 中的 `preview-annot-layer` 相关 HTML 不再需要，确认 preview panel 的 HTML 结构已更新。

---

### Task 5: 管理后台 — 反馈详情页增加 PDF 预览

**Files:**
- Modify: `app/static/admin.html:143-179`
- Modify: `app/static/js/app.js:1003-1053`

- [ ] **Step 1: admin.html — 重写 feedback-detail 区域为左右分栏布局**

替换原有的纯文本详情为左右分栏：
- 左侧：PDF 预览面板（带页码导航）
- 右侧：用户反馈、可编辑条文内容、操作按钮

```html
<div id="feedback-detail" style="display:none;margin-bottom:24px">
  <div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
    <button class="btn btn-ghost btn-sm" id="feedback-back">← 返回列表</button>
    <span style="font-size:14px;font-weight:600;color:var(--text-primary)" id="feedback-detail-title">反馈详情</span>
  </div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;min-height:500px">
    <!-- Left: PDF Preview -->
    <div style="background:var(--bg-elevated);border:1px solid var(--border);border-radius:var(--radius);overflow:hidden;display:flex;flex-direction:column">
      <div style="padding:10px 14px;border-bottom:1px solid var(--border-subtle);display:flex;justify-content:space-between;align-items:center">
        <span id="fd-preview-title" style="font-size:13px;font-weight:600;color:var(--accent)"></span>
        <div style="display:flex;gap:4px">
          <button class="preview-nav-btn" id="fd-prev" title="上一页">‹</button>
          <button class="preview-nav-btn" id="fd-next" title="下一页">›</button>
        </div>
      </div>
      <div style="flex:1;background:#0B1120;display:flex;align-items:center;justify-content:center;padding:16px;overflow:auto;min-height:400px">
        <img id="fd-preview-image" style="max-width:100%;height:auto;border-radius:4px;box-shadow:0 4px 24px rgba(0,0,0,0.5)">
      </div>
      <div style="padding:8px 14px;border-top:1px solid var(--border-subtle);display:flex;align-items:center;gap:8px;justify-content:center">
        <span style="font-size:12px;color:var(--text-muted)">跳转到</span>
        <input type="number" id="fd-page-input" value="1" min="1" style="width:60px;padding:4px 8px;background:var(--bg);border:1px solid var(--border);border-radius:4px;color:var(--text-primary);font-size:13px;text-align:center;font-family:var(--font-mono)">
        <span style="font-size:12px;color:var(--text-muted)" id="fd-total-pages">/ 0</span>
        <button id="fd-page-go" style="padding:4px 14px;background:var(--accent);border:none;border-radius:4px;color:#fff;font-size:12px;font-weight:600;cursor:pointer">跳转</button>
      </div>
    </div>

    <!-- Right: Feedback Info + Editable Content -->
    <div style="display:flex;flex-direction:column;gap:12px">
      <div class="upload-form" style="margin:0;padding:16px">
        <h3 style="font-size:13px;margin-bottom:12px">反馈信息</h3>
        <div style="font-size:13px;color:var(--text-secondary);line-height:1.8">
          <p><strong>提交用户：</strong><span id="fd-username"></span></p>
          <p><strong>文档：</strong><span id="fd-document"></span></p>
          <p><strong>页码：</strong><span id="fd-page"></span></p>
          <p><strong>状态：</strong><span id="fd-status"></span></p>
          <p><strong>提交时间：</strong><span id="fd-time"></span></p>
          <p style="margin-top:10px"><strong>错误位置：</strong></p>
          <p id="fd-location" style="background:var(--bg);padding:10px;border-radius:6px;margin-top:4px;border-left:3px solid var(--warning)"></p>
          <p style="margin-top:10px"><strong>修正建议：</strong></p>
          <p id="fd-correction" style="background:var(--bg);padding:10px;border-radius:6px;margin-top:4px"></p>
        </div>
      </div>
      <div class="upload-form" style="margin:0;padding:16px;flex:1;display:flex;flex-direction:column">
        <h3 style="font-size:13px;margin-bottom:8px">条文内容（可编辑）</h3>
        <textarea id="fd-clause-content" style="flex:1;width:100%;min-height:150px;padding:10px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical"></textarea>
        <div style="margin-top:10px">
          <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px">管理员备注</label>
          <textarea id="fd-admin-note" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical;min-height:50px"></textarea>
        </div>
        <div style="display:flex;gap:8px;margin-top:12px">
          <button class="btn btn-primary btn-sm" id="fd-btn-confirm" style="background:var(--info)">确认反馈</button>
          <button class="btn btn-primary btn-sm" id="fd-btn-complete">修改并完成</button>
          <button class="btn btn-ghost btn-sm" id="fd-btn-reject" style="color:var(--danger);border-color:var(--danger)">驳回</button>
        </div>
      </div>
    </div>
  </div>
</div>
```

- [ ] **Step 2: app.js 中 initAdminPage — 重写 showFeedbackDetail 函数**

新函数功能：
1. 从 API 获取反馈详情（含 clause_content）
2. 从 API 获取文档信息（page_count）用于预览页数
3. 在左侧加载 PDF 页面图片
4. 在右侧填充反馈信息和可编辑文本
5. 绑定页码导航事件
6. 保留原有的状态变更操作（confirm/complete/reject）

关键代码：
```javascript
async function showFeedbackDetail(fb) {
    // 隐藏表格，显示详情
    feedbackTableBody.parentElement.style.display = 'none';
    feedbackDetail.style.display = 'block';

    // 填充反馈信息
    document.getElementById('fd-username').textContent = fb.username;
    document.getElementById('fd-document').textContent = `文档 #${fb.doc_id}`;
    document.getElementById('fd-page').textContent = fb.page_number || '-';
    document.getElementById('fd-time').textContent = fb.created_at || '-';
    document.getElementById('fd-location').textContent = fb.location || '(无)';
    document.getElementById('fd-correction').textContent = fb.correction || '(无)';

    // 状态
    const statusMap = { pending: '待确认', confirmed: '已确认', completed: '已完成', rejected: '已驳回' };
    const statusClass = { pending: 'status-pending', confirmed: 'status-processing', completed: 'status-done', rejected: 'status-failed' };
    document.getElementById('fd-status').innerHTML = `<span class="status-badge ${statusClass[fb.status]}">${statusMap[fb.status]}</span>`;

    // 条文内容
    document.getElementById('fd-clause-content').value = fb.clause_content || '';

    // 加载 PDF 预览
    let totalPages = 1;
    try {
        const doc = await API.getDocument(fb.doc_id);
        totalPages = doc.page_count || 1;
    } catch (e) {}
    document.getElementById('fd-preview-title').textContent = `文档 #${fb.doc_id}`;
    document.getElementById('fd-total-pages').textContent = `/ ${totalPages}`;

    let currentPage = fb.page_number || 1;
    function loadPage(p) {
        currentPage = Math.max(1, Math.min(p, totalPages));
        document.getElementById('fd-page-input').value = currentPage;
        document.getElementById('fd-preview-image').src = `/api/documents/${fb.doc_id}/page/${currentPage}?t=${Date.now()}`;
    }
    loadPage(currentPage);

    // 导航事件
    document.getElementById('fd-prev').onclick = () => loadPage(currentPage - 1);
    document.getElementById('fd-next').onclick = () => loadPage(currentPage + 1);
    document.getElementById('fd-page-go').onclick = () => {
        const target = parseInt(document.getElementById('fd-page-input').value);
        if (target >= 1 && target <= totalPages) loadPage(target);
    };
    document.getElementById('fd-page-input').addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('fd-page-go').click();
    });

    // 操作按钮（与原有逻辑一致）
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
```

---

### Task 6: CSS — 清理标注相关样式，新增表单样式

**Files:**
- Modify: `app/static/css/style.css`

- [ ] **Step 1: 移除标注相关样式**

删除以下 CSS 规则：
- `.preview-image-container.annotating` crosshair 样式（约 line 1416）
- `.annotation-box` 全部样式
- `.annotation-box .annotation-delete` 样式
- `.annotation-thumb` 样式
- `.preview-feedback-btn` 相关样式（如上一轮未删干净）
- `.preview-image-container.annotating` 样式

- [ ] **Step 2: 新增内联表单样式**

```css
/* ── Inline Feedback Form ── */
#inline-feedback-form textarea:focus {
  border-color: var(--accent) !important;
  box-shadow: 0 0 0 3px var(--accent-glow) !important;
}

#inline-feedback-form .btn-primary {
  background: linear-gradient(135deg, var(--danger), #ff6b6b);
}
```

---

### Task 7: 数据库迁移 — 执行 DDL

- [ ] **Step 1: 启动应用并确认 location 列已添加**

Run: `python run.py`
查看启动日志中 `_ensure_columns` 是否成功添加 `location` 列。

- [ ] **Step 2: 验证 API 可用**

通过 `curl` 或浏览器测试 `POST /api/feedback` 和 `GET /api/feedback` 返回新字段。

---

### Task 8: 端到端验证

- [ ] **Step 1: 验证用户纠错提交流程**
  1. 搜索 → 出现结果卡片
  2. 点击"纠错"按钮
  3. 确认预览面板打开，下方出现纠错表单
  4. 填写位置描述，提交
  5. 确认 toast 提示"感谢您的反馈"

- [ ] **Step 2: 验证管理员处理流程**
  1. 登录管理员后台 → 反馈管理
  2. 看到新提交的反馈
  3. 点击进入详情
  4. 确认左侧 PDF 预览加载，右侧显示反馈信息
  5. 修改条文内容 → 点击"修改并完成"
  6. 确认状态变更
