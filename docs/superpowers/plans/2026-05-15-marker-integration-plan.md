# Marker PDF-to-Markdown Integration Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the PaddlePaddle OCR pipeline with `marker-pdf` for full-document PDF-to-Markdown conversion, improving speed and recognition quality.

**Architecture:** Marker runs as an in-process GPU-accelerated converter (not subprocess IPC). `marker_service.py` wraps the library with singleton model loading. `process_document()` calls Marker once per PDF, saves its output and embedded images, and writes `content_md` to the DB. The `figures` table and figure-cropping logic are removed.

**Tech Stack:** marker-pdf[full] (Surya OCR + layout + Texify) on PyTorch/CUDA; RTX 2060 6GB

---

### File Structure

| File | Action | Responsibility |
|------|--------|----------------|
| `app/services/marker_service.py` | **Create** | Lazy-load Marker `PdfConverter` singleton; `convert_pdf(fpath) → (md, images_dict)` |
| `app/services/paddle_worker.py` | **Delete** | Entire file — 498 lines of Paddle subprocess code |
| `app/services/ocr_service.py` | **Simplify** | Keep only `pdf_to_images()` and `detect_pdf_type()`. Delete all Paddle process mgmt, figure helpers, layout helpers, entity page number detection, interference removal. |
| `app/routers/documents.py` | **Modify** | `process_document()` calls Marker instead of Paddle. Add `GET /{doc_id}/marker-image/{name}`. Remove figure-crop logic. |
| `app/config.py` | **Modify** | Remove `PADDLE_GPU_MEMORY_FRACTION` |
| `run.py` | **Modify** | Remove Paddle env vars |
| `requirements.txt` | **Modify** | `-paddlepaddle-gpu, -paddleocr, +marker-pdf[full]` |
| `tests/conftest.py` | **Modify** | Mock `marker_service.convert_pdf` instead of `ocr_service._call_paddle` |
| `tests/test_integration.py` | **Modify** | Tests that reference Paddle mocks → reference Marker mocks |

### Data Flow

```
process_document(doc_id, file_path):
  1. Clean up previous clause/figure/vector data
  2. Render PDF pages → JPEG for frontend preview (same as before)
  3. Call marker_service.convert_pdf(file_path) → (content_md, images_dict)
  4. Save images_dict → data/page_images/{doc_id}/marker_images/{name}
  5. Write content_md + page_map to documents table
  6. Set status = done
```

---

### Task 1: Install marker-pdf and verify basic conversion

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: Update requirements.txt**

Replace the PaddlePaddle lines with marker-pdf:

```
# ── OCR pipeline (Marker: Surya OCR + layout + Texify) ──
marker-pdf[full]
PyMuPDF>=1.24.0
```

- [ ] **Step 2: Install and verify**

```bash
cd /d/QReference\ to\ Standards
pip install -r requirements.txt
```

Then run a quick smoke test in Python to confirm the import and basic conversion work:

```python
from marker.converters.pdf import PdfConverter
from marker.models import create_model_dict
import torch
print("CUDA:", torch.cuda.is_available())
print("VRAM:", torch.cuda.get_device_properties(0).total_memory / 1e9, "GB")
```

Expected: `CUDA: True`, VRAM ~6GB.

- [ ] **Step 3: Quick end-to-end test on a real PDF**

```python
from marker.converters.pdf import PdfConverter
from marker.models import create_model_dict

converter = PdfConverter(artifact_dict=create_model_dict())
result = converter("data/uploads/some_test_doc.pdf")
print(type(result.markdown), len(result.markdown))
print(list(result.images.keys())[:5] if result.images else "no images")
```

Expected: markdown string with content, images dict populated for PDFs with embedded images.

---

### Task 2: Create marker_service.py

**Files:**
- Create: `app/services/marker_service.py`

This module lazily loads Marker's `PdfConverter` once and exposes a `convert_pdf()` function.

- [ ] **Step 1: Write marker_service.py**

