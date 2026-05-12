# 图表与公式 Markdown 存储实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在规范文档处理中检测图表/公式/表格区域，以 Markdown + 图片引用的方式存储，使图表可搜索、可预览。

**Architecture:** PP-Structure（PaddleOCR 布局分析引擎）检测每页的 figure/table/equation 区域，裁剪保存为子图；文本仍用 EasyOCR 提取；text_processor.py 将两者合并为 Markdown 文本（含 `![caption](figure://{id})` 引用）；前端用 marked.js 渲染 Markdown，将 figure:// 引用展开为图片。

**Tech Stack:** PaddleOCR (PP-Structure), EasyOCR, marked.js, FastAPI, SQLite

---

### Task 1: 数据模型 — figures 表 + Figure 模型

**Files:**
- Modify: `app/database.py:62-78` — 新增 figures 表定义
- Modify: `app/models.py` — 新增 Figure 数据类
- Modify: `app/schemas/schemas.py` — 新增 FigureResponse schema

- [ ] **Step 1: 在 database.py 新增 figures 表**

在 `database.py` 中 `clauses` 表定义之后添加：

```python
figures = Table(
    "figures", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("page_number", Integer, nullable=False),
    Column("bbox_json", Text, nullable=False),
    Column("caption", Text),
    Column("image_path", Text),
    Column("figure_type", String(20), server_default=sa_text("'figure'")),
    Column("created_at", DateTime, server_default=func.now()),
)
```

- [ ] **Step 2: 在 models.py 新增 Figure 数据类**

```python
@dataclass
class Figure:
    id: int
    doc_id: int
    page_number: int
    bbox_json: str
    caption: Optional[str]
    image_path: Optional[str]
    figure_type: str
    created_at: datetime
```

- [ ] **Step 3: 在 schemas.py 新增 FigureResponse**

```python
class FigureResponse(BaseModel):
    id: int
    doc_id: int
    page_number: int
    caption: Optional[str] = None
    figure_type: str
```

- [ ] **Step 4: 运行验证**

Run: `pytest tests/ -x -q`

期待所有现有测试通过。

- [ ] **Step 5: 提交**

```bash
git add app/database.py app/models.py app/schemas/schemas.py
git commit -m "feat: add figures table and model"
```

---

### Task 2: OCR 服务 — 布局分析与图表检测

**Files:**
- Modify: `app/services/ocr_service.py` — 新增 `analyze_layout()` 和 `crop_figure()` 函数
- Test: `tests/test_integration.py` — 新增布局分析测试

- [ ] **Step 1: 在 ocr_service.py 新增 PP-Structure 布局分析**

在文件末尾添加：

```python
# PP-Structure for layout analysis (figure/table/equation detection)
_layout_engine = None


def get_layout_engine():
    global _layout_engine
    try:
        from paddleocr import PPStructure
    except ImportError:
        raise RuntimeError("paddleocr 未安装，布局分析功能不可用")
    if _layout_engine is None:
        _layout_engine = PPStructure(show_log=False, lang="ch")
    return _layout_engine


def analyze_layout(image) -> List[Dict[str, Any]]:
    """Analyze a page image, return layout regions: {type, bbox, content, img}.
    
    Returns list of dicts, each with:
      - type: 'text' | 'title' | 'figure' | 'table' | 'equation'
      - bbox: [x1, y1, x2, y2]  (list of 4 ints)
      - content: text or table HTML (for text/title/table)
      - img: PIL Image (for figure/equation, the cropped sub-image)
    """
    engine = get_layout_engine()
    import numpy as np
    result = engine(np.array(image))
    regions = []
    for item in result:
        regions.append({
            "type": item.get("type", "text"),
            "bbox": item.get("bbox", [0, 0, 0, 0]),
            "content": item.get("res", {}).get("text", "") or "",
            "img": item.get("img"),  # np array for figure/table
        })
    return regions


def crop_figure(image, bbox) -> Image.Image:
    """Crop a region from the page image using [x1, y1, x2, y2] bbox."""
    x1, y1, x2, y2 = [int(v) for v in bbox]
    return image.crop((x1, y1, x2, y2))


def extract_caption(figure_type: str, page_regions: List[Dict], bbox: List[float]) -> str:
    """Extract caption text near a figure/table region.
    
    Looks within 50px above/below the bbox for patterns like
    '图 1', 'Figure 2', '表 4.2', 'Table 1' etc.
    """
    _, y1, _, y2 = bbox
    caption = ""
    for region in page_regions:
        if region["type"] not in ("text", "title"):
            continue
        ry1, ry2 = region["bbox"][1], region["bbox"][3]
        # Check if region is within 50px of figure bbox
        if abs(ry2 - y1) < 50 or abs(ry2 - y2) < 50 or abs(ry1 - y2) < 50:
            text = region.get("content", "").strip()
            if re.search(r'^[图表TableFigure][\s\d\.]+', text, re.IGNORECASE):
                caption = text
    # Also look for content in the image region itself
    import re
    return caption
```

