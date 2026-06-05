import json
import logging
from pathlib import Path
from typing import Optional

from app import config

logger = logging.getLogger(__name__)

DOC_TYPE_SECTION_MAP = {
    "通知": "通知",
    "报告": "报告",
    "请示": "请示",
    "函": "函",
    "纪要": "纪要",
    # 批复/意见等要点合并到了"其他常用文种要点"中
    "批复": "其他常用文种要点",
    "意见": "其他常用文种要点",
    "议案": "其他常用文种要点",
    "总结": "其他常用文种要点",
    "汇报": "其他常用文种要点",
}

FANWEN_STYLE_CATEGORY_MAP = {
    "报告": "调研报告",
    "汇报稿": "调研报告",
    "议案": "调研报告",
    "讲话稿": "讲话稿",
    "致辞": "讲话稿",
    "发言稿": "讲话稿",
    "通知": "通用理论文章",
    "请示": "通用理论文章",
    "函": "通用理论文章",
    "纪要": "通用理论文章",
    "批复": "通用理论文章",
    "意见": "通用理论文章",
    "总结": "通用理论文章",
    "汇报": "通用理论文章",
}


class NoteLoader:
    def __init__(self, notes_dir: Optional[Path] = None):
        if notes_dir is None:
            notes_dir = config.DATA_DIR / "writing-notes"
        self.notes_dir = notes_dir
        self._data: Optional[dict] = None

    def _load(self) -> dict:
        if self._data is None:
            path = self.notes_dir / "范文写作技巧.json"
            if not path.exists():
                logger.warning("Note file not found: %s", path)
                self._data = {}
            else:
                self._data = json.loads(path.read_text(encoding="utf-8"))
        return self._data

    def load_doc_type_section(self, doc_type: str) -> str:
        """Extract sub-section for a specific doc type from '常用文种写作要求速查'."""
        data = self._load()
        parent = data.get("常用文种写作要求速查", {})
        key = DOC_TYPE_SECTION_MAP.get(doc_type)
        if not key:
            return ""
        return parent.get(key, "")

    def load_note(self, note_name: str) -> str:
        """Load a section from the note file by name (legacy compat)."""
        section_map = {
            "format": "格式规范笔记",
            "language": "公文用语速查笔记",
            "errors": "常见错误笔记",
        }
        section = section_map.get(note_name)
        if not section:
            return ""
        return self._load().get(section, "")

    def load_notes_for_options(self, doc_type: str, options: dict) -> dict:
        result = {}
        doc_type_section = self.load_doc_type_section(doc_type)
        if doc_type_section:
            result["doc_type"] = doc_type_section
        if options.get("check_format"):
            result["format"] = self._load().get("格式规范笔记", "")
        if options.get("check_language"):
            result["language"] = self._load().get("公文用语速查笔记", "")
        if options.get("check_errors"):
            result["errors"] = self._load().get("常见错误笔记", "")
        fanwen_style = self.load_fanwen_style_section(doc_type)
        if fanwen_style:
            result["fanwen_style"] = fanwen_style
        return result

    def load_fanwen_style_section(self, doc_type: str) -> str:
        category = FANWEN_STYLE_CATEGORY_MAP.get(doc_type)
        if not category:
            return ""
        return self._load().get(category, "")
