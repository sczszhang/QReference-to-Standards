"""Tests for app.services.note_loader."""

import json
import pytest

from app.services.note_loader import NoteLoader


@pytest.fixture
def note_loader(tmp_path):
    """Create a NoteLoader backed by a temp dir with a JSON note file."""
    notes_dir = tmp_path / "writing-notes"
    notes_dir.mkdir()

    data = {
        "格式规范笔记": "格式规范内容",
        "公文用语速查笔记": "用语速查内容",
        "常见错误笔记": "常见错误内容",
        "常用文种写作要求速查": {
            "通知": "### 一、通知写作要求\n\n#### （一）适用范围\n\n通知适用于发布、传达要求。\n\n#### （二）常见分类\n\n| 类别 | 用途 |\n|------|------|\n| 指示性通知 | 向下级机关布置工作 |",
            "报告": "### 二、报告写作要求\n\n#### （一）适用范围\n\n报告适用于向上级机关汇报工作。\n\n#### （二）常见分类\n\n| 类别 | 用途 |\n|------|------|\n| 工作报告 | 汇报一定时期内的工作进展情况 |",
            "请示": "### 三、请示写作要求\n\n#### （一）适用范围\n\n请示适用于向上级机关请求指示、批准。",
        },
    }
    (notes_dir / "范文写作技巧.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return NoteLoader(notes_dir=notes_dir)


class TestLoadDocTypeSection:
    def test_load_通知_section(self, note_loader):
        section = note_loader.load_doc_type_section("通知")
        assert "一、通知写作要求" in section
        assert "适用范围" in section
        assert "指示性通知" in section
        assert "二、报告" not in section

    def test_load_报告_section(self, note_loader):
        section = note_loader.load_doc_type_section("报告")
        assert "二、报告写作要求" in section
        assert "向上级机关汇报工作" in section
        assert "工作报告" in section
        assert "一、通知" not in section

    def test_unknown_doc_type_returns_empty(self, note_loader):
        assert note_loader.load_doc_type_section("通报") == ""


class TestLoadNote:
    def test_load_format_note(self, note_loader):
        assert note_loader.load_note("format") == "格式规范内容"

    def test_load_language_note(self, note_loader):
        assert note_loader.load_note("language") == "用语速查内容"

    def test_load_errors_note(self, note_loader):
        assert note_loader.load_note("errors") == "常见错误内容"

    def test_load_note_not_found_returns_empty(self, note_loader):
        assert note_loader.load_note("nonexistent") == ""


class TestLoadNotesForOptions:
    def test_all_options_enabled(self, note_loader):
        result = note_loader.load_notes_for_options("通知", {
            "check_format": True,
            "check_language": True,
            "check_errors": True,
        })
        assert "doc_type" in result
        assert "一、通知写作要求" in result["doc_type"]
        assert result["format"] == "格式规范内容"
        assert result["language"] == "用语速查内容"
        assert result["errors"] == "常见错误内容"

    def test_partial_options(self, note_loader):
        result = note_loader.load_notes_for_options("报告", {
            "check_format": True,
            "check_language": False,
            "check_errors": True,
        })
        assert "doc_type" in result
        assert "二、报告写作要求" in result["doc_type"]
        assert result["format"] == "格式规范内容"
        assert "language" not in result
        assert result["errors"] == "常见错误内容"

    def test_no_options_returns_only_doc_type(self, note_loader):
        result = note_loader.load_notes_for_options("请示", {
            "check_format": False,
            "check_language": False,
            "check_errors": False,
        })
        assert list(result.keys()) == ["doc_type"]
        assert "三、请示写作要求" in result["doc_type"]
