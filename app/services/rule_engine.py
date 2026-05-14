"""文本归一化工具。

保留 normalize_text（Unicode 归一化、全半角统一）用于 OCR 后处理。
段落分割和条款拆分功能已迁移至 LLM 流水线。
"""
import json
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

# ── 阶段 1: 全局归一化 ──

_FULL_TO_HALF = str.maketrans({
    '０': '0', '１': '1', '２': '2', '３': '3', '４': '4',
    '５': '5', '６': '6', '７': '7', '８': '8', '９': '9',
    'Ａ': 'A', 'Ｂ': 'B', 'Ｃ': 'C', 'Ｄ': 'D', 'Ｅ': 'E',
    'Ｆ': 'F', 'Ｇ': 'G', 'Ｈ': 'H', 'Ｉ': 'I', 'Ｊ': 'J',
    'Ｋ': 'K', 'Ｌ': 'L', 'Ｍ': 'M', 'Ｎ': 'N', 'Ｏ': 'O',
    'Ｐ': 'P', 'Ｑ': 'Q', 'Ｒ': 'R', 'Ｓ': 'S', 'Ｔ': 'T',
    'Ｕ': 'U', 'Ｖ': 'V', 'Ｗ': 'W', 'Ｘ': 'X', 'Ｙ': 'Y',
    'Ｚ': 'Z',
    'ａ': 'a', 'ｂ': 'b', 'ｃ': 'c', 'ｄ': 'd', 'ｅ': 'e',
    'ｆ': 'f', 'ｇ': 'g', 'ｈ': 'h', 'ｉ': 'i', 'ｊ': 'j',
    'ｋ': 'k', 'ｌ': 'l', 'ｍ': 'm', 'ｎ': 'n', 'ｏ': 'o',
    'ｐ': 'p', 'ｑ': 'q', 'ｒ': 'r', 'ｓ': 's', 'ｔ': 't',
    'ｕ': 'u', 'ｖ': 'v', 'ｗ': 'w', 'ｘ': 'x', 'ｙ': 'y',
    'ｚ': 'z',
})

_PREFIX_PATTERNS = [
    re.compile(r'^本规范[\s　]*'),
    re.compile(r'^注\d*[：:]\s*'),
]


def normalize_text(text: str) -> str:
    """全局归一化。"""
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_FULL_TO_HALF)
    text = re.sub(r'[　]+', ' ', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'(\d)：(?=\d)', r'\1:', text)
    text = re.sub(r'([GT])：', r'\1:', text)
    text = re.sub(r'(\d)．(\d)', r'\1.\2', text)
    text = text.replace('％', '%')
    text = re.sub(r'，(?=[A-Za-z0-9])', ', ', text)
    text = re.sub(r'(?<=[A-Za-z0-9])，', ',', text)
    text = re.sub(r'（([^）]*[A-Za-z0-9][^）]*)）', r'(\1)', text)
    for pat in _PREFIX_PATTERNS:
        text = pat.sub('', text)
    return text.strip()


# ── 阶段 2: 换行断句 & 自然段还原 ──

_SENTENCE_END = re.compile(r'[。！？；](?:[""」』\)）])?$')


class LineInfo:
    def __init__(self, text: str, y: float = 0.0, font_size: float = 0.0,
                 x_start: float = 0.0, x_end: float = 0.0):
        self.text = text
        self.y = y
        self.font_size = font_size
        self.x_start = x_start
        self.x_end = x_end

    @property
    def is_sentence_end(self) -> bool:
        return bool(_SENTENCE_END.search(self.text.strip()))

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


def segment_paragraphs(lines: List[LineInfo],
                       y_gap_threshold: float = 30.0,
                       font_size_ratio_threshold: float = 1.2) -> List[str]:
    if not lines:
        return []

    paragraphs = []
    current_lines = [lines[0]]

    for i in range(1, len(lines)):
        prev = lines[i - 1]
        curr = lines[i]

        if curr.is_empty:
            if current_lines:
                paragraphs.append(_join_lines(current_lines))
                current_lines = []
            continue

        if prev.is_empty:
            if current_lines:
                paragraphs.append(_join_lines(current_lines))
            current_lines = [curr]
            continue

        gap = curr.y - prev.y
        font_growth = curr.font_size / max(prev.font_size, 1)

        is_new_para = False

        if gap > y_gap_threshold:
            is_new_para = True
        elif font_growth >= font_size_ratio_threshold:
            is_new_para = True
        elif prev.is_sentence_end and gap >= y_gap_threshold * 0.5:
            is_new_para = True

        if is_new_para:
            paragraphs.append(_join_lines(current_lines))
            current_lines = [curr]
        else:
            current_lines.append(curr)

    if current_lines:
        paragraphs.append(_join_lines(current_lines))

    return [p for p in paragraphs if p.strip()]


def _join_lines(lines: List[LineInfo]) -> str:
    parts = []
    for i, line in enumerate(lines):
        text = line.text.strip()
        if not text:
            continue
        if parts:
            prev = parts[-1]
            if prev and ord(prev[-1]) in (0x3002, 0xFF01, 0xFF1F, 0xFF1B):
                parts.append('\n')
            else:
                parts.append(' ')
        parts.append(text)
    return ''.join(parts)


def lines_from_ocr_blocks(blocks: List[Dict]) -> List[LineInfo]:
    """Convert OCR text_blocks to list of LineInfo, sorted by y then x.

    Accepts both flat [x1, y1, x2, y2] and point-list [[x1, y1], ...] bbox.
    """
    lines = []
    for b in blocks:
        bbox = b.get("bbox", [0, 0, 0, 0])
        if bbox and isinstance(bbox[0], (list, tuple)):
            x1, y1 = bbox[0]
            x2, y2 = bbox[2]
        else:
            x1, y1, x2, y2 = bbox
        line = LineInfo(
            text=b.get("text", ""),
            y=(y1 + y2) / 2,
            x_start=x1,
            x_end=x2,
        )
        lines.append(line)
    lines.sort(key=lambda l: (l.y, l.x_start))
    return lines


