"""PaddlePaddle 隔离子进程 (GPU).

独立产线组合: PaddleOCR(mobile) + LayoutDetection + TableRecognition + FormulaRecognition
通过 stdin/stdout JSON 行协议通信。每个产线独立加载, 显存峰值控制在 3GB 以内。

输入:  {"page_path": "path/to/page.jpg"}
输出:  {"page_number": N, "text_blocks": [...], "layout_regions": [...], "error": null}

启动: python paddle_worker.py --gpu-memory-fraction 0.5
"""
import json
import os
import sys
import argparse
from pathlib import Path

import numpy as np
from PIL import Image

os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")
os.environ.setdefault("FLAGS_allocator_strategy", "naive_best_fit")

# CUDA kernel cache persistence + non-exhaustive cuDNN search
os.environ.setdefault("CUDA_CACHE_PATH", str(Path(__file__).parent.parent.parent / "data" / "cuda_kernel_cache"))
os.environ.setdefault("CUDA_CACHE_MAXSIZE", str(2 * 1024 * 1024 * 1024))
os.environ.setdefault("CUDNN_ALGO_SEARCH", "HEURISTIC")

# Pre-import torch to avoid modelscope DLL loading crash on Windows.
try:
    import torch  # noqa: F401
except ImportError:
    pass


def _init_paddle(gpu_memory_fraction: float = 0.5):
    """Configure PaddlePaddle GPU memory before any model loading."""
    import paddle
    try:
        paddle.set_device("gpu")
        if paddle.device.cuda.device_count() < 1:
            raise RuntimeError("No CUDA device available")
        paddle.set_flags({
            "FLAGS_fraction_of_gpu_memory_to_use": max(gpu_memory_fraction, 0.85),
        })
    except Exception:
        paddle.set_device("cpu")


def _init_pipeline():
    """Load individual PaddleX pipelines — lower VRAM than PPStructureV3."""
    import paddle
    from paddleocr import (
        LayoutDetection,
        PaddleOCR,
        TableRecognitionPipelineV2,
        FormulaRecognition,
    )
    device = "gpu" if paddle.device.get_device().startswith("gpu") else "cpu"

    layout = LayoutDetection(device=device)
    # OCR runs on CPU to save GPU memory for layout/table/formula models
    ocr = PaddleOCR(
        lang="ch",
        device="cpu",
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
        text_det_thresh=0.3,
        text_det_box_thresh=0.5,
        text_recognition_batch_size=6,
        use_textline_orientation=True,
    )
    table = TableRecognitionPipelineV2(device=device)
    formula = FormulaRecognition(device=device)

    # Warm-up each pipeline on a blank image
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    layout.predict(blank)
    ocr.predict(blank, use_textline_orientation=True)
    table.predict(blank)
    formula.predict(blank)

    return {
        "layout": layout,
        "ocr": ocr,
        "table": table,
        "formula": formula,
    }


def _poly_to_bbox(poly):
    """Convert polygon points [[x1,y1],...] to bbox [x1,y1,x2,y2]."""
    if hasattr(poly, 'tolist'):
        poly = poly.tolist()
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


def _parse_ocr_result(raw):
    """Extract text_blocks from PaddleOCR predict output."""
    if not raw:
        return []
    page = raw[0]
    texts = page.get("rec_texts") or []
    scores = page.get("rec_scores") or []
    polys = page.get("dt_polys") or []

    blocks = []
    for i in range(len(texts)):
        text = (texts[i] or "").strip()
        if not text:
            continue
        score = float(scores[i]) if i < len(scores) else 0.0
        poly = polys[i] if i < len(polys) else None
        if poly is None:
            continue
        blocks.append({
            "text": text,
            "bbox": _poly_to_bbox(poly),
            "confidence": score,
        })
    return blocks


