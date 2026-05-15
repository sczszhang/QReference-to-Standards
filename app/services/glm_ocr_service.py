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
            text = getattr(result, 'text', None) or getattr(result, 'markdown', None) or ""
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
