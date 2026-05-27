import logging
import re
from pathlib import Path
from typing import Optional

from app import config

logger = logging.getLogger(__name__)

NOTE_FILES = {
    "format": "格式规范笔记.md",
    "language": "用语速查.md",
    "errors": "常见错误.md",
}

DOC_TYPE_NOTE = "文种要求.md"

DOC_TYPE_SECTION_MAP = {
    "通知": "一、通知",
    "报告": "二、报告",
    "请示": "三、请示",
    "函": "四、函",
    "纪要": "五、纪要",
    "批复": "六、批复",
    "意见": "七、意见",
}


class NoteLoader:
    def __init__(self, notes_dir: Optional[Path] = None):
        if notes_dir is None:
            notes_dir = config.DATA_DIR / "writing-notes"
        self.notes_dir = notes_dir

    def _read_file(self, filename: str) -> str:
        path = self.notes_dir / filename
        if not path.exists():
            logger.warning("Note file not found: %s", path)
            return ""
        return path.read_text(encoding="utf-8")

    def load_doc_type_section(self, doc_type: str) -> str:
        """Extract section for a specific doc type from 文种要求.md."""
        content = self._read_file(DOC_TYPE_NOTE)
        if not content:
            return ""
        marker = DOC_TYPE_SECTION_MAP.get(doc_type)
        if not marker:
            return ""
        pattern = rf"###\s*{re.escape(marker)}.*?[\n\r]"
        match = re.search(pattern, content)
        if not match:
            return ""
        start = match.start()
        next_section = re.search(r"\n###\s", content[start + 1:])
        if next_section:
            end = start + 1 + next_section.start()
        else:
            end = len(content)
        return content[start:end].strip()

    def load_note(self, note_name: str) -> str:
        filename = NOTE_FILES.get(note_name)
        if not filename:
            return ""
        return self._read_file(filename)

    def load_notes_for_options(self, doc_type: str, options: dict) -> dict:
        result = {}
        doc_type_section = self.load_doc_type_section(doc_type)
        if doc_type_section:
            result["doc_type"] = doc_type_section
        if options.get("check_format"):
            result["format"] = self.load_note("format")
        if options.get("check_language"):
            result["language"] = self.load_note("language")
        if options.get("check_errors"):
            result["errors"] = self.load_note("errors")
        return result