def _parse_layout_result(raw):
    """Extract layout regions from LayoutDetection predict output."""
    if not raw:
        return []
    page = raw[0]
    regions = []
    boxes = page.get("boxes") or []
    for box in boxes:
        label = (box.get("label", "text") or "text").lower()
        coord = box.get("coordinate", [0, 0, 0, 0])
        bbox = [float(v) for v in coord] if len(coord) == 4 else [0.0, 0.0, 0.0, 0.0]
        regions.append({"type": label, "bbox": bbox, "content": ""})
    return regions


def _markdown_escape(text: str) -> str:
    """Escape special Markdown characters in plain text."""
    text = text.replace('|', '\\|')
    return text


def _html_table_to_markdown(html: str) -> str:
    """Convert simple HTML table to Markdown pipe-table syntax.

    Handles basic tables with th/td.  Falls back to raw HTML for
    very complex tables (rowspan > 2 or colspan > 2).
    """
    import re as _re

    # Complex tables don't convert cleanly — keep original HTML
    if any(
        int(m.group(1)) > 2
        for m in _re.finditer(r'(?:col|row)span=["\'](\d+)', html)
    ):
        return html

    # Strip thead/tbody/tfoot/caption wrappers
    table_html = _re.sub(
        r'</?(?:thead|tbody|tfoot|caption)[^>]*>', '', html,
        flags=_re.IGNORECASE,
    )
    table_html = _re.sub(
        r'<caption[^>]*>.*?</caption>', '', table_html,
        flags=_re.DOTALL | _re.IGNORECASE,
    )

    rows = []
    for tr_match in _re.finditer(r'<tr[^>]*>(.*?)</tr>', table_html, _re.DOTALL | _re.IGNORECASE):
        cells = []
        for cell_match in _re.finditer(
            r'<(td|th)[^>]*>(.*?)</\1>', tr_match.group(1), _re.DOTALL | _re.IGNORECASE,
        ):
            cell_text = cell_match.group(2)
            cell_text = _re.sub(r'<br\s*/?>', '\n', cell_text, flags=_re.IGNORECASE)
            cell_text = _re.sub(r'<[^>]+>', '', cell_text)
            cell_text = cell_text.strip()
            cell_text = cell_text.replace('|', '\\|')
            cells.append(cell_text)
        if cells:
            rows.append(cells)

    if not rows:
        return html

    max_cols = max(len(r) for r in rows)
    for r in rows:
        r.extend([''] * (max_cols - len(r)))

    lines = [
        '| ' + ' | '.join(rows[0]) + ' |',
        '| ' + ' | '.join(['---'] * max_cols) + ' |',
    ]
    lines.extend('| ' + ' | '.join(r) + ' |' for r in rows[1:])
    return '\n'.join(lines)


def _is_in_region(y: float, regions: list) -> bool:
    """Check if a y-coordinate falls within any occupied region (table/equation/figure)."""
    for rtype, bbox in regions:
        y1, y2 = bbox[1], bbox[3]
        if y1 <= y <= y2:
            return True
    return False


def _bbox_contains_point(px: float, py: float, bbox: list) -> bool:
    """Check if point (px, py) lies within bbox [x1, y1, x2, y2]."""
    x1, y1, x2, y2 = bbox[0], bbox[1], bbox[2], bbox[3]
    return x1 <= px <= x2 and y1 <= py <= y2


def _bbox_overlap_vert(a: list, b: list) -> bool:
    """Check if two bboxes [x1,y1,x2,y2] overlap vertically."""
    return a[1] < b[3] and b[1] < a[3]


def _bbox_height(bbox: list) -> float:
    return bbox[3] - bbox[1]


