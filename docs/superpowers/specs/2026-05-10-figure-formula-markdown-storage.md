# 规范图表与公式 Markdown 存储方案

## 背景

规范 PDF 中包含大量图表和公式，当前流程只提取纯文本，导致图表、公式、表格等信息完全丢失。搜索结果只能展示割裂的文字片段，无法看到原文中的图、表、公式。

## 目标

- 图表/公式可被搜索到（通过周围文字和图注）
- 搜索结果中能展示原图（裁剪后的图表/公式截图）
- 表格内容以 Markdown 表格保留结构

## 数据模型

### 新增 figures 表

```sql
figures (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id      INTEGER NOT NULL REFERENCES documents(id),
    page_number INTEGER NOT NULL,
    bbox_json   TEXT    NOT NULL,       -- [x1, y1, x2, y2] on the source page image
    caption     TEXT,                   -- auto-detected caption / label
    image_path  TEXT,                   -- cropped sub-image path in page_images
    figure_type VARCHAR(20) DEFAULT 'figure'  -- 'figure' | 'table' | 'equation'
)
```

注：PP-Structure 是 PaddleOCR >= 2.9 自带的布局分析引擎，通过 `from paddleocr import PPStructure` 导入，不增加新依赖。

### clauses.content 改为 Markdown

纯文本 → Markdown，内部引用协议 `figure://{figure_id}`：

```markdown
## 4.2.3 高程控制网

高程控制网应按下列要求布设：

![高程控制网布设示意图](figure://1)

具体要求见下表：

| 等级 | 允许误差 |
|------|---------|
| 二等 | ±2mm   |
```

## 图表检测

使用 PaddleOCR 自带的 PP-Structure 布局分析引擎（与现有 PaddleOCR 依赖同源）。

每页处理流程：

1. PPStructure 布局分析 → `[{type, bbox, content}]`
   - 支持类型：`text`, `title`, `figure`, `table`, `equation`
2. 分类型处理：
   - `figure` / `equation` → 裁剪图片 → 保存至 `page_images/{doc_id}/figures/{id}.jpg`
   - `table` → PPStructure 识别的表格结构 → 转为 Markdown 表格
   - `text` / `title` → OCR 文本 → 转为 Markdown 段落/标题
3. 全部元素按 bbox y 坐标排序 → 组装为完整 Markdown

图片引用自动提取区域上方/下方的"图 1""Figure 2""表 4.2""Table 1"等文本作为 caption。具体规则：在 figure/table 区域上下各 50px 范围内查找匹配 `[图表][\s\d]+` 或 `[FigureTable][\s\d]+` 模式的行文本，取最近的一个作为 caption。

## 搜索

- 现有向量搜索不变，clause.content 改为 Markdown 全文
- `![caption](figure://{id})` 中 `[]` 内的文字被正常索引
- 公式图片周边文字同理可检索

## 前端展示

- 引入 `marked.js` 浏览器端渲染 Markdown
- `figure://{id}` 在前端渲染时替换为 `<img src="/api/documents/{doc_id}/figure/{id}">`
- 新增后端接口 `GET /api/documents/{doc_id}/figure/{figure_id}` 返回图表裁剪图片

## 受影响的文件

| 文件 | 变更 |
|------|------|
| `app/database.py` | 新增 `figures` 表定义 |
| `app/services/ocr_service.py` | 新增 PP-Structure 布局分析，图表裁剪保存 |
| `app/services/text_processor.py` | 纯文本组装 → Markdown 组装（含图片引用、表格） |
| `app/routers/documents.py` | 新增 `GET /{doc_id}/figure/{figure_id}` 接口 |
| `app/static/js/app.js` | 引入 marked.js，渲染 Markdown 结果 |
| `app/static/*.html` | 搜索结果、详情页展示 Markdown 内容 |

## 不涉及

- 不新增前端框架（仅加一个 marked.js 库）
- 不改动现有向量搜索流程
- 不改动用户认证/权限模型