在文件顶部添加 `import re`。

- [ ] **Step 2: 编写测试（mock PP-Structure）**

在 `test_integration.py` 的 `TestDocuments` class 之后添加：

```python
class TestLayoutAnalysis:
    """Test PP-Structure layout analysis and figure detection."""

    def test_analyze_layout_returns_regions(self, mocker):
        """Mock PP-Structure to return figure/text regions."""
        from app.services.ocr_service import analyze_layout
        mock_engine = mocker.patch("app.services.ocr_service.get_layout_engine")
        mock_engine.return_value.return_value = [
            {"type": "text", "bbox": [0, 0, 100, 30], "res": {"text": "测试段落"}, "img": None},
            {"type": "figure", "bbox": [0, 50, 200, 200], "res": {"text": ""}, "img": np.zeros((150, 200, 3), dtype=np.uint8)},
        ]
        from PIL import Image
        img = Image.new("RGB", (400, 300))
        regions = analyze_layout(img)
        assert len(regions) == 2
        assert regions[0]["type"] == "text"
        assert regions[1]["type"] == "figure"

    def test_crop_figure(self):
        """Cropping a region from an image works."""
        from app.services.ocr_service import crop_figure
        from PIL import Image
        img = Image.new("RGB", (400, 300), color="red")
        cropped = crop_figure(img, [50, 50, 150, 150])
        assert cropped.size == (100, 100)
```

注意：上述测试需要 `import numpy as np` 和 `pytest` 的 `mocker` fixture。更新 `conftest.py` 如果有需要。

- [ ] **Step 3: 运行测试**

Run: `pytest tests/ -x -q -k "LayoutAnalysis"`

期待：PASS

- [ ] **Step 4: 提交**

```bash
git add app/services/ocr_service.py tests/test_integration.py
git commit -m "feat: add PP-Structure layout analysis and figure cropping"
```

---

### Task 3: 文本处理器 — Markdown 组装

**Files:**
- Modify: `app/services/text_processor.py` — 新增 Markdown 组装逻辑
- Test: `tests/test_integration.py` — 新增 Markdown 组装测试

- [ ] **Step 1: 在 text_processor.py 新增 Markdown 组装函数**

新增函数（放在 `process_page_blocks` 之前或之后）：

