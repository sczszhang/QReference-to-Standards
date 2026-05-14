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


