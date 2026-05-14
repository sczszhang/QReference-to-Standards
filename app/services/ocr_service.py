"""OCR 服务 — 统一入口。

负责:
1. PDF 类型检测 (文字型 / 扫描件 / 混合型)
2. 启动 paddle_worker 子进程
3. 页面预处理 (干扰项去除)
4. 融合 OCR + 布局分析结果
"""
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image

from app.config import PAGE_IMAGES_DIR

logger = logging.getLogger(__name__)

# ── PDF 类型检测 ──

def detect_pdf_type(pdf_path: str) -> str:
    """检测 PDF 类型: 'text' | 'scanned' | 'mixed'

    用 PyMuPDF 检查每页是否包含文本层。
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


# ── 页面预处理 (干扰项去除) ──

_HEADER_FOOTER_RATIO = 0.08

_PAGE_NUMBER_RE = re.compile(r'^[\—\-\s]*\d+[\—\-\s]*$')
_STANDARD_HEADER_RE = re.compile(r'^(?:GB|CJJ|CH|CJ|TB|DL)[ /T]*[\d.]*\d')
_PAGE_HEADER_FOOTER_RE = re.compile(r'^第[一二三四五六七八九十\d]+页|共\d+页')


def _is_interference(region: Dict, page_w: int, page_h: int) -> Tuple[bool, str]:
    """判断布局区域是否为干扰项。"""
    bbox = region.get("bbox", [0, 0, 0, 0])
    x1, y1, x2, y2 = bbox
    rtype = region.get("type", "")

    if y1 < page_h * _HEADER_FOOTER_RATIO or y2 > page_h * (1 - _HEADER_FOOTER_RATIO):
        content = region.get("content", "").strip()
        if _PAGE_NUMBER_RE.match(content):
            return True, "page_number"
        if _STANDARD_HEADER_RE.match(content):
            return True, "standard_header"
        if _PAGE_HEADER_FOOTER_RE.match(content):
            return True, "page_header_footer"
        if not content or len(content) < 5:
            return True, "header_footer_blank"

    if rtype == "header" or rtype == "footer":
        return True, "layout_header_footer"

    return False, ""


def _remove_interference(regions: List[Dict], page_w: int, page_h: int) -> List[Dict]:
    """去除干扰区域, 返回有效区域列表。"""
    valid = []
    for r in regions:
        is_interference, reason = _is_interference(r, page_w, page_h)
        if is_interference:
            r["ignored"] = True
            r["ignore_reason"] = reason
            logger.debug("干扰项去除: %s (bbox=%s)", reason, r.get("bbox"))
        valid.append(r)
    return [r for r in valid if not r.get("ignored")]


# ── PDF 转图片 ──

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


# ── 文字型 PDF 文本提取 ──

def _extract_text_blocks(page) -> List[Dict]:
    """从文字型 PDF 页面提取文本块，包含位置信息。"""
    blocks = []
    for b in page.get_text("dict").get("blocks", []):
        if b.get("type") == 0:
            for line in b.get("lines", []):
                text = "".join(
                    span.get("text", "") for span in line.get("spans", [])
                ).strip()
                if not text:
                    continue
                bbox = line.get("bbox", [0, 0, 0, 0])
                blocks.append({
                    "text": text,
                    "bbox": bbox,
                    "confidence": 1.0,
                })
    return blocks


# ── Paddle 子进程管理 ──

_paddle_process: Optional[subprocess.Popen] = None
_paddle_call_count: int = 0
_PADDLE_RESTART_INTERVAL = 200  # 每处理 N 页重启子进程，释放 GPU 缓存


def _get_paddle_worker_path() -> str:
    return str(Path(__file__).parent / "paddle_worker.py")


def _get_python_executable() -> str:
    """Return the Python executable from the conda env if available."""
    # CONDA_PREFIX points to the conda environment root
    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        candidate = Path(conda_prefix) / "python.exe"
        if candidate.exists():
            return str(candidate)
    return sys.executable


def _restart_paddle_worker(gpu_memory_fraction: float = 0.5):
    """强制重启 Paddle 子进程。"""
    global _paddle_process, _paddle_call_count
    stop_paddle_worker()
    _paddle_process = None
    _paddle_call_count = 0
    start_paddle_worker(gpu_memory_fraction)


def start_paddle_worker(gpu_memory_fraction: float = 0.5):
    """启动 Paddle 隔离子进程。"""
    global _paddle_process
    if _paddle_process is not None:
        return

    worker_script = _get_paddle_worker_path()
    python_exe = _get_python_executable()
    cmd = [python_exe, worker_script,
           "--gpu-memory-fraction", str(gpu_memory_fraction)]
    if os.environ.get("PADDLE_FORCE_CPU"):
        cmd.append("--force-cpu")
    _paddle_process = subprocess.Popen(cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # merge stderr→stdout to avoid PIPE deadlock
        text=True,
        bufsize=1,
    )

    # Read past all init log lines until the READY marker
    while True:
        line = _paddle_process.stdout.readline()
        if line.strip() == "READY":
            break
        if not line:
            # Process died during init
            _paddle_process.wait(timeout=5)
            _paddle_process = None
            raise RuntimeError(f"Paddle worker died during startup (exit code: {_paddle_process.returncode})")


def stop_paddle_worker():
    """停止 Paddle 隔离子进程。"""
    global _paddle_process
    if _paddle_process is not None:
        _paddle_process.terminate()
        _paddle_process.wait(timeout=30)
        _paddle_process = None


def _call_paddle(page_image_path: str) -> Dict:
    """向 paddle_worker 发送请求并获取结果。"""
    global _paddle_process, _paddle_call_count

    # 定期重启以释放 GPU 缓存
    if _paddle_call_count >= _PADDLE_RESTART_INTERVAL:
        logger.info("Paddle 子进程已达 %d 页上限，重启...", _PADDLE_RESTART_INTERVAL)
        _restart_paddle_worker()

    if _paddle_process is None or _paddle_process.poll() is not None:
        _paddle_process = None
        start_paddle_worker()

    request = json.dumps({"page_path": page_image_path}) + "\n"
    _paddle_process.stdin.write(request)
    _paddle_process.stdin.flush()

    # Read lines until we get valid JSON (skip C++ stdout noise from PaddlePaddle)
    for _ in range(50):
        response = _paddle_process.stdout.readline()
        if not response:
            # Process died — restart and retry once
            logger.warning("Paddle 子进程无响应，重启重试...")
            try:
                _restart_paddle_worker()
            except Exception:
                _paddle_process = None
                return {"error": "Paddle worker restart failed"}
            _paddle_process.stdin.write(request)
            _paddle_process.stdin.flush()
            # After restart, also skip non-JSON lines
            for _ in range(50):
                response = _paddle_process.stdout.readline()
                if not response:
                    _paddle_process = None
                    return {"error": "Paddle worker died after restart"}
                try:
                    _paddle_call_count += 1
                    return json.loads(response)
                except json.JSONDecodeError:
                    continue
            _paddle_process = None
            return {"error": "Paddle worker returned no valid JSON after restart"}
        try:
            _paddle_call_count += 1
            return json.loads(response)
        except json.JSONDecodeError:
            logger.debug("跳过 Paddle 非 JSON 输出: %s", response.strip()[:100])
            continue

    return {"error": "Paddle worker: 50 non-JSON lines in a row"}


# ── 主处理函数 ──

_PAGE_NUMBER_MD_RE = re.compile(r'^[\—\-\s]*\d+[\—\-\s]*$')
_STANDARD_HEADER_MD_RE = re.compile(r'^(?:GB|CJJ|CH|CJ|TB|DL)[ /T]*[\d.]*\d')
_PAGE_HEADER_FOOTER_MD_RE = re.compile(r'^第[一二三四五六七八九十\d]+页|共\d+页')


def _clean_page_markdown(md: str) -> str:
    """Remove page-number and standard-header lines from assembled markdown."""
    parts = md.split("\n\n")
    cleaned = []
    for p in parts:
        line = p.strip()
        if _PAGE_NUMBER_MD_RE.match(line):
            continue
        if _STANDARD_HEADER_MD_RE.match(line):
            continue
        if _PAGE_HEADER_FOOTER_MD_RE.match(line):
            continue
        cleaned.append(p)
    return "\n\n".join(cleaned)


def process_pdf_page(page_image_path: str, page_num: int) -> Dict:
    """处理单个 PDF 页面。"""
    img = Image.open(page_image_path)
    page_w, page_h = img.size

    result = _call_paddle(page_image_path)

    if result.get("layout_regions"):
        result["layout_regions"] = _remove_interference(
            result["layout_regions"], page_w, page_h
        )

    if result.get("page_markdown"):
        result["page_markdown"] = _clean_page_markdown(result["page_markdown"])

    return result


# ── 保留辅助函数 (测试兼容) ──

_TYPE_MAP = {
    "text": "text", "title": "title", "figure": "figure",
    "figure_title": "figure", "table": "table", "equation": "equation",
    "formula": "equation", "header": "title", "footer": "text",
    "number": "text", "reference": "text",
}


def _normalize_bbox(bbox) -> List[float]:
    if not bbox:
        return [0.0, 0.0, 0.0, 0.0]
    if len(bbox) == 4 and all(isinstance(v, (int, float)) for v in bbox):
        return [float(v) for v in bbox]
    if len(bbox) == 2 and len(bbox[0]) == 2:
        return [float(bbox[0][0]), float(bbox[0][1]),
                float(bbox[1][0]), float(bbox[1][1])]
    return [0.0, 0.0, 0.0, 0.0]


def crop_figure(image, bbox) -> Image.Image:
    x1, y1, x2, y2 = [int(v) for v in bbox]
    return image.crop((x1, y1, x2, y2))


def extract_caption(figure_type: str, page_regions: List[Dict], bbox: List[float]) -> str:
    _CAPTION_PATTERNS = {
        "figure": re.compile(r'^(?:图|Figure)\s*\d'),
        "table": re.compile(r'^(?:表|Table)\s*\d'),
    }
    pattern = _CAPTION_PATTERNS.get(figure_type, re.compile(r'^(?:图|表|Figure|Table)\s*\d'))
    x1, y1, x2, y2 = bbox
    captions = []
    for region in page_regions:
        if region.get("type") not in ("text", "title"):
            continue
        ry1, ry2 = region["bbox"][1], region["bbox"][3]
        rx1, rx2 = region["bbox"][0], region["bbox"][2]
        if (abs(ry2 - y1) < 50 or abs(ry1 - y2) < 50) and not (rx2 < x1 or rx1 > x2):
            text = region.get("content", "").strip()
            if text and pattern.search(text):
                captions.append(text)
    return captions[0] if captions else ""


def analyze_layout(image: Image.Image) -> List[Dict]:
    """Legacy function kept for backward compatibility."""
    logger.warning("analyze_layout() is deprecated, use process_pdf_page() instead")
    return []


def get_layout_engine():
    logger.warning("get_layout_engine() is deprecated")
    return None
