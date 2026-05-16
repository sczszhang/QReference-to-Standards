# GLM-OCR PDF-to-Markdown Integration Design

**Goal:** Replace Gemini API (network-dependent) and PaddleOCR (low quality) with locally-deployed GLM-OCR as the default OCR engine, running on existing CUDA/PyTorch infrastructure.

**Architecture:** GLM-OCR (0.9B params, INT4 ~4GB VRAM) runs locally via `glmocr` SDK + vLLM backend. `process_document()` renders PDF pages to JPEG (already done for preview), then sends them to GLM-OCR for markdown extraction. PaddleOCR retained as fallback for model-load failures.

**Tech Stack:** glmocr[selfhosted] SDK, vLLM >= 0.19.0, HuggingFace `zai-org/GLM-OCR`, CUDA 11.8+, 6GB+ VRAM (INT4 quantized).

---

### File Structure

| File | Action | Responsibility |
|------|--------|----------------|
| `app/services/glm_ocr_service.py` | **Create** | Lazy-load GLM-OCR via `glmocr` SDK singleton; `convert_images_to_markdown(image_paths) → str` with `<!-- page=N -->` markers |
| `app/services/gemini_service.py` | **Delete** | Entire file — replaced by local GLM-OCR |
| `app/routers/documents.py` | **Modify** | `process_document()` calls GLM-OCR instead of Gemini; remove Gemini API key check; keep PaddleOCR as fallback |
| `app/config.py` | **Modify** | Replace `GEMINI_API_KEY` / `GEMINI_MODEL` with `GLM_OCR_MODEL` / `GLM_OCR_PORT` |
| `requirements.txt` | **Modify** | `-google-genai, +glmocr[selfhosted]` |

### Data Flow

```
process_document(doc_id, file_path):
  1. PyMuPDF renders PDF → page JPEGs at PAGE_IMAGES_DIR/doc_id/ (already implemented)
  2. Verify each page .jpg exists
  3. GLM-OCR convert_images_to_markdown(page_paths)
     → _get_converter(): lazy-load GlmOcr() singleton (vLLM backend)
     → for each page: parser.parse(path) → page text
     → assemble with <!-- page=N --> markers
  4. On GLM-OCR failure: fallback to _ocr_with_paddle()
  5. Save content_md to DB (unchanged)
```

### Error Handling

| Scenario | Behavior |
|----------|----------|
| GLM-OCR model load failure | Log error, fallback to PaddleOCR |
| Single page parse failure | Empty string for that page, log warning, continue |
| Page image missing | Skip page, insert placeholder text |
| vLLM OOM | Exception caught at top level, fallback to PaddleOCR |

### Configuration

`app/config.py` changes:
- Remove `GEMINI_API_KEY`, `GEMINI_MODEL`
- Add `GLM_OCR_MODEL = os.getenv("GLM_OCR_MODEL", "zai-org/GLM-OCR")`
- Add `GLM_OCR_PORT = int(os.getenv("GLM_OCR_PORT", "8080"))`

### Implementation Order

1. Create `app/services/glm_ocr_service.py` with singleton converter and batch inference
2. Update `app/config.py` — swap Gemini config for GLM-OCR config
3. Modify `app/routers/documents.py` — replace Gemini branch with GLM-OCR call
4. Update `requirements.txt` — replace `google-genai` with `glmocr[selfhosted]`
5. Delete `app/services/gemini_service.py`
6. Install dependencies and verify first run

### Verification

1. Upload a test PDF via admin panel → observe GLM-OCR processing in logs
2. Verify `content_md` in database contains properly formatted markdown with page markers
3. Verify fallback to PaddleOCR when GLM-OCR is unavailable (config flag or model missing)
4. Check VRAM usage stays within 6GB during inference
