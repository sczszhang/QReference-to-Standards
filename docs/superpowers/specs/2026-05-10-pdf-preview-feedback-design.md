# PDF Page Preview & Error Feedback System

## Overview

Two features for the Surveying Standards Knowledge Base (测绘规范知识库):

1. **PDF Page Preview** — users can view the original PDF page corresponding to a search result directly in the browser.
2. **Error Feedback System** — users can report OCR/recognition errors by annotating the PDF page image, and admins can review, correct clause content, and update the search index.

Both features work together: the PDF preview serves as the canvas for error annotation.

---

## Feature 1: PDF Page Preview

### Goal

When a user clicks a search result, show the original PDF page in a sidebar panel so they can verify the OCR text against the source.

### Page Image Generation

- During `process_document()`, after converting PDF pages to PIL images for OCR, save each page as a JPEG image.
- Resolution: 200 DPI (same as OCR).
- Storage: `data/page_images/{doc_id}/{page_number}.jpg`
- Quality: JPEG quality 85 (good balance of clarity and file size).
- Estimated size: 100–300 KB per page.
- Page count is derived from file existence; no new DB column needed.

### Backend API

```
GET /api/documents/{doc_id}/page/{page_number}
```

- Returns the JPEG image file directly (`Response` with `media_type="image/jpeg"`).
- 404 if page image doesn't exist.
- No authentication required for simplicity (the search endpoint already requires auth, so only authenticated users reach this).

### Frontend: Search Page Layout Change

**Current layout:** Results list (left) + AI summary sidebar (right).

**New layout:**
- **Default state** (no preview): Results list takes full width. AI summary is below the results.
- **Preview state** (card clicked): Left 40% = results list + AI summary. Right 60% = PDF preview panel.

**Preview panel components:**
- **Header:** Document title + code, page indicator ("第 54 页 / 共 62 页"), close button (✕).
- **Image area:** Scrollable container with the 200 DPI page image. Image is centered and can be zoomed with mouse wheel (CSS transform: scale).
- **Footer:** Previous/Next page buttons, "跳转到" page number input + button.
- Clicking a different result card switches the preview to that page.
- The preview panel collapses when clicking ✕ or clicking an unselected card again.

### CSS Changes

- `.results-layout` gets a new `grid-template-columns: 1fr` (default) / `40% 60%` (preview active).
- New `.preview-panel` component with map-inspired styling matching the existing cartographic theme.
- New `.preview-image` container with zoom behavior.
- Transition animation when panel opens/closes.

---

## Feature 2: Error Feedback System

### Data Model

New table `feedbacks`:

```sql
CREATE TABLE feedbacks (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  clause_id   INT NOT NULL,
  doc_id      INT NOT NULL,
  page_number INT,
  bbox_json   TEXT,              -- [{"x1":100,"y1":200,"x2":300,"y2":250}, ...] 标注坐标数组
  description TEXT NOT NULL,      -- 用户描述的错误内容
  correction  TEXT,              -- 用户建议的修正文本
  status      VARCHAR(20) DEFAULT 'pending',  -- pending|confirmed|completed|rejected
  user_id     INT NOT NULL,      -- 提交反馈的用户
  admin_id    INT,               -- 处理反馈的管理员
  created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
  processed_at DATETIME,
  admin_note  TEXT               -- 管理员处理备注
);
```

The `clauses` table gets a new column:
```sql
ALTER TABLE clauses ADD COLUMN is_corrected TINYINT(1) DEFAULT 0;
```

