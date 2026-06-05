import logging
import re
from typing import List, Optional

logger = logging.getLogger(__name__)

# 匹配 Markdown 标题: # ## ### ####
_HEADING_RE = re.compile(r'^(#{1,4})\s+(.+)$', re.MULTILINE)

# 匹配页码注释: <!-- page=1 -->
_PAGE_MARKER_RE = re.compile(r'<!--\s*page=(\d+)\s*-->')

# 匹配条款编号: 1, 1.1, 5.3.2, A.1, A.1.1 等
_CLAUSE_NUMBER_RE = re.compile(
    r'^([A-Z]?\d+(?:\.\d+)*)'
    r'(?:\s+|$)'
)

# 最小内容长度（少于此长度的章节视为噪声）
_MIN_CONTENT_LENGTH = 20


def _extract_page_markers(content_md: str) -> List[tuple]:
    """Extract page markers as list of (position, page_number)."""
    markers = []
    for match in _PAGE_MARKER_RE.finditer(content_md):
        markers.append((match.start(), int(match.group(1))))
    return markers


def _find_headings(content_md: str) -> List[tuple]:
    """Find all headings as list of (start_pos, end_pos, level, text).
    Level: 1=#, 2=##, 3=###, 4=####
    """
    headings = []
    for match in _HEADING_RE.finditer(content_md):
        hashes = match.group(1)
        text = match.group(2).strip()
        level = len(hashes)
        headings.append((match.start(), match.end(), level, text))
    return headings


def _infer_page_number(segment_start: int, markers: List[tuple]) -> Optional[int]:
    """Infer page number for a segment by finding the nearest preceding page marker."""
    page = None
    for pos, num in markers:
        if pos <= segment_start:
            page = num
        else:
            break
    return page


def _extract_clause_number(heading_text: str) -> tuple:
    """Extract clause number and clean title from heading text.

    Returns (clause_number, title_without_number).
    Examples:
        "5.3.2 平面控制" -> ("5.3.2", "平面控制")
        "A.1 术语" -> ("A.1", "术语")
        "前言" -> (None, "前言")
    """
    match = _CLAUSE_NUMBER_RE.match(heading_text)
    if match:
        number = match.group(1)
        title = heading_text[match.end():].strip()
        # If title is empty after stripping number, use the whole text as title
        if not title:
            title = heading_text
        return number, title
    return None, heading_text


def _build_hierarchy(segments: List[dict]) -> List[dict]:
    """Build section_path and chapter_title for each segment.

    chapter_title = the nearest parent heading text (from a higher-level heading).
    section_path = hierarchical path of clause numbers.
    """
    # Stack of (level, clause_number, title) for active parent headings
    stack = []

    for seg in segments:
        level = seg['heading_level']
        number = seg.get('clause_number') or ''
        title = seg.get('clause_title') or seg.get('title', '')

        # Pop stack until we find a parent with lower level
        while stack and stack[-1][0] >= level:
            stack.pop()

        # Set chapter_title from nearest parent
        if stack:
            seg['chapter_title'] = stack[-1][2]  # parent's title
        else:
            seg['chapter_title'] = ''

        # Build section_path from stack
        path_parts = [s[1] for s in stack if s[1]] + ([number] if number else [])
        seg['section_path'] = '/'.join(path_parts) if path_parts else ''

        # Push current to stack
        stack.append((level, number, title))

    return segments


def split_by_headings(content_md: str, min_content_length: int = _MIN_CONTENT_LENGTH) -> List[dict]:
    """Split content_md by Markdown headings into clause segments.

    Each segment is a dict with keys:
        - clause_number: str | None  (e.g. "5.3.2")
        - clause_title: str           (title without number)
        - title: str                  (full heading text)
        - content: str                (body text under this heading)
        - page_number: int | None
        - heading_level: int          (1-4)
        - section_path: str
        - chapter_title: str

    Page numbers are inferred from <!-- page=N --> markers.
    """
    if not content_md or not content_md.strip():
        return []

    markers = _extract_page_markers(content_md)
    headings = _find_headings(content_md)

    if not headings:
        # No headings: treat entire document as a single clause
        page = _infer_page_number(0, markers)
        return [{
            'clause_number': None,
            'clause_title': '',
            'title': '',
            'content': content_md.strip(),
            'page_number': page,
            'heading_level': 0,
            'section_path': '',
            'chapter_title': '',
        }]

    segments = []
    for i, (start, end, level, heading_text) in enumerate(headings):
        # Content runs from end of this heading to start of next heading (or EOF)
        content_start = end
        if i + 1 < len(headings):
            content_end = headings[i + 1][0]
        else:
            content_end = len(content_md)

        content = content_md[content_start:content_end].strip()

        # Skip empty segments
        if len(content) < min_content_length:
            continue

        clause_number, clause_title = _extract_clause_number(heading_text)
        page = _infer_page_number(start, markers)

        segments.append({
            'clause_number': clause_number,
            'clause_title': clause_title,
            'title': heading_text,
            'content': content,
            'page_number': page,
            'heading_level': level,
            'section_path': '',
            'chapter_title': '',
        })

    if not segments:
        # All segments were too short; fall back to single segment
        page = _infer_page_number(0, markers)
        return [{
            'clause_number': None,
            'clause_title': '',
            'title': '',
            'content': content_md.strip(),
            'page_number': page,
            'heading_level': 0,
            'section_path': '',
            'chapter_title': '',
        }]

    segments = _build_hierarchy(segments)
    return segments
