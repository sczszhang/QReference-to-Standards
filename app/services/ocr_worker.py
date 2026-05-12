"""Worker subprocess for EasyOCR.

Isolates torch/PyTorch loading from PaddlePaddle to avoid DLL conflicts.
Called via subprocess with stdin/stdout JSON protocol.

Input:  JSON line with {"path": "image_path"}
Output: JSON line with {"text": str, "blocks": [...]} or {"error": "..."}
"""
import json
import sys
from pathlib import Path

from PIL import Image
import easyocr


def main():
    reader = easyocr.Reader(["ch_sim", "en"], gpu=False)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            msg = json.loads(line)
            img_path = msg.get("path")
            if not img_path:
                print(json.dumps({"error": "No path given"}), flush=True)
                continue

            img_path = Path(img_path)
            if not img_path.exists():
                print(json.dumps({"error": f"File not found: {img_path}"}), flush=True)
                continue

            raw_results = reader.readtext(str(img_path), detail=2)

            # Group into blocks by vertical proximity
            blocks = []
            current_block = []
            prev_y = -1

            for det in raw_results:
                bbox, text, confidence = det
                if not text or not text.strip():
                    continue
                x_coords = [p[0] for p in bbox]
                y_coords = [p[1] for p in bbox]
                x1, y1 = min(x_coords), min(y_coords)
                x2, y2 = max(x_coords), max(y_coords)

                if prev_y >= 0 and abs(y1 - prev_y) > 20:
                    if current_block:
                        blocks.append(current_block)
                    current_block = []
                current_block.append({
                    "text": text,
                    "bbox": [x1, y1, x2, y2],
                    "confidence": float(confidence),
                })
                prev_y = y1

            if current_block:
                blocks.append(current_block)

            result = {
                "text": " ".join(d[1] for d in raw_results if d[1] and d[1].strip()),
                "blocks": [
                    {
                        "text": " ".join(w["text"] for w in block),
                        "bbox": [
                            min(w["bbox"][0] for w in block),
                            min(w["bbox"][1] for w in block),
                            max(w["bbox"][2] for w in block),
                            max(w["bbox"][3] for w in block),
                        ],
                    }
                    for block in blocks
                ],
            }
        except Exception as e:
            result = {"error": str(e)}

        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
