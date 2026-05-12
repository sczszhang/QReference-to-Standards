import re
from html.parser import HTMLParser
from typing import List, Dict, Any, Tuple, Union


def normalize_ocr_text(text: str) -> str:
    """Post-process OCR text to fix common EasyOCR recognition errors.

    EasyOCR on Chinese technical docs often outputs full-width CJK glyphs
    for what should be half-width symbols in numeric/technical contexts.
    """
    # Full-width colon between digits → half-width  (1：500 → 1:500)
    text = re.sub(r'(\d)：(?=\d)', r'\1:', text)
    # full-width colon following a digit+unit pattern
    text = re.sub(r'(m|km|cm|mm|%)：(?=\d)', r'\1:', text, flags=re.I)
    # full-width colon after a standard code prefix
    text = re.sub(r'([GT])：', r'\1:', text)

    # Full-width dot between digits → half-width  (1．1 → 1.1)
    text = re.sub(r'(\d)．(\d)', r'\1.\2', text)

    # Full-width percent → half-width
    text = text.replace('％', '%')

    # Full-width space → half-width space
    text = text.replace('　', ' ')

    # Full-width comma preceding alphanumeric → half-width
    text = re.sub(r'，(?=[a-zA-Z0-9])', r', ', text)
    text = re.sub(r'(?<=[a-zA-Z0-9])，', r',', text)

    # Full-width parentheses containing alphanumeric → half-width
    # e.g. （GB/T 7929-2017）→ (GB/T 7929-2017)
    text = re.sub(r'（([^）]*[a-zA-Z0-9][^）]*)）', r'(\1)', text)

    # Multiple consecutive spaces → single space
    text = re.sub(r' {2,}', ' ', text)

    return text


def html_table_to_markdown(html: str) -> str | None:
    """Convert a simple PP-Structure HTML table to GitHub-flavoured Markdown.

    Returns None when the input doesn't look like a table, so callers can
    fall back to other representations.
    """
    if not html or '<table' not in html.lower():
        return None

    class _TableParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows: list[list[str]] = []
            self._row: list[str] = []
            self._cell = ""
            self._in_cell = False

        def handle_starttag(self, tag, attrs):
            if tag == 'tr':
                self._row = []
            elif tag in ('td', 'th'):
                self._cell = ""
                self._in_cell = True

        def handle_endtag(self, tag):
            if tag in ('td', 'th'):
                self._row.append(self._cell.strip())
                self._in_cell = False
            elif tag == 'tr':
                if self._row:
                    self.rows.append(self._row)
                    self._row = []

        def handle_data(self, data):
            if self._in_cell:
                self._cell += data

    parser = _TableParser()
    parser.feed(html)

    if not parser.rows:
        return None

    lines: list[str] = []
    for i, row in enumerate(parser.rows):
        lines.append('| ' + ' | '.join(row) + ' |')
        if i == 0:
            lines.append('| ' + ' | '.join('---' for _ in row) + ' |')

    return '\n'.join(lines)


