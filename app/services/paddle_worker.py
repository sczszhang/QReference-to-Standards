"""PaddlePaddle 统一隔离子进程 (GPU).

使用 PPStructureV3 统一产线完成 OCR 文字识别 + 布局分析，通过 stdin/stdout JSON 行协议通信。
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
    """Load PPStructureV3 unified pipeline (OCR + layout in one model)."""
    import paddle
    from paddleocr import PPStructureV3
    device = "gpu" if paddle.device.get_device().startswith("gpu") else "cpu"
    pipeline = PPStructureV3(
        lang="ch",
        device=device,
        # Mobile OCR models (save ~2GB vs server)
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
        # Inference params
        text_det_thresh=0.3,
        text_det_box_thresh=0.5,
        text_recognition_batch_size=6,
        use_textline_orientation=True,
        # Core features
        use_table_recognition=True,
        use_formula_recognition=True,
        # Disabled (not needed for standards documents)
        use_chart_recognition=False,
        use_seal_recognition=False,
    )
    # Warm-up on blank ndarray to trigger all GPU kernels
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    pipeline.predict(blank)
    return pipeline


def _poly_to_bbox(poly):
    """Convert polygon points [[x1,y1],...] to bbox [x1,y1,x2,y2]."""
    if hasattr(poly, 'tolist'):
        poly = poly.tolist()
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


def process_page(page_path: str, pipeline) -> dict:
    """Process a single page image, return OCR blocks + layout regions."""
    page_num = int(Path(page_path).stem)

    # Pass file path directly — canonical PPStructureV3 API
    result = pipeline.predict(page_path)
    res = result[0].json["res"]

    # ── Extract OCR text blocks from overall_ocr_res ──
    ocr_res = res.get("overall_ocr_res", {})
    texts = ocr_res.get("rec_texts") or []
    scores = ocr_res.get("rec_scores") or []
    polys = ocr_res.get("dt_polys") or []

    text_blocks = []
    for i in range(len(texts)):
        text = (texts[i] or "").strip()
        if not text:
            continue
        score = float(scores[i]) if i < len(scores) else 0.0
        poly = polys[i] if i < len(polys) else None
        if poly is None:
            continue
        text_blocks.append({
            "text": text,
            "bbox": _poly_to_bbox(poly),
            "confidence": score,
        })

    # ── Extract layout regions from parsing_res_list ──
    layout_regions = []
    for block in res.get("parsing_res_list", []):
        label = (block.get("block_label") or "text").lower()
        bbox = block.get("block_bbox", [0, 0, 0, 0])
        if isinstance(bbox, list) and len(bbox) == 4:
            bbox = [float(v) for v in bbox]
        else:
            bbox = [0.0, 0.0, 0.0, 0.0]

        content = block.get("block_content", "") or ""

        layout_regions.append({
            "type": label,
            "bbox": bbox,
            "content": content,
        })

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
    pipeline = _init_pipeline()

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
                result = process_page(page_path, pipeline)
        except Exception as e:
            result = {"error": str(e)}

        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