```python
def interleave_figures(paragraphs: List[str], figure_regions: List[Dict], page_figure_ids: Dict[int, int]) -> List[str]:
    """Insert figure/table/equation references into paragraph list at correct y-position.
    
    Args:
        paragraphs: merged text paragraphs from merge_paragraphs()
        figure_regions: list of figure dicts from analyze_layout(), each has {bbox, type, caption}
        page_figure_ids: mapping from figure index (in figure_regions) to DB figure.id
        
    Returns:
        list of paragraphs with ![]() references inserted
    """
    if not figure_regions:
        return paragraphs

    # Compute y-center for each paragraph (from original blocks is lost, 
    # so we estimate based on even distribution)
    result = list(paragraphs)
    
    # Sort figures by y-coordinate
    sorted_figures = sorted(
        enumerate(figure_regions),
        key=lambda x: (x[1]["bbox"][1] + x[1]["bbox"][3]) / 2
    )

    insertions = []
    for fig_idx, fig in sorted_figures:
        db_id = page_figure_ids.get(fig_idx)
        if db_id is None:
            continue
        fig_y = (fig["bbox"][1] + fig["bbox"][3]) / 2
        caption = fig.get("caption", "")
        fig_type = fig.get("type", "figure")
        md_ref = f"\n![{caption}](figure://{db_id})\n"
        insertions.append((fig_y, md_ref))

    if not insertions:
        return result

    # Sort insertions by y
    insertions.sort(key=lambda x: x[0])

    # Simple strategy: insert figure references before the paragraph
    # that starts after the figure's y position
    total_height = 1000  # rough estimate
    para_y_step = total_height / (len(result) + 1) if result else total_height

    for fig_y, md_ref in insertions:
        insert_pos = int(fig_y / para_y_step) if para_y_step > 0 else 0
        insert_pos = max(0, min(insert_pos, len(result)))
        result.insert(insert_pos, md_ref)

    return result


def assemble_markdown(paragraphs: List[str]) -> str:
    """Join paragraphs into a single Markdown document string."""
    return "\n\n".join(p for p in paragraphs if p.strip())


def process_page_blocks_markdown(
    blocks: List[Dict[str, Any]], 
    figure_regions: List[Dict],
    page_figure_ids: Dict[int, int],
    page_number: int
) -> List[Dict[str, Any]]:
    """Process one page: merge text, interleave figures, split clauses, return Markdown clauses.
    
    Each clause's 'content' field contains Markdown-formatted text
    with figure:// references.
    """
    paragraphs = merge_paragraphs(blocks)
    paragraphs_with_figures = interleave_figures(paragraphs, figure_regions, page_figure_ids)
    clauses = split_clauses(paragraphs_with_figures)
    for c in clauses:
        c["page_number"] = page_number
        c["content"] = assemble_markdown([c["content"]]) if isinstance(c["content"], str) else assemble_markdown(c.get("paragraphs", [c["content"]]))
    return clauses
```

注意：`process_page_blocks` 保留不动（向后兼容）。新增的 `process_page_blocks_markdown` 是新的入口。

- [ ] **Step 2: 编写测试**

```python
class TestMarkdownAssembly:
    def test_interleave_figures_empty(self):
        from app.services.text_processor import interleave_figures
        result = interleave_figures(["段落1", "段落2"], [], {})
        assert result == ["段落1", "段落2"]

    def test_interleave_figures_inserts_reference(self):
        from app.services.text_processor import interleave_figures
        paragraphs = ["第一条 总则", "本规范适用于测绘"]
        figs = [
            {"bbox": [0, 50, 100, 150], "type": "figure", "caption": "示意图"},
        ]
        ids = {0: 1}
        result = interleave_figures(paragraphs, figs, ids)
        assert any("figure://1" in p for p in result)
        assert any("示意图" in p for p in result)

    def test_assemble_markdown(self):
        from app.services.text_processor import assemble_markdown
        result = assemble_markdown(["第一段", "第二段"])
        assert "第一段\n\n第二段" == result
```

- [ ] **Step 3: 运行测试**

Run: `pytest tests/ -x -q -k "MarkdownAssembly"`

期待：PASS

- [ ] **Step 4: 提交**

```bash
git add app/services/text_processor.py tests/test_integration.py
git commit -m "feat: add Markdown assembly with figure references"
```

---

### Task 4: 文档处理流程整合 — process_document 调用 PP-Structure

**Files:**
- Modify: `app/routers/documents.py:53-145` — 修改 `process_document()` 加入布局分析
- New: `app/services/figure_service.py` — 图表管理服务（可选，简化 routers）

- [ ] **Step 1: 修改 process_document 中的 OCR 循环**

