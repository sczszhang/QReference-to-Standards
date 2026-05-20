"""GLM-OCR PDF-to-Markdown conversion service.

Local deployment via glmocr SDK + vLLM backend.
Singleton pattern — model loads once, vLLM server stays resident.

Input:  sorted page image paths (JPEG, rendered by process_document)
Output: per-page dict with markdown text and figure layout info.
"""
import logging
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)

_converter = None


def _get_converter():
    """Lazy-load GLM-OCR singleton.

    First call downloads model (HuggingFace cache) and starts vLLM backend.
    Subsequent calls reuse the same vLLM process.
    """
    global _converter
    if _converter is None:
        logger.info("Loading GLM-OCR (MaaS cloud mode)...")
        from glmocr import GlmOcr
        _converter = GlmOcr()
        logger.info("GLM-OCR ready.")
    return _converter


def convert_images_to_markdown(image_paths: list[str]) -> list[dict]:
    """Convert page images to markdown, return per-page dicts.

    Each dict contains:
        - markdown (str): page markdown text
        - figures (list[dict]): per-region figure info with cropped PIL Image
          Each figure dict: {label, bbox_norm, bbox_px, pil_image, content}

    Args:
        image_paths: Sorted list of absolute JPEG paths (one per page).

    Returns:
        List of dicts, one per page, in the same order as input.
    """
    converter = _get_converter()

    results = []
    for i, path in enumerate(image_paths):
        if not Path(path).exists():
            logger.warning("Page %d image missing: %s", i + 1, path)
            results.append({"markdown": f"*[第 {i+1} 页图片缺失]*", "figures": []})
            continue

        try:
            result = converter.parse(path)

            page_data = {"markdown": "", "figures": []}

            if hasattr(result, "_error") and result._error:
                logger.warning("GLM-OCR page %d returned error: %s", i + 1, result._error)
                page_data["markdown"] = getattr(result, "markdown_result", None) or ""
                results.append(page_data)
                continue

            markdown_result = getattr(result, "markdown_result", None) or ""
            page_data["markdown"] = markdown_result.strip()

            # ── Extract figures from layout regions ──
            json_result = getattr(result, "json_result", None) or []
            image_files = getattr(result, "image_files", None) or {}

            # Page pixel dimensions from MaaS response (used to de-normalise bbox)
            data_info = getattr(result, "_data_info", {}) or {}
            pages_info = data_info.get("pages", [])
            page_w = pages_info[0].get("width", 0) if pages_info else 0
            page_h = pages_info[0].get("height", 0) if pages_info else 0

            # Load the source page image as a PIL Image (for cropping)
            source_img = None
            try:
                source_img = Image.open(path).convert("RGB")
            except Exception:
                pass

            # Fallback: use actual image dimensions if MaaS data_info unavailable
            if (page_w <= 0 or page_h <= 0) and source_img:
                page_w, page_h = source_img.size

            if isinstance(json_result, list):
                for page_regions in json_result:
                    if not isinstance(page_regions, list):
                        continue

                    for region in page_regions:
                        label = region.get("label", "")
                        if label not in ("figure", "table", "equation", "image"):
                            continue

                        bbox_norm = region.get("bbox_2d")
                        if not bbox_norm or len(bbox_norm) != 4:
                            continue

                        # De-normalise normalised (0-1000) bbox to pixel coords
                        bbox_px = None
                        if page_w > 0 and page_h > 0:
                            bbox_px = [
                                int(bbox_norm[0] * page_w / 1000),
                                int(bbox_norm[1] * page_h / 1000),
                                int(bbox_norm[2] * page_w / 1000),
                                int(bbox_norm[3] * page_h / 1000),
                            ]

                        # Try to get pre-cropped image from image_files
                        pil_image = None
                        img_path_ref = region.get("image_path", "")
                        if img_path_ref:
                            fname = Path(img_path_ref).name
                            pil_image = image_files.get(fname)

                        # Fallback: crop from source page image using bbox_px
                        if pil_image is None and bbox_px and source_img:
                            try:
                                pil_image = source_img.crop((
                                    bbox_px[0], bbox_px[1],
                                    bbox_px[2], bbox_px[3],
                                ))
                            except Exception:
                                pass

                        figure_info = {
                            "label": label,
                            "bbox_norm": bbox_norm,
                            "bbox_px": bbox_px,
                            "content": region.get("content", ""),
                            "pil_image": pil_image,
                        }
                        page_data["figures"].append(figure_info)

            results.append(page_data)

        except Exception:
            logger.exception("GLM-OCR page %d failed", i + 1)
            results.append({"markdown": "", "figures": []})

    return results


def unload():
    """Release GPU memory (for testing / model reload)."""
    global _converter
    if _converter is not None:
        _converter = None
        import torch
        torch.cuda.empty_cache()
    logger.info("GLM-OCR unloaded.")
