"""OCR 服务 — 保留 PDF 页面预处理功能。

Marker 接管了 OCR 管线后，本模块只负责 PDF 类型检测和页面渲染。
"""
import logging
import os
import re
from typing import List

from PIL import Image

from app.config import PAGE_IMAGES_DIR

logger = logging.getLogger(__name__)


def detect_pdf_type(pdf_path: str) -> str:
    """Detect PDF type: 'text' | 'scanned' | 'mixed'

    Uses PyMuPDF to check each page for text layer.
    """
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