现有 `process_document` 的 OCR 循环部分（第 92-127 行）改为：

```python
# 引入布局分析
from app.services.ocr_service import analyze_layout, crop_figure, extract_caption
from app.services.text_processor import process_page_blocks_markdown

# 创建 figure 图片目录
fig_img_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
fig_img_dir.mkdir(parents=True, exist_ok=True)

for page_idx, img in enumerate(images):
    page_num = page_idx + 1

    # 保存页图（已有）
    img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

    # 布局分析
    page_regions = []
    figure_regions = []
    try:
        page_regions = analyze_layout(img)
        figure_regions = [
            r for r in page_regions 
            if r["type"] in ("figure", "table", "equation")
        ]
    except Exception as e:
        logger.error("Layout analysis failed on page %d of doc %d: %s", page_num, doc_id, e)

    # OCR（已有）
    try:
        blocks = ocr_page(img)
    except Exception as e:
        logger.error("OCR failed on page %d of doc %d: %s", page_num, doc_id, e)
        continue

    if not blocks and not figure_regions:
        conn.execute(
            text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
            {"processed": page_num, "id": doc_id}
        )
        conn.commit()
        continue

    # 存入 figures 表并获取 ID 映射
    page_figure_ids = {}
    for fig_idx, fig in enumerate(figure_regions):
        # 裁减子图
        try:
            fig["caption"] = extract_caption(fig["type"], page_regions, fig["bbox"])
            cropped = crop_figure(img, fig["bbox"])
            # 先插入 DB 获取 id
            fig_result = conn.execute(
                text("INSERT INTO figures (doc_id, page_number, bbox_json, caption, figure_type) VALUES (:doc_id, :page, :bbox, :caption, :type)"),
                {"doc_id": doc_id, "page": page_num, "bbox": json.dumps(fig["bbox"]), "caption": fig.get("caption", ""), "type": fig["type"]}
            )
            fig_db_id = fig_result.lastrowid
            # 保存子图（用 DB id 命名）
            img_path = fig_img_dir / f"{fig_db_id}.jpg"
            cropped.save(str(img_path), "JPEG", quality=90)
            # 更新 image_path
            conn.execute(
                text("UPDATE figures SET image_path = :path WHERE id = :id"),
                {"path": str(img_path), "id": fig_db_id}
            )
            page_figure_ids[fig_idx] = fig_db_id
        except Exception as e:
            logger.error("Failed to process figure on page %d of doc %d: %s", page_num, doc_id, e)

    # Markdown 组装
    try:
        clauses = process_page_blocks_markdown(blocks, figure_regions, page_figure_ids, page_num)
    except Exception as e:
        logger.error("Markdown assembly failed on page %d of doc %d: %s", page_num, doc_id, e)
        # fallback: use plain text
        clauses = process_page_blocks(blocks, page_num)

    for clause in clauses:
        result = conn.execute(
            text("INSERT INTO clauses (doc_id, clause_number, content, page_number) VALUES (:doc_id, :number, :content, :page)"),
            {"doc_id": doc_id, "number": clause.get("number", ""), "content": clause["content"], "page": clause.get("page_number")}
        )
        all_clause_ids.append(result.lastrowid)
        all_contents.append(clause["content"])

    # Update progress after each page（已有）
    conn.execute(
        text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
        {"processed": page_num, "id": doc_id}
    )
    conn.commit()
```

在 `process_document` 顶部添加 `import json`。

- [ ] **Step 2: 运行集成测试**

Run: `pytest tests/ -x -q`

期待：现有测试通过（布局分析被 mock，不依赖实际 PP-Structure）。

- [ ] **Step 3: 提交**

```bash
git add app/routers/documents.py
git commit -m "feat: integrate layout analysis into document processing pipeline"
```

---

### Task 5: API — 图表图片接口 + 搜索响应扩展

**Files:**
- Modify: `app/routers/documents.py` — 新增 `GET /{doc_id}/figure/{figure_id}` 接口
- Modify: `app/schemas/schemas.py` — 扩展 SearchResultItem 支持 figure 列表