```python
"""Marker PDF-to-Markdown conversion service.

Wraps marker-pdf (Surya OCR + layout + Texify) with singleton model loading.
Converts a full PDF in one call — no subprocess, no page-by-page IPC.
"""
import logging
from typing import Tuple, Dict

from PIL import Image

logger = logging.getLogger(__name__)

_converter = None


def _get_converter():
    global _converter
    if _converter is None:
        logger.info("Loading Marker PdfConverter (first call — may take a while)...")
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        _converter = PdfConverter(
            artifact_dict=create_model_dict(),
        )
        logger.info("Marker PdfConverter loaded.")
    return _converter


def convert_pdf(pdf_path: str) -> Tuple[str, Dict[str, Image.Image]]:
    """Convert a full PDF to Markdown.

    Returns:
        (markdown_text, images_dict)
        images_dict maps names like ``image_0.png`` to PIL Image objects.
        The markdown references them as ``![caption](image:image_0.png)``.
    """
    converter = _get_converter()
    result = converter(pdf_path)

    md = result.markdown
    images = result.images or {}
    logger.info("Marker conversion done: %d chars, %d images", len(md), len(images))
    return md, images
```

- [ ] **Step 2: Verify the module imports cleanly**

```bash
python -c "from app.services.marker_service import convert_pdf; print('OK')"
```

