"""Query intent classification for surveying standards knowledge base.

Classifies search queries into four types:
- CODE_QUERY: pure standard code lookup
- CLAUSE_QUERY: pure clause number lookup
- FILTERED_SEARCH: standard code + concept text
- CONCEPT_SEARCH: free-form concept/requirement search
"""

import re
from enum import Enum
from dataclasses import dataclass
from typing import Optional


class IntentType(Enum):
    CODE_QUERY = "code_query"
    CLAUSE_QUERY = "clause_query"
    FILTERED_SEARCH = "filtered_search"
    CONCEPT_SEARCH = "concept_search"


@dataclass
class Intent:
    type: IntentType
    standard_code: Optional[str] = None
    clause_number: Optional[str] = None
    raw_query: str = ""


# Standard codes: GB/T 7929-2017, GB 50026-2020, CH/T 2008-2005, CJJ 8-2011, etc.
_FULL_CODE_RE = re.compile(
    r'^(GB|CH|CJJ|JGJ|DL|SL|TB)(?:/\w+)?\s*(\d+(?:\.\d+)?)(?:[-–—](\d{4}))?$',
    re.IGNORECASE
)

# Embedded standard code (anywhere in query)
_EMBEDDED_CODE_RE = re.compile(
    r'(GB|CH|CJJ|JGJ|DL|SL|TB)(?:/\w+)?\s*(\d+(?:\.\d+)?)(?:[-–—](\d{4}))?',
    re.IGNORECASE
)

# Dotted clause numbers: 4.2.3, 5.1, A.1
_DOTTED_CLAUSE_RE = re.compile(r'^(\d+\.\d+(?:\.\d+)?)$')

# Chinese clause numbers: 第一条, 第十二条, 第一百零八条
_CHINESE_CLAUSE_RE = re.compile(r'^第[一二三四五六七八九十百千\d零〇]+条$')


def classify(query: str) -> Intent:
    """Classify a search query into an Intent type."""
    raw = query.strip()
    intent = Intent(type=IntentType.CONCEPT_SEARCH, raw_query=raw)

    if not raw:
        return intent

    m = _FULL_CODE_RE.match(raw)
    if m:
        intent.type = IntentType.CODE_QUERY
        intent.standard_code = m.group(0)
        return intent

    if _DOTTED_CLAUSE_RE.match(raw):
        intent.type = IntentType.CLAUSE_QUERY
        intent.clause_number = raw
        return intent

    if _CHINESE_CLAUSE_RE.match(raw):
        intent.type = IntentType.CLAUSE_QUERY
        intent.clause_number = raw
        return intent

    m = _EMBEDDED_CODE_RE.search(raw)
    if m:
        intent.type = IntentType.FILTERED_SEARCH
        intent.standard_code = m.group(0)
        return intent

    return intent


def extract_search_text(query: str, standard_code: Optional[str] = None) -> str:
    """Strip the standard code portion from a FILTERED_SEARCH query."""
    if not standard_code:
        return query
    remaining = query.replace(standard_code, '').strip()
    return remaining
