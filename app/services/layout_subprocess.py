"""Subprocess helper for layout analysis - runs PPStructureV3 in isolated process.

Usage:
    python layout_subprocess.py <image_dir> <output_json>

The script loads all models once, processes all images in <image_dir>,
and writes results to <output_json>. Even if it crashes after writing
results, the output is preserved.
"""
import json
import os
import sys
from pathlib import Path


def main():
    image_dir = Path(sys.argv[1])
    output_path = Path(sys.argv[2])

    # Must be set before any paddle import
    os.environ["DNNL_DEFAULT_DLL"] = "OFF"
    os.environ["FLAGS_use_mkldnn"] = "0"

    from PIL import Image
    import numpy as np

    from paddleocr import PPStructureV3

    engine = PPStructureV3(lang="ch")

    # Collect all image paths sorted
    image_paths = sorted(image_dir.iterdir(), key=lambda p: int(p.stem))
    results = {}

    for img_path in image_paths:
        page_num = int(img_path.stem)
        img = Image.open(img_path).convert("RGB")
        img_array = np.array(img)

        try:
            output = engine.predict(img_array)
            regions = _parse_v3_result(output, img)
            results[page_num] = regions
        except Exception as e:
            results[page_num] = {"_error": str(e)}

    # Write output before potential crash
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, default=str)

    print(f"LAYOUT_DONE: {len(results)} pages processed", flush=True)


def _parse_v3_result(page_results, image):
    """Mirrors ocr_service._parse_v3_result but uses serializable output."""
    from app.services.ocr_service import _parse_v3_result
    return _parse_v3_result(page_results, image)


if __name__ == "__main__":
    main()
