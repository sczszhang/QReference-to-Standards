"""PaddlePaddle 统一隔离子进程 (GPU).

PP-OCRv4 文字识别 + PPStructureV3 布局分析，通过 stdin/stdout JSON 行协议通信。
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

os.environ["DNNL_DEFAULT_DLL"] = "OFF"
os.environ["FLAGS_use_mkldnn"] = "0"


def _init_paddle(gpu_memory_fraction: float = 0.5):
    """Configure PaddlePaddle GPU memory before any model loading."""
    import paddle
    paddle.set_device("gpu")
    paddle.set_flags({
        "FLAGS_fraction_of_gpu_memory_to_use": gpu_memory_fraction,
    })


def _init_models():
    """Load PP-OCRv4 and PPStructureV3 models, return (ocr, layout)."""
    from paddleocr import PaddleOCR, PPStructureV3

    ocr = PaddleOCR(
        lang="ch",
        use_gpu=True,
        det_db_thresh=0.3,
        det_db_box_thresh=0.5,
        rec_batch_num=6,
        use_angle_cls=True,
        show_log=False,
    )
    layout = PPStructureV3(lang="ch", show_log=False)

    # Warm-up: run one inference on a blank image to trigger GPU init
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    ocr.ocr(blank, cls=True)
    blank_img = Image.fromarray(blank)
    layout.predict(np.array(blank_img))

    return ocr, layout


_TYPE_MAP = {
    "text": "text", "title": "title", "figure": "figure",
    "figure_title": "figure", "table": "table", "equation": "equation",
    "formula": "equation", "header": "title", "footer": "text",
    "number": "text", "reference": "text",
}


def _normalize_bbox(bbox):
    if not bbox:
        return [0.0, 0.0, 0.0, 0.0]
    if len(bbox) == 4 and all(isinstance(v, (int, float)) for v in bbox):
        return [float(v) for v in bbox]
    if len(bbox) == 2 and len(bbox[0]) == 2:
        return [float(bbox[0][0]), float(bbox[0][1]),
                float(bbox[1][0]), float(bbox[1][1])]
    return [0.0, 0.0, 0.0, 0.0]


def _parse_layout_v3(page_results):
    """Parse PPStructureV3 output into serializable region list."""
    if not page_results:
        return []
    page = page_results[0]

    table_html_list = []
    for tr in page.get("table_res_list", []):
        html = tr.get("pred_html", "") if isinstance(tr, dict) else ""
        if html:
            table_html_list.append(html)

    regions = []
    table_idx = 0
    for block in page.get("parsing_res_list", []):
        label = (block.get("label") or "").lower() if isinstance(block, dict) else ""
        bbox = _normalize_bbox(
            block.get("bbox") if isinstance(block, dict) else None
        )
        rtype = _TYPE_MAP.get(label, "text")

        if label == "table":
            html = table_html_list[table_idx] if table_idx < len(table_html_list) else ""
            table_idx += 1
            regions.append({"type": "table", "bbox": bbox, "content": html})
        elif label in ("equation", "formula"):
            content = block.get("content", "") if isinstance(block, dict) else ""
            regions.append({"type": "equation", "bbox": bbox, "content": content})
        elif label in ("figure", "figure_title"):
            regions.append({"type": "figure", "bbox": bbox, "content": ""})
        else:
            content = block.get("content", "") if isinstance(block, dict) else ""
            regions.append({"type": rtype, "bbox": bbox, "content": content})

    return regions


def process_page(page_path: str, ocr, layout) -> dict:
    """Process a single page image, return OCR blocks + layout regions."""
    img = Image.open(page_path).convert("RGB")
    img_array = np.array(img)
    page_num = int(Path(page_path).stem)

    # ── Step 1: OCR ──
    raw = ocr.ocr(img_array, cls=True)
    text_blocks = []
    if raw and raw[0]:
        for det in raw[0]:
            bbox, (text, confidence) = det
            if not text or not text.strip():
                continue
            x_coords = [p[0] for p in bbox]
            y_coords = [p[1] for p in bbox]
            text_blocks.append({
                "text": text,
                "bbox": [min(x_coords), min(y_coords), max(x_coords), max(y_coords)],
                "confidence": float(confidence),
            })

    # ── Step 2: Layout analysis ──
    try:
        layout_result = layout.predict(img_array)
        layout_regions = _parse_layout_v3(layout_result)
    except Exception as e:
        layout_regions = []
        error_str = str(e)
    else:
        error_str = None

    return {
        "page_number": page_num,
        "text_blocks": text_blocks,
        "layout_regions": layout_regions,
        "error": error_str,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu-memory-fraction", type=float, default=0.5)
    args = parser.parse_args()

    _init_paddle(args.gpu_memory_fraction)
    ocr, layout = _init_models()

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
                result = process_page(page_path, ocr, layout)
        except Exception as e:
            result = {"error": str(e)}

        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