def assemble_page_markdown(page_number: int, text_blocks: list,
                            layout_regions: list) -> str:
    """Assemble OCR text blocks + layout regions into page-level Markdown.

    Builds markdown at the *visual line* level: text blocks on the same line
    (vertical overlap) are merged left→right, then lines are grouped into
    paragraphs.  Font size (bbox height) drives heading detection; layout
    ``title`` regions also get heading markers.

    Tables → pipe-table markdown, formulas → $$ LaTeX $$, figures → placeholders.
    """

    # ── helpers ──
    def _inside_any(pt_cx: float, pt_cy: float, regions: list) -> bool:
        for lr in regions:
            if _bbox_contains_point(pt_cx, pt_cy, lr.get("bbox", [0, 0, 0, 0])):
                return True
        return False

    # occupied_bboxes — skip text inside these
    occupied_bboxes = [
        lr["bbox"] for lr in layout_regions
        if lr["type"] in ("table", "equation", "figure", "image")
    ]
    title_bboxes = [
        lr["bbox"] for lr in layout_regions if lr["type"] == "title"
    ]

    # ── gather inline text blocks (skip occupied regions) ──
    lines: list[list] = []  # each line: [(text, bbox), …]

    for tb in text_blocks:
        bbox = tb.get("bbox", [0, 0, 0, 0])
        cx = (bbox[0] + bbox[2]) / 2
        cy = (bbox[1] + bbox[3]) / 2
        text = tb.get("text", "").strip()
        if not text:
            continue
        if _inside_any(cx, cy, layout_regions):
            # check whether it's inside an occupied region
            inside = False
            for ob in occupied_bboxes:
                if _bbox_contains_point(cx, cy, ob):
                    inside = True
                    break
            if inside:
                continue

        # assign to an existing visual line if vertical overlap exists
        placed = False
        for line in lines:
            if line and _bbox_overlap_vert(line[-1][1], bbox):
                line.append((text, bbox))
                placed = True
                break
        if not placed:
            lines.append([(text, bbox)])

    # ── sort each line left→right, then all lines top→bottom ──
    for line in lines:
        line.sort(key=lambda x: x[1][0])  # sort by x1 within line
    lines.sort(key=lambda line: line[0][1][1])  # sort by top y1 of first block

    # ── compute median text height for heading detection ──
    heights = [_bbox_height(bbox) for line in lines for _, bbox in line]
    median_h = sorted(heights)[len(heights) // 2] if heights else 20

    # ── merge each line into a single text string ──
    line_texts: list[tuple[float, str, float, bool]] = []  # (y1, text, height, is_title)

    for line in lines:
        parts = []
        x1s = []
        total_height = 0.0
        is_title_line = False
        for text, bbox in line:
            parts.append(text)
            x1s.append(bbox[0])
            total_height += _bbox_height(bbox)
            cx = (bbox[0] + bbox[2]) / 2
            cy = (bbox[1] + bbox[3]) / 2
            for tb in title_bboxes:
                if _bbox_contains_point(cx, cy, tb):
                    is_title_line = True
                    break

        avg_height = total_height / len(line)

        line_text = " ".join(parts)
        y1 = min(t[1][1] for t in line)
        x1 = min(x1s)

        # font-size heading detection: block significantly taller than median
        if not is_title_line and median_h > 10 and avg_height > median_h * 1.5:
            is_title_line = True

        line_texts.append((y1, line_text, avg_height, is_title_line, x1))

    # ── special blocks (tables, formulas, figures) ──
    specials: list[tuple[float, str]] = []
    for lr in layout_regions:
        rtype = lr["type"]
        bbox = lr.get("bbox", [0, 0, 0, 0])
        y1 = bbox[1]
        content = lr.get("content", "")

        if rtype == "table" and content:
            specials.append((y1, content))
        elif rtype == "equation" and content:
            clean = content.strip().strip("$")
            specials.append((y1, f"$$\n{clean}\n$$"))
        elif rtype in ("figure", "image"):
            specials.append((y1,
                             f"![page{page_number} figure](figure://{page_number})"))

    # ── interleave text lines and special blocks by y-position ──
    all_items: list[tuple[float, str, str]] = []  # (y1, type, content)
    for y1, text, _, is_title, x1 in line_texts:
        all_items.append((y1, "text", text, is_title, x1))
    for y1, content in specials:
        all_items.append((y1, "special", content, False, 0))
    all_items.sort(key=lambda e: e[0])

    # ── group into paragraphs ──
    _PARA_GAP = 30       # px gap → new paragraph
    _INDENT_PX = 60      # x1 > this → indented

    paragraphs: list[str] = []
    current_para: list[str] = []

    for y1, typ, content, is_title, x1 in all_items:
        if typ == "special":
            # flush paragraph before a special block
            if current_para:
                paragraphs.append("\n".join(current_para))
                current_para = []
            paragraphs.append(content)
            continue

        # text line
        escaped = _markdown_escape(content)
        if is_title:
            escaped = "## " + escaped
        elif x1 > _INDENT_PX:
            escaped = "> " + escaped

        if not current_para:
            current_para.append(escaped)
        else:
            # check gap from last line's y2
            paragraphs.append("\n".join(current_para))
            current_para = [escaped]

    if current_para:
        paragraphs.append("\n".join(current_para))

    return "\n\n".join(paragraphs)


def process_page(page_path: str, pipelines: dict) -> dict:
    """Process a single page image, return OCR blocks + layout regions."""
    page_num = int(Path(page_path).stem)
    page_img = Image.open(page_path).convert("RGB")

    # Step 1: Layout detection
    try:
        layout_raw = pipelines["layout"].predict(page_path)
        layout_regions = _parse_layout_result(layout_raw)
    except Exception:
        layout_regions = []

    # Step 2: OCR on full page (CPU)
    try:
        ocr_raw = pipelines["ocr"].predict(page_path, use_textline_orientation=True)
        text_blocks = _parse_ocr_result(ocr_raw)
    except Exception:
        text_blocks = []

    # Step 3: Table / Formula recognition for relevant layout regions
    table_idx = 0
    for region in layout_regions:
        rtype = region["type"]
        bbox = region["bbox"]
        x1, y1, x2, y2 = [int(v) for v in bbox]

        if rtype == "table" and x2 > x1 and y2 > y1:
            try:
                crop = page_img.crop((x1, y1, x2, y2))
                tbl_raw = pipelines["table"].predict(np.array(crop))
                if tbl_raw:
                    table_res = tbl_raw[0]
                    html_dict = getattr(table_res, "html", {})
                    if html_dict:
                        html = list(html_dict.values())[0] if html_dict else ""
                        # Strip <html><body> wrappers from table HTML
                        import re as _re
                        table_match = _re.search(r'<table[^>]*>.*?</table>', html, _re.DOTALL | _re.IGNORECASE)
                        if table_match:
                            html = table_match.group(0)
                        # Convert HTML table to Markdown pipe-table syntax
                        region["content"] = _html_table_to_markdown(html)
                region["type"] = "table"
            except Exception:
                region["type"] = "table"
            table_idx += 1

        elif rtype in ("equation", "formula"):
            try:
                crop = page_img.crop((x1, y1, min(x2, page_img.width), min(y2, page_img.height)))
                formula_raw = pipelines["formula"].predict(np.array(crop))
                if formula_raw:
                    content = formula_raw[0]
                    if hasattr(content, "content"):
                        content = content.content
                    region["content"] = str(content) if content else ""
                region["type"] = "equation"
            except Exception:
                region["type"] = "equation"

    # Step 4: Assemble page markdown
    try:
        page_md = assemble_page_markdown(page_num, text_blocks, layout_regions)
    except Exception:
        page_md = ""

    return {
        "page_number": page_num,
        "text_blocks": text_blocks,
        "layout_regions": layout_regions,
        "page_markdown": page_md,
        "error": None,
    }


def main():
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(line_buffering=True)

    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu-memory-fraction", type=float, default=0.5)
    parser.add_argument("--force-cpu", action="store_true")
    args = parser.parse_args()

    if args.force_cpu:
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"

    _init_paddle(args.gpu_memory_fraction)
    pipelines = _init_pipeline()

    print("READY", flush=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            page_path = msg.get("page_path")
            if not page_path:
                result = {"error": "No page_path given"}
            elif not Path(page_path).exists():
                result = {"error": f"File not found: {page_path}"}
            else:
                result = process_page(page_path, pipelines)
        except Exception as e:
            result = {"error": str(e)}

        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