### Backend API

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/api/feedback` | User | Submit feedback |
| `GET` | `/api/feedback` | Admin | List all feedback (supports `?status=pending`) |
| `GET` | `/api/feedback/{id}` | Admin | Feedback detail |
| `PUT` | `/api/feedback/{id}` | Admin | Update status + edit clause |

**POST /api/feedback** — Request body:
```json
{
  "clause_id": 210,
  "doc_id": 1,
  "page_number": 54,
  "bboxes": [{"x1": 100, "y1": 200, "x2": 300, "y2": 250}],
  "description": "识别错误：'looo0' 应为 '1000'",
  "correction": "1:500~1:1000"
}
```

**PUT /api/feedback/{id}** — Request body (admin):
```json
{
  "status": "completed",
  "corrected_content": "4.1.3 工程测量宜使用 1:500~1:1000 比例尺的地形图...",
  "admin_note": "已确认并修正"
}
```

When `corrected_content` is provided and `status` is set to `completed`:
1. The `clauses` table row for that `clause_id` is updated with the new content.
2. `clauses.is_corrected` is set to `1`.
3. The vector embedding is regenerated for that clause and updated in `vss_clauses`.
4. `feedbacks.processed_at` and `feedbacks.admin_id` are recorded.

### Frontend: User Feedback Flow

**On search result cards:**
- Each card gets a small "纠错" button (ghost style, appears on hover).
- Alt: Long-press or right-click on the PDF preview image triggers "标注错误".

**Annotation on PDF preview:**
- When in "纠错" mode, mouse drag on the preview image creates an orange semi-transparent rectangle.
- Multiple rectangles can be drawn.
- Each rectangle is numbered sequentially.
- Rectangles can be deleted by clicking a small ✕ on each.

**Feedback form (modal):**
- Triggered after annotation or by clicking "纠错" button.
- Shows: document info, clause reference, annotated preview thumbnail.
- Fields: "错误描述" (textarea, required), "建议修正" (textarea).
- Submit button → API call → success toast.

### Frontend: Admin Feedback Management

New sidebar tab in admin panel: "反馈管理" (between 文档管理 and 人员管理).

**Feedback list view:**
- Table columns: ID, 用户, 文档, 页码, 描述摘要, 状态, 时间.
- Status badges: 待确认 (orange), 已确认 (blue), 已完成 (green), 已驳回 (gray).
- Filter by status.
- Click row to open detail.

**Feedback detail view:**
- Shows: user info, document info, original clause content.
- Shows the annotated PDF page image with bboxes overlaid.
- Shows the user's description and suggested correction.
- Admin actions:
  - "确认反馈" button → status = confirmed.
  - Edit textarea with the clause content (pre-filled with current value).
  - "修改并完成" button → saves new content, regenerates vector, status = completed.
  - "驳回" button → status = rejected, with optional note.

### Vector Re-indexing After Edit

After admin edits a clause:
1. Read the new content from the request.
2. Call `embed_texts([new_content])` to generate the new vector.
3. Call `batch_insert_vectors([clause_id], [new_vector])` — this REPLACES the existing vector (ON DUPLICATE KEY UPDATE or DELETE + INSERT).

```python
def update_clause_vector(clause_id: int, new_content: str):
    conn = get_connection()
    try:
        # Update clause content
        conn.execute(
            text("UPDATE clauses SET content = :content, is_corrected = 1 WHERE id = :id"),
            {"content": new_content, "id": clause_id}
        )
        # Re-embed and replace vector
        new_vec = embed_texts([new_content])[0]
        conn.execute(
            text("DELETE FROM vss_clauses WHERE rowid = :rowid"),
            {"rowid": clause_id}
        )
        batch_insert_vectors([clause_id], [new_vec])
        conn.commit()
    finally:
        conn.close()
```

---

## Implementation Order

| Step | Description | Files |
|------|-------------|-------|
| 1 | Add `page_image_count` column to `documents` table | database.py |
| 2 | Save page images during `process_document()` | documents.py |
| 3 | Add `GET /api/documents/{id}/page/{num}` endpoint | documents.py or new router |
| 4 | Frontend: sidebar PDF preview panel + layout changes | index.html, app.js, style.css |
| 5 | Create `feedbacks` table | database.py |
| 6 | Add `POST /api/feedback` endpoint | new file: routers/feedback.py |
| 7 | Frontend: annotation on PDF preview + feedback form | app.js, style.css |
| 8 | Add `GET/PUT /api/feedback` admin endpoints | routers/feedback.py |
| 9 | Frontend: admin feedback management tab | admin.html, app.js |
| 10 | Vector re-indexing on clause edit | services/vector_service.py |

---

## Future Considerations (Not In Scope)

- Batch re-processing of existing documents to generate page images retroactively.
- OCR quality improvement via model fine-tuning or post-processing.
- Table structure preservation in OCR pipeline.
- User notification when their feedback is resolved.