- [ ] **Step 1: 新增 figure 图片接口**

在 documents.py 末尾，`delete_document` 之前或之后添加：

```python
@router.get("/{doc_id}/figure/{figure_id}")
def get_figure_image(doc_id: int, figure_id: int, user: dict = Depends(get_current_user)):
    """Return a cropped figure image by figure ID."""
    conn = get_connection()
    row = conn.execute(
        text("SELECT image_path FROM figures WHERE id = :id AND doc_id = :doc_id"),
        {"id": figure_id, "doc_id": doc_id}
    ).fetchone()
    conn.close()
    if not row or not row.image_path:
        raise HTTPException(status_code=404, detail="Figure not found")
    img_path = Path(row.image_path)
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Figure image file not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")
```

在文件顶部添加 `from pathlib import Path`。

- [ ] **Step 2: 扩展 SearchResultItem 携带 figures**

在 `schemas.py` 的 `SearchResultItem` 中增加：

```python
class SearchResultItem(BaseModel):
    clause_id: int
    doc_id: Optional[int] = None
    clause_number: Optional[str] = None
    content: str  # Markdown formatted
    page_number: Optional[int] = None
    document: DocumentInfo
    score: float
    figures: List[FigureResponse] = []  # NEW: figures on this page
```

在 `search.py` 的 search 函数中，在构建 SearchResultItem 时查询该页的 figures：

```python
# 在每个 result 后查询 page 的 figures
conn = get_connection()
page_figures_rows = conn.execute(
    text("SELECT id, doc_id, page_number, caption, figure_type FROM figures WHERE doc_id = :doc_id AND page_number = :page"),
    {"doc_id": r.doc_id, "page": r.page_number}
).fetchall()
page_figures = [
    FigureResponse(id=f.id, doc_id=f.doc_id, page_number=f.page_number, caption=f.caption, figure_type=f.figure_type)
    for f in page_figures_rows
]
conn.close()

items = [
    SearchResultItem(
        clause_id=r.clause_id,
        doc_id=r.doc_id,
        clause_number=r.clause_number,
        content=r.content,
        page_number=r.page_number,
        document=DocumentInfo(title=r.document_title, code=r.document_code),
        score=r.score,
        figures=page_figures  # 每页的 figures
    )
    for r in results
]
```

注意：如果同一页有多个 clause，所有 clause 共享该页的 figure 列表。这个查询也可以在外部一次完成以减少 N+1。

- [ ] **Step 3: 运行测试**

Run: `pytest tests/ -x -q`

期待：PASS

- [ ] **Step 4: 提交**

```bash
git add app/routers/documents.py app/schemas/schemas.py app/routers/search.py
git commit -m "feat: add figure image endpoint and extend search response"
```

---

### Task 6: 前端 — Markdown 渲染 + 图表展示

**Files:**
- Modify: `app/static/index.html` — 引入 marked.js
- Modify: `app/static/js/app.js` — 渲染 Markdown 格式的搜索结果，展开 figure:// 引用

- [ ] **Step 1: 在 index.html 引入 marked.js**

在 `index.html` 的 `<head>` 或 body 结束前添加：

```html
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
```

- [ ] **Step 2: 修改 renderResults 函数渲染 Markdown**

在 `app.js` 中修改 `renderResults` 函数的渲染部分（第 172 行附近）：

