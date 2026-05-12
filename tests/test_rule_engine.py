"""Tests for rule_engine.py — all phases."""
import pytest


class TestNormalize:
    def test_fullwidth_digits_to_halfwidth(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("１２３") == "123"

    def test_fullwidth_colon_between_digits(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("1：500") == "1:500"

    def test_fullwidth_dot_between_digits(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("4．2") == "4.2"

    def test_fullwidth_percent(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("５０％") == "50%"

    def test_whitespace_normalization(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("测试　　规范") == "测试 规范"

    def test_prefix_removal(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("本规范 适用于所有测绘项目") == "适用于所有测绘项目"

    def test_note_prefix_removal(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("注：本条适用于山区") == "本条适用于山区"

    def test_empty_text(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("") == ""

    def test_nfkc_normalization(self):
        from app.services.rule_engine import normalize_text
        result = normalize_text("测试K")
        assert "K" in result


class TestSegmentParagraphs:
    def test_single_line(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [LineInfo("单行文本", y=10)]
        result = segment_paragraphs(lines)
        assert result == ["单行文本"]

    def test_two_lines_same_paragraph(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一行文本", y=10),
            LineInfo("第二行文本", y=25),
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 1
        assert "第一行文本" in result[0]
        assert "第二行文本" in result[0]

    def test_two_lines_different_paragraphs(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一段", y=10),
            LineInfo("第二段", y=100),
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 2

    def test_sentence_end_break(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一句。", y=10),
            LineInfo("第二句", y=25),
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 2

    def test_empty_line_break(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一段", y=10),
            LineInfo("", y=20),
            LineInfo("第二段", y=30),
        ]
        result = segment_paragraphs(lines)
        assert len(result) == 2

    def test_empty_lines_list(self):
        from app.services.rule_engine import segment_paragraphs
        assert segment_paragraphs([]) == []

    def test_lines_from_ocr_blocks(self):
        from app.services.rule_engine import lines_from_ocr_blocks
        blocks = [
            {"text": "第二行", "bbox": [0, 20, 100, 40], "confidence": 0.9},
            {"text": "第一行", "bbox": [0, 0, 100, 20], "confidence": 0.9},
        ]
        lines = lines_from_ocr_blocks(blocks)
        assert len(lines) == 2
        assert lines[0].text == "第一行"
        assert lines[1].text == "第二行"

    def test_lines_from_ocr_blocks_empty(self):
        from app.services.rule_engine import lines_from_ocr_blocks
        assert lines_from_ocr_blocks([]) == []


class TestSplitClauses:
    def test_hierarchical_clause(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["4.2.3 高程精度", "本条适用于1:500地形图"])
        assert len(result) == 1
        assert result[0]["clause_number"] == "4.2.3"
        assert result[0]["clause_title"] == "高程精度"

    def test_chinese_clause(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["第一条 总则", "本规范适用于测绘"])
        assert len(result) == 1
        assert result[0]["clause_number"] == "第一条"

    def test_meta_section(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["前言", "本规范按照GB/T 1.1编写"])
        assert len(result) == 1
        assert result[0]["clause_type"] == "meta"

    def test_appendix(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["附录A 高程控制测量", "A.1 一般规定"])
        assert len(result) == 2
        assert result[0]["clause_type"] == "appendix"

    def test_multiple_clauses(self):
        from app.services.rule_engine import split_clauses
        paragraphs = [
            "第一条 总则",
            "本规范适用于所有测绘项目",
            "第二条 引用标准",
            "引用GB/T 12345标准",
        ]
        result = split_clauses(paragraphs)
        assert len(result) == 2
        assert result[0]["clause_number"] == "第一条"
        assert result[1]["clause_number"] == "第二条"

    def test_unnumbered_paragraph_attached(self):
        from app.services.rule_engine import split_clauses
        paragraphs = [
            "4.2.3 高程精度",
            "高程控制网应按下列要求布设：",
            "1）一等水准测量；",
            "2）二等水准测量。",
        ]
        result = split_clauses(paragraphs)
        assert len(result) == 1
        assert "高程控制网" in result[0]["content"]

    def test_empty_list(self):
        from app.services.rule_engine import split_clauses
        assert split_clauses([]) == []


class TestExtractFields:
    def test_mandatory_type_gb(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "GB 50026-2020", 5)
        assert result["mandatory_type"] == "mandatory"
        assert result["standard_code"] == "GB 50026-2020"

    def test_mandatory_type_gbt(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "GB/T 7929-2017", 5)
        assert result["mandatory_type"] == "recommended"

    def test_mandatory_type_none(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "", 5)
        assert result["mandatory_type"] is None

    def test_keywords_extracted(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "高程精度要求", "section_path": "4"}
        result = extract_fields(clause, "GB/T 12345-2023", 5, chapter_title="4 精度要求")
        assert result["chapter_title"] == "4 精度要求"
        assert "高程" in result["keywords"] or "精度" in result["keywords"]
