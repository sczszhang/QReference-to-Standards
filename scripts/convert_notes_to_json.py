"""Convert 范文写作技巧.md to structured JSON for O(1) section lookup.

Usage:
    python scripts/convert_notes_to_json.py
"""
import json
import re
import sys
from pathlib import Path

NOTES_DIR = Path(__file__).resolve().parent.parent / "data" / "writing-notes"
MD_FILE = NOTES_DIR / "范文写作技巧.md"
JSON_FILE = NOTES_DIR / "范文写作技巧.json"

DOC_TYPE_SUB_SECTIONS = {
    "一、通知": "通知",
    "二、报告": "报告",
    "三、请示": "请示",
    "四、函": "函",
    "五、纪要": "纪要",
    "六、其他常用文种要点": "其他常用文种要点",
    "七、文种适用快速对照表": "文种适用快速对照表",
}


def extract_sections(md: str) -> dict:
    """Parse ## sections from markdown into a nested dict.

    Returns:
        {
            "人物特写": "content...",
            "常用文种写作要求速查": {
                "通知": "sub-content...",
                "报告": "sub-content..."
            },
            ...
        }
    """
    result = {}

    # Find all ## sections (greedy .+ consumes full header line)
    pattern = re.compile(r"^##\s+(.+)[\s\S]*?(?=^##\s(?!#)|\Z)", re.MULTILINE)
    for match in pattern.finditer(md):
        header = match.group(1).strip()
        body = match.group(0)
        # Strip the ## Header line
        _, _, body = body.partition("\n")
        body = body.strip()

        if header == "常用文种写作要求速查":
            result[header] = _parse_doc_type_sections(body)
        else:
            result[header] = body

    return result


def _parse_doc_type_sections(body: str) -> dict:
    """Split '常用文种写作要求速查' body into sub-sections by ### headers."""
    sub_sections = {}
    for h3_marker, key in DOC_TYPE_SUB_SECTIONS.items():
        pattern = rf"###\s*{re.escape(h3_marker)}.*?[\n\r]"
        match = re.search(pattern, body)
        if not match:
            continue
        start = match.start()
        next_section = re.search(r"\n###\s", body[start + 1:])
        end = start + 1 + next_section.start() if next_section else len(body)
        sub_sections[key] = body[start:end].strip()
    return sub_sections


def main():
    if not MD_FILE.exists():
        print(f"Error: {MD_FILE} not found")
        sys.exit(1)

    md = MD_FILE.read_text(encoding="utf-8")
    data = extract_sections(md)

    JSON_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Stats
    total_keys = len(data)
    sub_keys = sum(len(v) for v in data.values() if isinstance(v, dict))
    total_size = JSON_FILE.stat().st_size
    print(f"Converted {MD_FILE.name} → {JSON_FILE.name}")
    print(f"  Top-level sections: {total_keys}")
    print(f"  Sub-sections (doc types): {sub_keys}")
    print(f"  JSON size: {total_size:,} bytes")


if __name__ == "__main__":
    main()
