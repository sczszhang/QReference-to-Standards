"""Marker PDF-to-Markdown conversion service.

Wraps marker-pdf (Surya OCR + layout + Texify) with singleton model loading.
Converts a full PDF in one call — no subprocess, no page-by-page IPC.

GPU memory: Surya models peak at ~5GB on a 6GB card.
Lower ``SURYA_OCR_DPI`` (default 300 → 150) reduces memory at minimal quality cost.
"""
import logging
import os
from typing import Tuple, Dict

from PIL import Image

# Reduce OCR DPI to fit 6GB VRAM (default 300)
os.environ.setdefault("SURYA_OCR_DPI", "150")
# Reduce sync overhead on small GPUs
os.environ.setdefault("TORCH_CUDA_SYNC", "0")

logger = logging.getLogger(__name__)

_converter = None


def _get_converter():
    global _converter
    if _converter is None:
        logger.info("Loading Marker PdfConverter (first call — may take a while)...")
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict
        _converter = PdfConverter(
            config={},
            artifact_dict=create_model_dict(),
        )
        logger.info("Marker PdfConverter loaded (ocr_dpi=%s).", os.environ.get("SURYA_OCR_DPI"))
    return _converter


def convert_pdf(pdf_path: str) -> Tuple[str, Dict[str, Image.Image]]:
    """Convert a full PDF to Markdown.

    Returns:
        (markdown_text, images_dict)
        images_dict maps names like ``image_0.png`` to PIL Image objects.
        The markdown references them as ``![caption](image:image_0.png)``.
    """
    converter = _get_converter()
    try:
        result = converter(pdf_path)
    finally:
        import torch
        torch.cuda.empty_cache()

    md = result.markdown
    images = result.images or {}
    logger.info("Marker conversion done: %d chars, %d images", len(md), len(images))
    return md, images
