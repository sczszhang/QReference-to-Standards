"""Tests for term_library.py"""
import json
import pytest


@pytest.fixture
def sample_library(tmp_path):
    """Create a temporary term library for testing."""
    data = {
        "version": "1.0",
        "updated": "2026-05-12",
        "terms": [
            {"term": "伸缩尺", "wrong_forms": ["仲缩尺", "申缩尺"], "category": "工具"},
            {"term": "大地水准面", "wrong_forms": [], "category": "基础"},
            {"term": "全站仪", "wrong_forms": ["全站议"], "category": "仪器"},
        ]
    }
    path = tmp_path / "term_library.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return str(path)


class TestTermLibrary:
    def test_load_library(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert "伸缩尺" in lib.all_terms
        assert "大地水准面" in lib.all_terms
        assert lib.version == "1.0"

    def test_load_missing_file(self):
        from app.services.term_library import TermLibrary
        with pytest.raises(FileNotFoundError):
            TermLibrary("/nonexistent/path.json")

    def test_correct_ocr_wrong_form(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("使用仲缩尺测量") == "使用伸缩尺测量"
        assert lib.correct_ocr("申缩尺精度") == "伸缩尺精度"

    def test_correct_ocr_no_change(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("正常文本") == "正常文本"

    def test_correct_ocr_empty(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("") == ""

    def test_detect_terms(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        terms = lib.detect_terms("大地水准面和伸缩尺的测量")
        assert "大地水准面" in terms
        assert "伸缩尺" in terms

    def test_detect_terms_empty(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.detect_terms("无术语") == []

    def test_term_categories(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        cats = lib.term_categories()
        assert "工具" in cats
        assert "伸缩尺" in cats["工具"]
