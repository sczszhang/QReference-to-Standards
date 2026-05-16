# GLM-OCR Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Gemini API + PaddleOCR with locally-deployed GLM-OCR as the default PDF-to-Markdown engine.

**Architecture:** GLM-OCR (0.9B, INT4 ~4GB VRAM) via `glmocr[selfhosted]` SDK + vLLM backend. `process_document()` renders PDF pages to JPEG (existing), sends them to GLM-OCR singleton converter, assembles markdown with page markers. PaddleOCR retained as fallback.

**Tech Stack:** glmocr SDK, vLLM ≥ 0.19.0, HuggingFace `zai-org/GLM-OCR`, CUDA 11.8+

---

### File Structure

| File | Action | Responsibility |
|------|--------|----------------|
| `app/services/glm_ocr_service.py` | **Create** | Lazy `GlmOcr()` singleton; `convert_images_to_markdown(image_paths) → str` |
| `app/services/gemini_service.py` | **Delete** | Entire file — replaced by GLM-OCR |
| `app/routers/documents.py` | **Modify** | Replace Gemini branch with GLM-OCR call; keep PaddleOCR fallback |
| `app/config.py` | **Modify** | Replace `GEMINI_API_KEY` / `GEMINI_MODEL` with `GLM_OCR_MODEL` / `GLM_OCR_PORT` |
| `requirements.txt` | **Modify** | Replace `google-genai` with `glmocr[selfhosted]` |

---

### Task 1: Create GLM-OCR service

**Files:**
- Create: `app/services/glm_ocr_service.py`

- [ ] **Write `app/services/glm_ocr_service.py`**

```python
"""GLM-OCR PDF-to-Markdown conversion service.

Local deployment via glmocr SDK + vLLM backend.
Singleton pattern — model loads once, vLLM server stays resident.

Input:  sorted page image paths (JPEG, rendered by process_document)
Output: markdown string with <!-- page=N --> markers
"""
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_converter = None


def _get_converter():
    """Lazy-load GLM-OCR singleton.

    First call downloads model (HuggingFace cache) and starts vLLM backend.
    Subsequent calls reuse the same vLLM process.
    """
    global _converter
    if _converter is None:
        logger.info("Loading GLM-OCR (first call — downloading model + starting vLLM)...")
        from glmocr import GlmOcr
        _converter = GlmOcr()
        logger.info("GLM-OCR ready.")
    return _converter


def convert_images_to_markdown(image_paths: list[str]) -> str:
    """Convert page images to markdown with page markers.

    Args:
        image_paths: Sorted list of absolute JPEG paths (one per page).

    Returns:
        Markdown string with ``<!-- page=N -->`` separators.
    """
    converter = _get_converter()

    # Filter out missing files, keep page positions intact
    results = []
    for i, path in enumerate(image_paths):
        if not Path(path).exists():
            logger.warning("Page %d image missing: %s", i + 1, path)
            results.append(f"*[第 {i+1} 页图片缺失]*")
            continue
        try:
            result = converter.parse(path)
            # glmocr returns an object with .text or .markdown attribute
            text = getattr(result, 'text', None) or getattr(result, 'markdown', None) or str(result)
            results.append(text.strip())
        except Exception:
            logger.exception("GLM-OCR page %d failed", i + 1)
            results.append("")

    # Assemble with page markers
    parts = []
    for i, md in enumerate(results):
        if i > 0:
            parts.append(f"\n\n<!-- page={i} -->\n\n")
        parts.append(md or f"*[第 {i+1} 页未识别到文本]*")

    return "".join(parts)


def unload():
    """Release GPU memory (for testing / model reload)."""
    global _converter
    if _converter is not None:
        _converter = None
        import torch
        torch.cuda.empty_cache()
    logger.info("GLM-OCR unloaded.")
```

- [ ] **Commit**

```bash
git add app/services/glm_ocr_service.py
git commit -m "feat: add GLM-OCR service with singleton converter"
```