```javascript
// 修改 renderResults 函数渲染 Markdown

在 `app.js` 中修改 `renderResults` 函数，在函数顶部加入 `renderMarkdown` 辅助函数：

```javascript
function renderMarkdown(text, docId) {
  if (typeof marked !== 'undefined') {
    // 先转换 figure:// 引用为实际图片 URL
    const withImages = text.replace(/!\[([^\]]*)\]\(figure:\/\/(\d+)\)/g, 
      (match, alt, figId) => {
        return `<img src="/api/documents/${docId}/figure/${figId}" alt="${escapeHtml(alt || '')}" class="result-figure" loading="lazy">`;
      }
    );
    // 渲染剩余的 Markdown（只渲染行内格式，不包裹 <p> 避免嵌套）
    return marked.parse(withImages, { breaks: true });
  }
  return escapeHtml(text);
}
```

修改搜索结果模板中的 content 行（原第 172 行）：

```javascript
// 原: const highlighted = highlightText(item.content, query);
// 改为:
const highlighted = renderMarkdown(item.content, item.doc_id);
```

注意：`highlightText` 高亮功能在 Markdown 代码中暂不实现（Markdown 结构文本中的关键词高亮较复杂，后续可改进）。

- [ ] **Step 3: 添加 figure 样式**

在 `style.css` 中新增：

```css
.result-figure {
  max-width: 100%;
  border: 1px solid var(--border-color, #e0e0e0);
  border-radius: 4px;
  margin: 8px 0;
}
```

- [ ] **Step 4: 手动验证**

Run: `pytest tests/ -x -q`

期待：后端测试通过。

启动服务测试前端：在浏览器中打开 http://localhost:8000，搜索已有 GB 55018-2021 文档，确认搜索结果能渲染 Markdown。

- [ ] **Step 5: 提交**

```bash
git add app/static/index.html app/static/js/app.js app/static/css/style.css
git commit -m "feat: Markdown rendering and figure display in search results"
```

---

### Task 7: 集成测试

**Files:**
- Modify: `tests/test_integration.py` — 新增 Markdown 处理和 figure API 测试
- Modify: `tests/conftest.py` — mock PP-Structure

- [ ] **Step 1: 在 conftest.py 中 mock PP-Structure**

在 conftest.py 现有 mock 中添加：

```python
# Mock PP-Structure for layout analysis
sys.modules["paddleocr"] = MagicMock()
```

或者更精确地在 fixture 中控制。

- [ ] **Step 2: 新增 figure API 测试**

在 `test_integration.py` 的 `TestDocuments` 类末尾添加：

```python
def test_get_figure_not_found(self, client, auth_header):
    """GET non-existent figure → 404."""
    resp = client.get("/api/documents/1/figure/9999", headers=auth_header)
    assert resp.status_code == 404
```

- [ ] **Step 3: 搜索返回 Markdown 格式内容测试**

```python
def test_search_returns_markdown_content(self, client, user_token):
    """Search results should contain Markdown-formatted content."""
    from app.models import SearchResult
    mock_results = [
        SearchResult(
            clause_id=1, clause_number="4.2.3",
            content="![示意图](figure://1)\n\n4.2.3 高程精度要求",
            page_number=12, document_title="地形图图式",
            document_code="GB/T 7929-2017", score=0.89
        ),
    ]
    with patch("app.routers.search.search_similar", return_value=mock_results):
        resp = client.post(
            "/api/search",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"query": "高程", "top_k": 5}
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    content = data["results"][0]["content"]
    assert "figure://1" in content
    assert "![示意图]" in content
```

- [ ] **Step 4: 运行完整测试套件**

Run: `pytest tests/ -x -v`

期待：全部 PASS

- [ ] **Step 5: 提交**

```bash
git add tests/
git commit -m "test: add tests for Markdown content and figure API"
```

---

### Task 8: 数据库迁移 — 向已有数据库添加 figures 表

**Files:**
- Modify: `app/database.py` — `_ensure_columns()` 中添加 figures 表的自动创建

- [ ] **Step 1: 更新 _ensure_columns 确保 figures 表存在**

在 `_ensure_columns()` 末尾添加：

```python
# Ensure figures table exists (for databases created before this schema)
if not inspector.has_table("figures"):
    metadata.tables["figures"].create(engine)
```

- [ ] **Step 2: 运行验证**

Run: `pytest tests/ -x -q`

- [ ] **Step 3: 提交**

```bash
git add app/database.py
git commit -m "fix: ensure figures table is created for existing databases"
```
