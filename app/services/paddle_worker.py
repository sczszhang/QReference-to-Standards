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
    table.predict(Image.fromarray(blank))
    formula.predict(blank)

    _debug_log("pipelines initialized")

    return {
        "layout": layout,
        "ocr": ocr,
        "table": table,
        "formula": formula,
    }


def _debug_log(msg):
    """Write debug message to file (stderr goes to PIPE, can't use print)."""
    try:
        with open("D:/QReference to Standards/_worker_debug.txt", "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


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


def process_page(page_path: str, pipelines: dict) -> dict:
    """Process a single page image, return OCR blocks + layout regions."""
    page_num = int(Path(page_path).stem)

    # Step 1: Layout detection
    try:
        layout_raw = pipelines["layout"].predict(page_path)
        layout_regions = _parse_layout_result(layout_raw)
    except Exception as e:
        layout_regions = []
        _debug_log(f"layout error: {e}")

    # Step 2: OCR on full page
    try:
        ocr_raw = pipelines["ocr"].predict(page_path, use_textline_orientation=True)
        text_blocks = _parse_ocr_result(ocr_raw)
        _debug_log(f"ocr raw len={len(ocr_raw)}, texts={len(text_blocks)}")
    except Exception as e:
        text_blocks = []
        _debug_log(f"ocr error: {e}")

    # Step 3: Table / Formula recognition for relevant layout regions
    page_img = Image.open(page_path).convert("RGB")
    table_idx = 0
    for region in layout_regions:
        rtype = region["type"]
        bbox = region["bbox"]
        x1, y1, x2, y2 = [int(v) for v in bbox]

        if rtype == "table" and x2 > x1 and y2 > y1:
            try:
                crop = page_img.crop((x1, y1, x2, y2))
                tbl_raw = pipelines["table"].predict(crop)
                if tbl_raw:
                    table_res = tbl_raw[0]
                    html = getattr(table_res, "pred_html", "") or ""
                    region["content"] = html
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

    return {
        "page_number": page_num,
        "text_blocks": text_blocks,
        "layout_regions": layout_regions,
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
