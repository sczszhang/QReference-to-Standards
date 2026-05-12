"""Subprocess for PaddlePaddle layout analysis.
Isolated from torch/EasyOCR to avoid DLL conflicts.
Usage: python layout_worker.py <pages_dir> <output_json>
"""
import json
import os
import sys
from pathlib import Path

# Must set BEFORE any paddle import
os.environ["DNNL_DEFAULT_DLL"] = "OFF"
os.environ["FLAGS_use_mkldnn"] = "0"

import numpy as np
from PIL import Image
from paddleocr import PPStructureV3


def parse_result(page_results):
    if not page_results:
        return []
    page = page_results[0]
    table_html_list = []
    for tr in page.get("table_res_list", []):
        if isinstance(tr, dict):
            html = tr.get("pred_html", "")
            if html:
                table_html_list.append(html)
    regions = []
    table_idx = 0
    for block in page.get("parsing_res_list", []):
        label = ""
        bbox = [0, 0, 0, 0]
        content = ""
        if isinstance(block, dict):
            label = (block.get("label") or "").lower()
            bbox = block.get("bbox", [0, 0, 0, 0])
        else:
            label = (getattr(block, "label", None) or "").lower()
            bbox = getattr(block, "bbox", [0, 0, 0, 0])
        if isinstance(bbox, list) and len(bbox) == 4:
            bbox = [float(v) for v in bbox]
        elif bbox and len(bbox) == 2 and len(bbox[0]) == 2:
            bbox = [float(bbox[0][0]), float(bbox[0][1]), float(bbox[1][0]), float(bbox[1][1])]
        else:
            bbox = [0, 0, 0, 0]
        type_map = {
            "text": "text", "title": "title", "figure": "figure",
            "figure_title": "figure", "table": "table", "equation": "equation",
            "formula": "equation", "header": "title", "footer": "text",
            "number": "text", "reference": "text",
        }
        region_type = type_map.get(label, "text")
        if label == "table":
            html = table_html_list[table_idx] if table_idx < len(table_html_list) else ""
            table_idx += 1
            regions.append({"type": "table", "bbox": bbox, "content": html})
        elif label == "equation" or label == "formula":
            if isinstance(block, dict):
                content = block.get("content", "")
            else:
                content = getattr(block, "content", "") or ""
            regions.append({"type": "equation", "bbox": bbox, "content": content})
        elif label in ("figure", "figure_title"):
            regions.append({"type": "figure", "bbox": bbox, "content": ""})
        else:
            if isinstance(block, dict):
                content = block.get("content", "")
            else:
                content = getattr(block, "content", "") or ""
            regions.append({"type": region_type, "bbox": bbox, "content": content})
    return regions


def main():
    pages_dir = Path(sys.argv[1])
    output_path = Path(sys.argv[2])

    engine = PPStructureV3(lang="ch")
    results = {}

    image_files = sorted(pages_dir.iterdir(), key=lambda p: int(p.stem))
    for img_path in image_files:
        page_num = int(img_path.stem)
        img = Image.open(img_path).convert("RGB")
        try:
            output = engine.predict(np.array(img))
            regions = parse_result(output)
            results[page_num] = regions
        except Exception as e:
            results[page_num] = {"_error": str(e)}

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, default=str)
    print(f"DONE: {len(results)} pages", flush=True)


if __name__ == "__main__":
    main()
