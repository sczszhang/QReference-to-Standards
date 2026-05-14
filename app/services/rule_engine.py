"""规则引擎 — 后处理流水线。

纯 Python 实现，无框架依赖。五个处理阶段：
1. 全局归一化 (normalize)
2. 换行断句 & 自然段还原 (segment_paragraphs)
3. 条款拆分 (split_clauses)
4. 术语库校验 (TermLibrary 调用)
5. 字段结构化 (extract_fields)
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

_CLAUSE_PATTERNS = [
    # Multi-level: 5.3.2.1  or  5.3.2.1 标题文字
    re.compile(r'^(\d+(?:\.\d+){2,})(?:\s+([一-鿿\w].*))?$'),
    # Two-level: 5.3 标题(必须以中文开头，过滤掉表格数据行如"0.1 1:500 0.05")
    re.compile(r'^(\d+\.\d+)\s+([一-鿿][一-鿿\w\s]*)$'),
    # 第X条
    re.compile(r'^第(\d+(?:\.\d+)*)条[：\s]*(.*)$'),
    re.compile(r'^(第[一二三四五六七八九十百千\d]+条)[：\s]*(.*)$'),
    # Appendix: A.1
    re.compile(r'^([A-Z]\.\d+)[：\s]+(.*)$'),
    re.compile(r'^附录\s*([A-Z])'),
    re.compile(r'^(前言|范围|规范性引用文件|术语和定义|总则)\s*$'),
]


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


# ── 阶段 3: 条款拆分 ──

_META_SECTIONS = {"前言", "范围", "规范性引用文件", "术语和定义", "总则",
                  "目次", "目 次", "参考文献", "参考文 献", "引言", "引 言"}
_META_PATTERN = re.compile(
    r"^(?:前\s*言|引\s*言|目\s*次|范\s*围|"
    r"规范性引用文件|术语和定义|参考文\s*献|总\s*则)$"
)


def _compute_section_path(number: str) -> str:
    if not number:
        return ''
    parts = number.split('.')
    if len(parts) < 2:
        return ''
    prefixes = ['.'.join(parts[:i + 1]) for i in range(len(parts) - 1)]
    return '/'.join(prefixes)


def _parse_clause_start(line: str) -> Optional[Dict]:
    stripped = line.strip()
    if not stripped:
        return None

    if stripped in _META_SECTIONS or _META_PATTERN.match(stripped):
        return {
            "clause_number": "",
            "clause_title": stripped,
            "clause_type": "meta",
            "content": stripped,
        }

    m = re.match(r'^附录\s*([A-Z])[：\s]*(.*)$', stripped)
    if m:
        clause_num = f"{m.group(1)}"
        title = m.group(2).strip()
        return {
            "clause_number": clause_num,
            "clause_title": title,
            "clause_type": "appendix",
            "section_path": clause_num,
            "content": stripped,
        }

    for pat in _CLAUSE_PATTERNS:
        m = pat.match(stripped)
        if m:
            groups = m.groups()
            clause_num = groups[0]
            title = groups[1] if len(groups) > 1 and groups[1] else ""
            title = re.split(r'[。！？]', title, maxsplit=1)[0].strip()
            if len(title) > 150:
                title = ''
            return {
                "clause_number": clause_num,
                "clause_title": title,
                "clause_type": "normal",
                "section_path": _compute_section_path(clause_num),
                "content": stripped,
            }

    return None


def split_clauses(paragraphs: List[str]) -> List[Dict]:
    clauses: List[Dict] = []
    current: Optional[Dict] = None

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        parsed = _parse_clause_start(para)
        if parsed:
            if current:
                clauses.append(current)
            current = parsed
        else:
            if current:
                current["content"] += "\n" + para
            else:
                current = {
                    "clause_number": "",
                    "clause_title": "",
                    "clause_type": "normal",
                    "section_path": "",
                    "content": para,
                }

    if current:
        clauses.append(current)

    return clauses


# ── 阶段 5: 字段结构化 ──

def _derive_mandatory_type(standard_code: str) -> Optional[str]:
    if not standard_code:
        return None
    code = standard_code.strip()
    if code.startswith("GB/T") or code.startswith("GB/T "):
        return "recommended"
    if code.startswith("GB "):
        return "mandatory"
    return None


def _extract_keywords(text: str, term_library=None) -> List[str]:
    keywords = []
    if term_library:
        keywords.extend(term_library.detect_terms(text))
    _STOP_CHARS = frozenset('的了在是与我有着不和就对以要到会也能上下中')
    cjk = re.findall(r'[一-鿿]', text)
    for i in range(len(cjk) - 1):
        bigram = cjk[i] + cjk[i + 1]
        if bigram not in keywords and bigram not in _STOP_CHARS:
            keywords.append(bigram)
    return keywords


def extract_fields(clause: Dict, standard_code: str, page_number: int,
                   chapter_title: str = "", term_library=None) -> Dict:
    return {
        "standard_code": standard_code,
        "chapter_title": chapter_title,
        "clause_number": clause.get("clause_number", ""),
        "clause_title": clause.get("clause_title", ""),
        "content": clause.get("content", ""),
        "clause_type": clause.get("clause_type", "normal"),
        "mandatory_type": _derive_mandatory_type(standard_code),
        "section_path": clause.get("section_path", ""),
        "keywords": json.dumps(
            _extract_keywords(clause.get("content", ""), term_library),
            ensure_ascii=False
        ),
        "auto_keywords": json.dumps(
            _extract_keywords(clause.get("content", ""), term_library),
            ensure_ascii=False
        ),
        "page_number": page_number,
    }
