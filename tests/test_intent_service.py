"""Tests for intent_service.py — query intent classification."""

import pytest
from app.services.intent_service import classify, extract_search_text, IntentType, Intent


# ── CODE_QUERY tests ──

def test_classify_code_query_gb():
    """Pure standard code → CODE_QUERY."""
    intent = classify("GB/T 7929-2017")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "GB/T 7929-2017"


def test_classify_code_query_ch():
    intent = classify("CH/T 2008-2005")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "CH/T 2008-2005"


def test_classify_code_query_no_slash():
    intent = classify("GB 50026-2020")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "GB 50026-2020"


def test_classify_code_query_lowercase():
    """Lowercase standard code → CODE_QUERY (case-insensitive)."""
    intent = classify("gb/t 7929-2017")
    assert intent.type == IntentType.CODE_QUERY
    assert intent.standard_code == "gb/t 7929-2017"


# ── CLAUSE_QUERY tests ──

def test_classify_clause_query_dotted():
    intent = classify("4.2.3")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "4.2.3"


def test_classify_clause_query_chinese():
    intent = classify("第一条")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "第一条"


def test_classify_clause_query_compound():
    intent = classify("第十二条")
    assert intent.type == IntentType.CLAUSE_QUERY
    assert intent.clause_number == "第十二条"


def test_classify_clause_query_with_zero():
    """Chinese clause numbers containing zero → CLAUSE_QUERY."""
    for clause in ["第一百零八条", "第二百零五条", "第一千零一条"]:
        intent = classify(clause)
        assert intent.type == IntentType.CLAUSE_QUERY, f"Failed for {clause}"
        assert intent.clause_number == clause


# ── FILTERED_SEARCH tests ──

def test_classify_filtered_search():
    intent = classify("GB/T 7929 高程精度")
    assert intent.type == IntentType.FILTERED_SEARCH


def test_classify_filtered_search_dashed_code():
    intent = classify("GB/T 7929-2017 高程精度要求")
    assert intent.type == IntentType.FILTERED_SEARCH


def test_classify_filtered_search_parenthesized():
    """Code in parentheses → FILTERED_SEARCH."""
    intent = classify("高程精度（GB/T 7929）")
    assert intent.type == IntentType.FILTERED_SEARCH


# ── CONCEPT_SEARCH tests ──

def test_classify_concept_search():
    intent = classify("高程精度要求")
    assert intent.type == IntentType.CONCEPT_SEARCH
    assert intent.standard_code is None
    assert intent.clause_number is None


def test_classify_concept_search_mixed_text():
    intent = classify("1:500地形图精度要求")
    assert intent.type == IntentType.CONCEPT_SEARCH


def test_classify_empty_query():
    intent = classify("")
    assert intent.type == IntentType.CONCEPT_SEARCH


def test_classify_whitespace_only():
    """Whitespace-only → CONCEPT_SEARCH."""
    intent = classify("   ")
    assert intent.type == IntentType.CONCEPT_SEARCH


# ── extract_search_text tests ──

def test_extract_search_text_strips_code():
    result = extract_search_text("GB/T 7929 高程精度", "GB/T 7929")
    assert result == "高程精度"


def test_extract_search_text_no_code():
    """No standard_code → returns query unchanged."""
    result = extract_search_text("高程精度要求")
    assert result == "高程精度要求"


def test_extract_search_text_strips_dashed_code():
    result = extract_search_text("GB/T 7929-2017 高程精度要求", "GB/T 7929-2017")
    assert result == "高程精度要求"


def test_extract_search_text_handles_multiple_spaces():
    """Whitespace around removed code is stripped."""
    result = extract_search_text("CJJ 8-2011   管线测量要求", "CJJ 8-2011")
    assert result == "管线测量要求"
