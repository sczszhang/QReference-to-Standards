import logging
import re
from typing import List, Dict, Any

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

try:
    import easyocr
except ImportError:
    logger.warning("easyocr 未安装，OCR 功能不可用")
    easyocr = None

from app.config import OCR_DPI

# 全局初始化 EasyOCR（单例，避免重复加载模型）
_reader = None


def get_reader():
    global _reader
    if easyocr is None:
        raise RuntimeError("easyocr 未安装，请执行 pip install easyocr")
    if _reader is None:
        _reader = easyocr.Reader(["ch_sim", "en"], gpu=False)
    return _reader


def pdf_to_images(pdf_path: str, dpi: int = OCR_DPI) -> List[Any]:
    """将 PDF 每页转为 PIL Image 列表"""
    try:
        import fitz
    except ImportError:
        raise RuntimeError("PyMuPDF (fitz) 未安装，请执行 pip install PyMuPDF")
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


def ocr_page(image) -> List[Dict[str, Any]]:
    """识别单页图片，返回文字块列表，每块包含 text + bbox"""
    reader = get_reader()
    img_array = np.array(image)
    result = reader.readtext(img_array)
    blocks = []
    for bbox, text, confidence in result:
        blocks.append({
            "text": text,
            "bbox": bbox,  # [[x1,y1],[x2,y1],[x2,y2],[x1,y2]]
            "confidence": confidence
        })
    return blocks


def ocr_pdf(pdf_path: str) -> List[Dict[str, Any]]:
    """完整 PDF OCR 流水线，返回每页的文字块列表"""
    images = pdf_to_images(pdf_path)
    pages = []
    for page_idx, img in enumerate(images):
        blocks = ocr_page(img)
        pages.append({
            "page_number": page_idx + 1,
            "blocks": blocks
        })
    return pages


# ═══════════════════════════════════════════════════════════════
# PP-Structure layout analysis (figure/table/equation detection)
# ═══════════════════════════════════════════════════════════════

_layout_engine = None


_layout_engine = None


def get_layout_engine():
    """获取或创建布局分析引擎（PPStructureV3 / PPStructure）。"""
    global _layout_engine
    if _layout_engine is not None:
        return _layout_engine
    engine_cls = None
    # PPStructure is removed in paddleocr >= 3.5; try V3 first, then classic
    try:
        from paddleocr import PPStructureV3 as engine_cls
    except ImportError:
        try:
            from paddleocr import PPStructure as engine_cls
        except ImportError:
            raise RuntimeError("paddleocr 无可用布局分析引擎")
    try:
        _layout_engine = engine_cls(lang="ch")
    except Exception as e:
        logger.warning("布局分析引擎初始化失败（%s），表格/图片检测不可用", e)
        _layout_engine = None
    return _layout_engine


def _normalize_bbox(bbox) -> List[float]:
    """Convert various bbox formats to [x1, y1, x2, y2]."""
    if not bbox:
        return [0.0, 0.0, 0.0, 0.0]
    if len(bbox) == 4:
        return [float(v) for v in bbox]
    if len(bbox) == 2 and len(bbox[0]) == 2:
        return [float(bbox[0][0]), float(bbox[0][1]),
                float(bbox[1][0]), float(bbox[1][1])]
    return [0.0, 0.0, 0.0, 0.0]


_TYPE_MAP = {
    "text": "text",
    "title": "title",
    "figure": "figure",
    "figure_title": "figure",
    "table": "table",
    "equation": "equation",
    "formula": "equation",
    "header": "title",
    "footer": "text",
    "number": "text",
    "reference": "text",
}


def _get_attr(obj, name, default=None):
    """Get attribute or dict key from an object."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _parse_v3_result(page_results, image: Image.Image) -> List[Dict[str, Any]]:
    """Parse PPStructureV3's nested result into the unified region format."""
    if not page_results:
        return []
    page = page_results[0]  # single page result

    # Collect table HTML entries in detection order
    table_html_list = []
    for tr in page.get("table_res_list", []):
        if isinstance(tr, dict):
            html = tr.get("pred_html", "")
            if html:
                table_html_list.append(html)

    # Parse layout blocks from parsing_res_list
    regions = []
    table_idx = 0
    for block in page.get("parsing_res_list", []):
        label = (_get_attr(block, "label") or "").lower()
        bbox = _normalize_bbox(_get_attr(block, "bbox"))
        region_type = _TYPE_MAP.get(label, "text")

        if label == "table":
            html = table_html_list[table_idx] if table_idx < len(table_html_list) else ""
            table_idx += 1
            regions.append({
                "type": "table",
                "bbox": bbox,
                "content": html,
                "img": None,
            })
        elif label in ("figure", "figure_title"):
            img_array = _get_attr(block, "img") or _get_attr(block, "output_img")
            regions.append({
                "type": "figure",
                "bbox": bbox,
                "content": "",
                "img": img_array,
            })
        elif label in ("equation", "formula"):
            content = _get_attr(block, "content") or ""
            regions.append({
                "type": "equation",
                "bbox": bbox,
                "content": content,
                "img": None,
            })
        else:
            # text / title / header / footer — collect content
            content = _get_attr(block, "content") or ""
            regions.append({
                "type": region_type,
                "bbox": bbox,
                "content": content,
                "img": None,
            })

    return regions


def analyze_layout(image: Image.Image) -> List[Dict[str, Any]]:
    """Analyze a page image, return layout regions: {type, bbox, content, img}.

    Returns list of dicts, each with:
      - type: 'text' | 'title' | 'figure' | 'table' | 'equation'
      - bbox: [x1, y1, x2, y2]
      - content: text or table HTML (for text/title/table)
      - img: numpy array or None (cropped sub-image from layout engine)
    """
    engine = get_layout_engine()
    if engine is None:
        return []

    img_array = np.array(image)

    # Detect engine type by checking for predict() method (PPStructureV3)
    if hasattr(engine, "predict"):
        try:
            result = engine.predict(img_array)
            return _parse_v3_result(result, image)
        except Exception as e:
            logger.error("PPStructureV3 layout analysis failed: %s", e)
            return []
    else:
        # Classic PPStructure (__call__ convention)
        try:
            result = engine(img_array)
        except Exception as e:
            logger.error("PPStructure layout analysis failed: %s", e)
            return []

        if not isinstance(result, list):
            logger.warning("PPStructure returned non-list: %s", type(result))
            return []

        regions = []
        for item in result:
            regions.append({
                "type": item.get("type", "text"),
                "bbox": item.get("bbox", [0, 0, 0, 0]),
                "content": item.get("res", {}).get("text", "") or "",
                "img": item.get("img"),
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
    Uses figure_type to match the correct caption type.
    """
    _CAPTION_PATTERNS = {
        "figure": re.compile(r'^(?:图|Figure)\s*\d'),
        "table": re.compile(r'^(?:表|Table)\s*\d'),
    }
    pattern = _CAPTION_PATTERNS.get(figure_type, re.compile(r'^(?:图|表|Figure|Table)\s*\d'))

    x1, y1, x2, y2 = bbox
    captions = []
    for region in page_regions:
        if region["type"] not in ("text", "title"):
            continue
        ry1, ry2 = region["bbox"][1], region["bbox"][3]
        rx1, rx2 = region["bbox"][0], region["bbox"][2]
        # Vertical proximity and horizontal overlap
        if (abs(ry2 - y1) < 50 or abs(ry1 - y2) < 50) and not (rx2 < x1 or rx1 > x2):
            text = region.get("content", "").strip()
            if text and pattern.search(text):
                captions.append(text)
    return captions[0] if captions else ""