def _estimate_row_height(blocks: List[Dict[str, Any]]) -> float:
    """Estimate median row height from bounding boxes."""
    heights = []
    for b in blocks:
        h = b["bbox"][2][1] - b["bbox"][0][1]
        if h > 0:
            heights.append(h)
    if not heights:
        return 30.0
    heights.sort()
    return heights[len(heights) // 2]  # median


def sort_blocks(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 y 坐标从上到下、x 坐标从左到右排序"""
    if not blocks:
        return blocks
    row_h = max(_estimate_row_height(blocks) * 0.8, 10)

    def sort_key(b):
        y_center = (b["bbox"][0][1] + b["bbox"][2][1]) / 2
        x_center = (b["bbox"][0][0] + b["bbox"][1][0]) / 2
        return (round(y_center / row_h), x_center)
    return sorted(blocks, key=sort_key)


def _build_paragraph_from_blocks(blocks: List[Dict]) -> Tuple[str, float, float]:
    """Build paragraph text and y-range from a list of same-row blocks."""
    parts = []
    y_min = min(b["bbox"][0][1] for b in blocks)
    y_max = max(b["bbox"][2][1] for b in blocks)
    prev_right = blocks[0]["bbox"][1][0]
    for b in blocks:
        if parts and b["bbox"][0][0] - prev_right > 20:
            parts.append(" ")
        parts.append(b["text"])
        prev_right = b["bbox"][1][0]
    return "".join(parts), y_min, y_max


def merge_paragraphs_with_positions(
    blocks: List[Dict[str, Any]], y_threshold: int = 40
) -> List[Tuple[str, float, float]]:
    """Merge blocks into paragraphs, returning (text, y_min, y_max) for each."""
    if not blocks:
        return []
    sorted_blocks = sort_blocks(blocks)
    result = []
    row_blocks = [sorted_blocks[0]]
    prev_y = (sorted_blocks[0]["bbox"][0][1] + sorted_blocks[0]["bbox"][2][1]) / 2

    for block in sorted_blocks[1:]:
        cur_y = (block["bbox"][0][1] + block["bbox"][2][1]) / 2
        if abs(cur_y - prev_y) < y_threshold:
            row_blocks.append(block)
        else:
            result.append(_build_paragraph_from_blocks(row_blocks))
            row_blocks = [block]
        prev_y = cur_y

    if row_blocks:
        result.append(_build_paragraph_from_blocks(row_blocks))
    return result


def merge_paragraphs(blocks: List[Dict[str, Any]], y_threshold: int = 40) -> List[str]:
    """将同段的文字块合并为段落文本列表"""
    return [text for text, _, _ in merge_paragraphs_with_positions(blocks, y_threshold)]


# ── 条款编号解析 ──

# Pattern → (number, title)
_CLAUSE_PATTERNS = [
    # "4.2.3 高程精度" or bare "4.2.3.1"  (≥3 levels → strict match)
    re.compile(r'^(\d+(?:\.\d+){2,})(?:\s+(\S.*))?$'),
    # "4.2 高程精度"  (2 levels → must have title text to avoid false match on decimals)
    re.compile(r'^(\d+\.\d+)\s+(\S.*)$'),
    # "第4.2.3条 高程精度要求" / "第5条"
    re.compile(r'^第(\d+(?:\.\d+)*)条[：\s]*(.*)$'),
    # "第一条 总则" / "第十二条 测量"
    re.compile(r'^(第[一二三四五六七八九十百千\d]+条)[：\s]*(.*)$'),
    # "A.1 附录A"  (appendix)
    re.compile(r'^([A-Z]\.\d+)[：\s]+(.*)$'),
]


def _compute_section_path(number: str) -> str:
    """Derive parent-section path from a dotted clause number.

    >>> _compute_section_path('4.2.3')
    '4/4.2'
    >>> _compute_section_path('4.2')
    '4'
    >>> _compute_section_path('第一条')
    ''
    """
    if not number:
        return ''
    parts = number.split('.')
    if len(parts) < 2:
        return ''
    # Rebuild hierarchical prefixes: 4.2.3 → ['4', '4.2'] → '4/4.2'
    prefixes = ['.'.join(parts[:i + 1]) for i in range(len(parts) - 1)]
    return '/'.join(prefixes)


def is_clause_start(line: str) -> bool:
    """判断一行是否为新条款的开始"""
    line = line.strip()
    if not line:
        return False
    for pat in _CLAUSE_PATTERNS:
        if pat.match(line):
            return True
    return False


def _parse_clause_start(line: str) -> dict | None:
    """Try to parse *line* as a new clause.  Returns ``{number, title,
    section_path, content}`` or ``None`` when the line is not a clause header.

    The extracted *title* is capped at the first sentence boundary (。！？)
    so that multi-sentence paragraphs aren't mistaken for a clause heading.
    """
    for pat in _CLAUSE_PATTERNS:
        m = pat.match(line.strip())
        if m:
            number = m.group(1)
            raw_title = (m.group(2) or '').strip()
            # Only keep the first sentence as the title — the rest is body content.
            title = re.split(r'[。！？]', raw_title, maxsplit=1)[0].strip()
            # If the "title" is unreasonably long it's not a real heading → discard
            if len(title) > 150:
                title = ''
            return {
                "number": number,
                "title": title,
                "section_path": _compute_section_path(number),
                "content": line.strip(),
            }
    return None


def split_clauses(paragraphs: List[str]) -> List[Dict[str, Any]]:
    """将段落列表按条款切分，产出含 ``number / title / section_path / content`` 的字典。"""
    clauses: List[Dict[str, Any]] = []
    current: dict | None = None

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
                current = {"number": "", "title": "", "section_path": "", "content": para}

    if current:
        clauses.append(current)

    return clauses


def process_page_blocks(blocks: List[Dict[str, Any]], page_number: int) -> List[Dict[str, Any]]:
    """处理一页 OCR 结果，返回条款列表"""
    paragraphs = merge_paragraphs(blocks)
    paragraphs = [normalize_ocr_text(p) for p in paragraphs]
    clauses = split_clauses(paragraphs)
    for c in clauses:
        c["page_number"] = page_number
    return clauses


def _make_table_markdown(fig: Dict[str, Any]) -> str | None:
    """Convert a table-type layout region to a Markdown table block."""
    content = fig.get("content", "")
    if not content:
        return None
    md = html_table_to_markdown(content)
    if md:
        return f"\n\n{md}\n\n"
    return None


def _make_equation_markdown(fig: Dict[str, Any]) -> str | None:
    """Convert an equation-type layout region to a Markdown LaTeX block."""
    content = fig.get("content", "")
    if not content:
        return None
    return f"\n\n$$ {content.strip()} $$\n\n"


def interleave_figures(
    paragraphs: List[str],
    figure_regions: List[Dict[str, Any]],
    page_figure_ids: Dict[int, int],
    paragraph_yranges: List[Tuple[float, float]] = None
) -> List[str]:
    """Insert figure/table/equation Markdown into paragraph list at correct y-position.

    - Figures:  `` ![caption](figure://db_id) ``
    - Tables:   converted to GFM Markdown table
    - Equations: `` $$ equation $$ ``

    Args:
        paragraphs: merged text paragraphs from merge_paragraphs()
        figure_regions: list of layout dicts from analyze_layout(), each has {type, bbox, content, caption}
        page_figure_ids: mapping from layout-region index → DB figure.id (only for figure type)
        paragraph_yranges: list of (y_min, y_max) for each paragraph, for accurate positioning.

    Returns:
        list of paragraphs with Markdown references inserted between text paragraphs
    """
    if not figure_regions:
        return paragraphs

    sorted_regions = sorted(
        enumerate(figure_regions),
        key=lambda x: (x[1]["bbox"][1] + x[1]["bbox"][3]) / 2
    )

    result = list(paragraphs)
    inserts: List[Tuple[float, str]] = []

    for idx, region in sorted_regions:
        fig_y = (region["bbox"][1] + region["bbox"][3]) / 2
        rtype = region.get("type", "")

        if rtype == "table":
            md = _make_table_markdown(region)
            if md:
                inserts.append((fig_y, md))

        elif rtype == "equation":
            md = _make_equation_markdown(region)
            if md:
                inserts.append((fig_y, md))

        else:
            # figure (or other visual type) → image reference only
            db_id = page_figure_ids.get(idx)
            if db_id is None:
                continue
            caption = region.get("caption", "")
            inserts.append((fig_y, f"\n![{caption}](figure://{db_id})\n"))

    inserts.sort(key=lambda x: x[0], reverse=True)

    for fig_y, md_block in inserts:
        if paragraph_yranges:
            pos = len(result)
            for i, (_, y_max) in enumerate(paragraph_yranges):
                if fig_y >= y_max:
                    pos = i + 1
                else:
                    break
            pos = max(0, min(pos, len(result)))
        else:
            total_height = 1000
            para_y_step = total_height / (len(result) + 1) if result else total_height
            pos = int(fig_y / para_y_step) if para_y_step > 0 else 0
            pos = max(0, min(pos, len(result)))
        result.insert(pos, md_block)

    return result


def assemble_markdown(paragraphs_or_text: Union[List[str], str]) -> str:
    """Join a list of paragraphs into a single Markdown document string.

    Also accepts a single string (passthrough).
    """
    if isinstance(paragraphs_or_text, str):
        return paragraphs_or_text
    return "\n\n".join(p for p in paragraphs_or_text if p and p.strip())


def process_page_blocks_markdown(
    blocks: List[Dict[str, Any]],
    figure_regions: List[Dict[str, Any]],
    page_figure_ids: Dict[int, int],
    page_number: int
) -> List[Dict[str, Any]]:
    """Process one page: merge text, interleave figures, split clauses.

    Each clause's 'content' field contains Markdown with figure:// references.
    Falls back to plain text processing if figure data is empty.
    """
    paragraphs_with_ys = merge_paragraphs_with_positions(blocks)
    paragraphs = [normalize_ocr_text(p) for p, _, _ in paragraphs_with_ys]
    yranges = [(ymin, ymax) for _, ymin, ymax in paragraphs_with_ys]

    if figure_regions and page_figure_ids:
        paragraphs = interleave_figures(paragraphs, figure_regions, page_figure_ids, yranges)
    clauses = split_clauses(paragraphs)
    for c in clauses:
        c["page_number"] = page_number
    return clauses