Expected: `OK` (no import errors, though Marker models won't load without a real PDF call).

---

### Task 3: Modify process_document() to use Marker

**Files:**
- Modify: `app/routers/documents.py` (lines 55-203)

- [ ] **Step 1: Rewrite process_document()**

Replace the body of `process_document()` at line 55. Keep the signature and the cleanup preamble (lines 56-80). Replace everything from line 82 (the import of ocr_service functions) through line 203 (end of function).

The new version:
1. Renders PDF pages to JPEG for frontend preview (fitz, as before)
2. Calls `marker_service.convert_pdf(file_path)`
3. Saves Marker's embedded images
4. Writes `content_md` and `page_map` to DB

```python
def process_document(doc_id: int, file_path: str):
    """Phase 1: PDF → Marker conversion → Markdown → save content_md.
    Clause structuring (Phase 2) happens when admin triggers POST /{doc_id}/structure."""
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

    # Render PDF pages to JPEG for frontend preview
    import fitz
    pdf_doc = fitz.open(file_path)
    total_pages = len(pdf_doc)

    page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
    page_img_dir.mkdir(parents=True, exist_ok=True)

    for page_idx in range(total_pages):
        page = pdf_doc[page_idx]
        pix = page.get_pixmap(dpi=200)
        from PIL import Image as PILImage
        img = PILImage.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img.save(str(page_img_dir / f"{page_idx + 1}.jpg"), "JPEG", quality=85)
    pdf_doc.close()

    logger.info("文档 %d: %d 页 — 页面预览图已渲染", doc_id, total_pages)
    _set_status(doc_id, "processing", pages_total=total_pages)

    # Run Marker conversion (full PDF → Markdown + embedded images)
    from app.services.marker_service import convert_pdf
    content_md, images = convert_pdf(file_path)

    # Save Marker-extracted images
    if images:
        marker_img_dir = page_img_dir / "marker_images"
        marker_img_dir.mkdir(parents=True, exist_ok=True)
        for name, img in images.items():
            img.save(str(marker_img_dir / name), "JPEG", quality=85)
        logger.info("文档 %d: 保存 %d 张 Marker 提取图片", doc_id, len(images))

    # Build page_map (1-based index — entity page numbers no longer captured)
    page_map = {str(i): i for i in range(1, total_pages + 1)}

    # Save to DB
    conn = get_connection()
    try:
        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'pending', "
                 "page_count = :count, page_map = :page_map WHERE id = :id"),
            {"md": content_md, "count": total_pages,
             "page_map": json.dumps(page_map), "id": doc_id}
        )
        conn.commit()
        logger.info("文档 %d: 保存 %d 字 Markdown, md_status=pending",
                     doc_id, len(content_md))
    finally:
        conn.close()

    _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)
```

- [ ] **Step 2: Verify process_document() still references imported modules correctly**

Check that the `from PIL import Image as PILImage` import inside the function body is correct, and that the `import fitz` at the top of the function body works (it was imported at module level before — now it's local).

---

### Task 4: Add marker-image serving endpoint

**Files:**
- Modify: `app/routers/documents.py`

- [ ] **Step 1: Add GET /{doc_id}/marker-image/{name} endpoint**

Add this after the existing `get_page_image` endpoint (after line 454):

```python
@router.get("/{doc_id}/marker-image/{name}")
def get_marker_image(doc_id: int, name: str, user: dict = Depends(optional_user)):
    """Serve an image extracted by Marker from the PDF."""
    img_path = PAGE_IMAGES_DIR / str(doc_id) / "marker_images" / name
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Marker image not found")
    data = img_path.read_bytes()
    return Response(content=data, media_type="image/jpeg")
```

---

### Task 5: Clean up config.py and run.py

**Files:**
- Modify: `app/config.py`
- Modify: `run.py`

- [ ] **Step 1: Remove Paddle config from config.py**

Delete line 73-74:

```python
# ── PaddlePaddle GPU config ──
PADDLE_GPU_MEMORY_FRACTION = float(os.getenv("PADDLE_GPU_MEMORY_FRACTION", "0.5"))
```

Also remove the oneDNN env var at lines 8-9 (the `DNNL_DEFAULT_DLL` and `FLAGS_use_mkldnn` settings are Paddle-specific):

```python
# PaddlePaddle oneDNN compatibility — set before any paddle/paddleocr import
os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")
```

- [ ] **Step 2: Remove Paddle env vars from run.py**

Delete lines 17-19 (oneDNN) and lines 35-36 (PADDLE_GPU_MEMORY_FRACTION):

```python
# ── PaddlePaddle oneDNN 兼容性开关（PP-OCRv4 / PP-StructureV3 需要）──
os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")
```

and:

```python
# ── PaddlePaddle GPU 显存比例（0~1，剩余留给 PP-Structure 布局分析）──
os.environ.setdefault("PADDLE_GPU_MEMORY_FRACTION", "0.5")
```

---

### Task 6: Simplify ocr_service.py

**Files:**
- Modify: `app/services/ocr_service.py`

- [ ] **Step 1: Delete Paddle/IPC code, figure helpers, layout helpers**

Delete everything except:
- `detect_pdf_type()` (lines 26-53)
- `pdf_to_images()` (lines 103-114)
- The import block and module-level constants

Specifically remove:
- `_paddle_process` global and all Paddle subprocess management (`start_paddle_worker`, `stop_paddle_worker`, `_call_paddle`, `_restart_paddle_worker`, `_get_paddle_worker_path`, `_get_python_executable`)
- Interference removal (`_is_interference`, `_remove_interference`, `_HEADER_FOOTER_RATIO`, `_PAGE_NUMBER_RE`, `_STANDARD_HEADER_RE`, `_PAGE_HEADER_FOOTER_RE`)
- `_extract_text_blocks`
- `process_pdf_page()`
- `_detect_entity_page_number()`
- `_clean_page_markdown()`, `_PAGE_NUMBER_MD_RE`, `_STANDARD_HEADER_MD_RE`, `_PAGE_HEADER_FOOTER_MD_RE`
- Figure helpers: `_TYPE_MAP`, `crop_figure()`, `extract_caption()`, `_normalize_bbox()`
- Legacy: `analyze_layout()`, `get_layout_engine()`
- Unused imports: `Dict`, `Optional`, `Tuple`, `subprocess`, `sys`, `Path`

The cleaned file should look like:

```python
"""OCR 服务 — 保留 PDF 页面预处理功能。

Marker 接管了 OCR 管线后，本模块只负责 PDF 类型检测和页面渲染。
"""
import logging
import os
import re
from typing import List

from PIL import Image

logger = logging.getLogger(__name__)


def detect_pdf_type(pdf_path: str) -> str:
    import fitz
    doc = fitz.open(pdf_path)
    text_pages = 0
    image_pages = 0
    total = len(doc)
    for page in doc:
        text = page.get_text().strip()
        images = page.get_images()
        if len(text) > 100:
            text_pages += 1
        elif images:
            image_pages += 1
    doc.close()
    if text_pages == total:
        return "text"
    elif image_pages == total or (image_pages > 0 and text_pages == 0):
        return "scanned"
    else:
        return "mixed"


def pdf_to_images(pdf_path: str, dpi: int = 200) -> List[Image.Image]:
    import fitz
    doc = fitz.open(pdf_path)
    images = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            images.append(img)
        return images
    finally:
        doc.close()
```

---

### Task 7: Update test mocks

**Files:**
- Modify: `tests/conftest.py`
- Modify: `tests/test_integration.py`

- [ ] **Step 1: Update conftest.py**

Replace paddle mocks with marker mock in the `client` fixture (lines 82-83):

Old:
```python
with patch.object(ocr_service, "start_paddle_worker") as mock_start:
    with patch.object(ocr_service, "_call_paddle") as mock_call:
        mock_call.return_value = {
            "page_number": 1,
            "text_blocks": [],
            "layout_regions": [],
            "error": None,
        }
```

New:
```python
with patch("app.services.marker_service.convert_pdf") as mock_marker:
    mock_marker.return_value = ("", {})
```

Also remove `sys.modules["paddleocr"] = MagicMock()` (line 20) and the related import.

Remove `from app.services import ocr_service, vector_service` since `ocr_service` is no longer needed in the mock setup.

Remove the entire `with patch.object(ocr_service, "start_paddle_worker")` / `patch.object(ocr_service, "_call_paddle")` block — replaced with the single `marker_service.convert_pdf` patch above.

- [ ] **Step 2: Update test_integration.py**

In the `TestPipeline` class, update the mock setup to use Marker instead of Paddle:

**`test_phase1_upload_and_markdown`** (line 728-751):
Old:
```python
from app.services import ocr_service
ocr_service._call_paddle.return_value = self.MOCK_OCR_RESULT
```

New:
```python
import json
from app.services import marker_service
marker_service.convert_pdf.return_value = (
    self.MOCK_MARKDOWN,  # full markdown string
    {},  # no images
)
```

Add a `MOCK_MARKDOWN` class constant to `TestPipeline`:
```python
MOCK_MARKDOWN = """<!-- page=1 -->

# 4.2 高程精度

平面控制测量应包括下列内容：

| 等级 | 精度要求 |
|------|----------|
| 一等 | ±0.5mm   |
| 二等 | ±1.0mm   |

$$ S = \\sqrt{x^2 + y^2} $$

4.2.3 高程控制网应按下列要求布设：
1）一等水准测量；
2）二等水准测量。"""
```

Apply the same change to all tests in `TestPipeline` that reference `ocr_service._call_paddle`: `test_phase2_structure_document` (line 757), `test_clause_review_and_vectorization` (line 828), `test_rag_ask_endpoint` (line 893), `test_structure_rejects_unreviewed` (line 952).

Also remove the `# ── Layout Analysis (PP-Structure) ──` section (`TestLayoutAnalysis` class, lines 567-641) since figure helpers no longer exist in `ocr_service.py`. Specifically:
- `test_analyze_layout_returns_regions`
- `test_crop_figure`
- `test_extract_caption` and variants
- `test_crop_figure_dimensions`

These tests are testing functions that no longer exist (`crop_figure`, `extract_caption`, `analyze_layout`).

- [ ] **Step 3: Run the tests**

```bash
cd /d/QReference\ to\ Standards
python -m pytest tests/test_integration.py -v --tb=short 2>&1
```

Expected: All tests pass with the new Marker mocks in place.

---

### Task 8: Clean up requirements.txt and verify final state

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: Final requirements.txt**

Ensure the file has `marker-pdf[full]` replacing `paddlepaddle-gpu` and `paddleocr`. The final OCR section:

```
# ── OCR pipeline (Marker: Surya OCR + layout + Texify) ──
marker-pdf[full]
PyMuPDF>=1.24.0
```

- [ ] **Step 2: Run full test suite**

```bash
cd /d/QReference\ to\ Standards
python -m pytest tests/ -v --tb=short 2>&1
```

Expected: All tests pass.

- [ ] **Step 3: Verify the application starts without Paddle imports**

```bash
cd /d/QReference\ to\ Standards
python -c "
import os
os.environ['SECRET_KEY'] = 'test'
from app.main import app
print('App loaded successfully — no PaddlePaddle imports')
"
```

Expected: No import errors, no reference to PaddlePaddle modules.

---

### Task 9: End-to-end testing on real document

**Files:**
- Test: `data/uploads/` (use doc 18 or another small test PDF)

- [ ] **Step 1: Run the server and upload a test document**

```bash
cd /d/QReference\ to\ Standards
python run.py 8000
```

Upload a small Chinese survey standard PDF through the admin UI at `http://localhost:8000/static/admin.html`.

- [ ] **Step 2: Verify the conversion result**

Check:
- Document status becomes "done" after processing
- `content_md` contains proper markdown (headings, paragraphs, tables in pipe syntax, formulas in $$)
- Page images are accessible at `/api/documents/{doc_id}/page/1`
- If the PDF has embedded images, they are accessible at `/api/documents/{doc_id}/marker-image/{name}`
- Markdown review tab opens and shows chapters correctly

- [ ] **Step 3: Monitor GPU memory**

During conversion, monitor GPU memory with:
```bash
nvidia-smi --query-gpu=memory.used,memory.total --format=csv -l 5
```
Peak usage should stay under 5.5 GB on the RTX 2060 6GB.