---

### Task 2: Update config — swap Gemini for GLM-OCR

**Files:**
- Modify: `app/config.py`

- [ ] **Replace Gemini config with GLM-OCR config**

Current (lines 75-77):
```python
# Gemini API (optional — PDF→Markdown OCR, free tier: 1500 req/day)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
```

Replace with:
```python
# GLM-OCR (local — default PDF→Markdown OCR engine)
GLM_OCR_MODEL = os.getenv("GLM_OCR_MODEL", "zai-org/GLM-OCR")
GLM_OCR_PORT = int(os.getenv("GLM_OCR_PORT", "8080"))
```

- [ ] **Commit**

```bash
git add app/config.py
git commit -m "chore: swap Gemini config for GLM-OCR config"
```

---

### Task 3: Modify process_document — replace Gemini with GLM-OCR

**Files:**
- Modify: `app/routers/documents.py`

- [ ] **Edit `process_document()` to use GLM-OCR**

Replace lines 193-206 (the Gemini-vs-Paddle branch) with:

```python
    # GLM-OCR as default, fallback to PaddleOCR
    logger.info("文档 %d: 使用 GLM-OCR …", doc_id)
    try:
        from app.services.glm_ocr_service import convert_images_to_markdown
        page_paths = [str(page_img_dir / f"{i+1}.jpg") for i in range(total_pages)]
        content_md = convert_images_to_markdown(page_paths)
        logger.info("文档 %d: GLM-OCR 完成, %d 字", doc_id, len(content_md))
    except Exception:
        logger.exception("GLM-OCR 失败, 回退到 PaddleOCR")
        content_md = _ocr_with_paddle(doc_id, total_pages, page_img_dir)
```

Also remove the unused `from app.config import GEMINI_API_KEY` import at line 194 (which will be deleted as part of the above replacement).

- [ ] **Commit**

```bash
git add app/routers/documents.py
git commit -m "feat: wire GLM-OCR into process_document as default OCR"
```

---

### Task 4: Update requirements.txt

**Files:**
- Modify: `requirements.txt`

- [ ] **Replace google-genai with glmocr**

Remove:
```
# ── PDF → Markdown via Gemini API (optional — free tier available) ──
google-genai>=1.75.0
```

Add:
```
# ── PDF → Markdown via GLM-OCR (local OCR engine, vLLM backend) ──
glmocr[selfhosted]
```

- [ ] **Commit**

```bash
git add requirements.txt
git commit -m "chore: replace google-genai with glmocr[selfhosted]"
```

---

### Task 5: Delete gemini_service.py

**Files:**
- Delete: `app/services/gemini_service.py`

- [ ] **Remove file**

```bash
git rm app/services/gemini_service.py
```

- [ ] **Commit**

```bash
git commit -m "chore: remove gemini_service (superseded by GLM-OCR)"
```

---

### Task 6: Install dependencies and verify


- [ ] **Install glmocr with selfhosted extras**

```bash
pip install "glmocr[selfhosted]"
```

Expected: successful installation of glmocr and vLLM dependencies.

- [ ] **Download model and verify basic inference**

Create a quick smoke test to verify GLM-OCR loads and runs:
```bash
python -c "
from app.services.glm_ocr_service import convert_images_to_markdown
# If no real image available, this will fail gracefully at image-not-found stage
print('GLM-OCR import OK')
"
```

Expected: prints "GLM-OCR import OK".

- [ ] **Start the app and upload a real test PDF**

```bash
python run.py
```

Then upload a PDF through the admin panel. Check server logs for:
```
GLM-OCR loading (first call — downloading model + starting vLLM)...
GLM-OCR ready.
文档 N: GLM-OCR 完成, XXXX 字
```

- [ ] **Commit final changes if any fixes were needed**

```bash
git add -A
git commit -m "chore: post-install fixes and adjustments"
```
