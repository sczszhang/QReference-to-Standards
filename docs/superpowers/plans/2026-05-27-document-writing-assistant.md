# 公文写作助手 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在测绘规范知识库首页增加公文写作助手功能，支持粘贴文本（生成排版路线）和上传文字型 PDF（检查修改路线），基于预置笔记和 GB/T 9704 规范智能修改润色公文并导出 Word。

**Architecture:** 后端新增笔记章节提取器、PDF 文本提取器、Word 导出器、写作核心服务四个独立模块，通过 FastAPI 路由暴露；前端在首页增加入口卡片和内联展开界面。笔记保持 `data/writing-notes/*.md` 文件形式按需提取，规范检索复用现有 QMD DocumentIndexer。

**Tech Stack:** FastAPI + Pydantic + httpx + PyPDF2 + python-docx + pytest

---

## File Structure

### Backend (new files)

| File | Responsibility |
|------|---------------|
| `app/schemas/schemas.py` (modify) | Add WritingRequest, WritingResponse, ChangeItem, StandardRef, WritingOptions Pydantic models |
| `app/services/note_loader.py` | Load writing notes from `data/writing-notes/*.md`, extract doc-type-specific sections |
| `app/services/pdf_text_extractor.py` | Extract text from text-based PDFs using PyPDF2 |
| `app/services/word_exporter.py` | Generate `.docx` files with GB/T 9704 formatting (paste route) or with changes appendix (upload route) |
| `app/services/writing_assistant.py` | Core service: assemble prompt, call DeepSeek LLM, parse JSON response, retrieve standards via RAG |
| `app/routers/writing.py` | FastAPI routes: POST /api/writing/assist, GET /api/writing/{session_id}/download |
| `app/main.py` (modify) | Register writing router |
| `requirements.txt` (modify) | Add `python-docx`, `PyPDF2` |

### Frontend (modify existing)

| File | Responsibility |
|------|---------------|
| `app/static/index.html` | Add writing assistant entry card below search section |
| `app/static/js/app.js` | Add API.writingAssist method, initWritingAssistant function, result rendering |
| `app/static/css/style.css` | Add writing assistant component styles |

### Tests (new files)

| File | Tests |
|------|-------|
| `tests/test_note_loader.py` | Note loading and section extraction |
| `tests/test_pdf_text_extractor.py` | PDF text extraction |
| `tests/test_word_exporter.py` | Word document generation |
| `tests/test_writing_assistant.py` | Prompt assembly, LLM response parsing (mocked) |
| `tests/test_writing_api.py` | API endpoint integration tests |

---

## Task 1: Schema Definitions

**Files:**
- Modify: `app/schemas/schemas.py`
- Test: `tests/test_schemas.py` (new)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schemas.py`:

```python
import pytest
from app.schemas.schemas import (
    WritingRequest, WritingResponse, ChangeItem,
    StandardRef, WritingOptions
)


class TestWritingRequest:
    def test_valid_paste_request(self):
        req = WritingRequest(
            doc_type="通知",
            input_method="paste",
            input_text="各科室请尽快完成工作。",
            options=WritingOptions(check_format=True, check_language=True, check_errors=True)
        )
        assert req.doc_type == "通知"
        assert req.input_method == "paste"
        assert req.input_text == "各科室请尽快完成工作。"

    def test_valid_upload_request(self):
        req = WritingRequest(
            doc_type="请示",
            input_method="upload",
            options=WritingOptions(check_format=True)
        )
        assert req.input_method == "upload"
        assert req.input_text is None

    def test_invalid_doc_type(self):
        with pytest.raises(ValueError):
            WritingRequest(doc_type="", input_method="paste", input_text="test")

    def test_paste_requires_input_text(self):
        with pytest.raises(ValueError):
            WritingRequest(doc_type="通知", input_method="paste")


class TestWritingResponse:
    def test_response_structure(self):
        resp = WritingResponse(
            session_id="test-uuid",
            doc_type="通知",
            input_method="paste",
            revised_text="修改后文本",
            changes=[
                ChangeItem(
                    type="language",
                    severity="warning",
                    original="请尽快完成",
                    revised="请按时完成",
                    reason="用语更规范",
                    source="用语速查笔记"
                )
            ],
            referenced_standards=[
                StandardRef(doc_code="GB/T 9704", clause_number="7.3.1", clause_title="通知格式", content="...")
            ],
            word_download_url="/api/writing/test-uuid/download"
        )
        assert len(resp.changes) == 1
        assert resp.changes[0].type == "language"


class TestChangeItem:
    def test_valid_severity_values(self):
        for sev in ["error", "warning", "suggestion"]:
            item = ChangeItem(
                type="format", severity=sev,
                original="a", revised="b", reason="r", source="s"
            )
            assert item.severity == sev

    def test_invalid_severity(self):
        with pytest.raises(ValueError):
            ChangeItem(type="format", severity="invalid", original="a", revised="b", reason="r", source="s")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_schemas.py -v
```

Expected: FAIL with `ImportError: cannot import name 'WritingRequest'`

- [ ] **Step 3: Add schema definitions**

Append to `app/schemas/schemas.py`:

```python
# ── Document Writing Assistant ──

class WritingOptions(BaseModel):
    check_format: bool = True
    check_language: bool = True
    check_errors: bool = True


class WritingRequest(BaseModel):
    doc_type: str = Field(..., min_length=1, max_length=50)
    input_method: str = Field(..., pattern=r"^(paste|upload)$")
    input_text: Optional[str] = Field(None, max_length=50000)
    options: WritingOptions = Field(default_factory=WritingOptions)

    @model_validator(mode="after")
    def validate_paste_has_text(self):
        if self.input_method == "paste" and not self.input_text:
            raise ValueError("input_text is required when input_method is 'paste'")
        return self


class ChangeItem(BaseModel):
    type: str = Field(..., pattern=r"^(format|language|error|structure)$")
    severity: str = Field(..., pattern=r"^(error|warning|suggestion)$")
    original: str
    revised: str
    reason: str
    source: str


class StandardRef(BaseModel):
    doc_code: str
    clause_number: str = ""
    clause_title: str = ""
    content: str = ""


class WritingResponse(BaseModel):
    session_id: str
    doc_type: str
    input_method: str
    revised_text: str
    changes: List[ChangeItem] = []
    referenced_standards: List[StandardRef] = []
    word_download_url: Optional[str] = None
```

Also add the import at the top of `app/schemas/schemas.py` if not already present:

```python
from pydantic import BaseModel, Field, model_validator
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_schemas.py -v
```

Expected: All 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add app/schemas/schemas.py tests/test_schemas.py
git commit -m "feat: add writing assistant Pydantic schemas"
```

---

## Task 2: Note Loader Service

**Files:**
- Create: `app/services/note_loader.py`
- Create: `tests/test_note_loader.py`
- Create test fixtures: `tests/fixtures/writing-notes/文种要求.md`

- [ ] **Step 1: Write the failing test**

Create `tests/fixtures/writing-notes/文种要求.md`:

```markdown
## 常用文种写作要求速查

### 一、通知写作要求

通知适用于发布、传达要求下级机关执行的事项。

#### 格式要点
- 标题：一般用完全式
- 正文结构：通知缘由→通知事项→执行要求

### 二、报告写作要求

报告适用于向上级机关汇报工作。

#### 格式要点
- 正文包括基本情况、成绩、经验

### 三、请示写作要求

请示适用于向上级机关请求指示、批准。

#### 格式要点
- 一文一事
```

Create `tests/test_note_loader.py`:

```python
import tempfile
from pathlib import Path

import pytest

from app.services.note_loader import NoteLoader


class TestNoteLoader:
    @pytest.fixture
    def loader(self, tmp_path):
        # Create test note files
        notes_dir = tmp_path / "writing-notes"
        notes_dir.mkdir()

        (notes_dir / "文种要求.md").write_text("""
## 常用文种写作要求速查

### 一、通知写作要求

通知适用于发布事项。

### 二、报告写作要求

报告适用于汇报工作。
""", encoding="utf-8")

        (notes_dir / "格式规范笔记.md").write_text("""
## 格式规范笔记

### 一、页面设置

A4纸，页边距标准。
""", encoding="utf-8")

        (notes_dir / "用语速查.md").write_text("""
## 公文用语速查

### 一、开端用语

为、为了、根据
""", encoding="utf-8")

        (notes_dir / "常见错误.md").write_text("""
## 常见错误笔记

### 一、标题错误

文种重复、介词连用
""", encoding="utf-8")

        return NoteLoader(notes_dir)

    def test_load_doc_type_section_notification(self, loader):
        section = loader.load_doc_type_section("通知")
        assert "通知写作要求" in section
        assert "报告写作要求" not in section

    def test_load_doc_type_section_report(self, loader):
        section = loader.load_doc_type_section("报告")
        assert "报告写作要求" in section
        assert "通知写作要求" not in section

    def test_load_doc_type_section_not_found(self, loader):
        section = loader.load_doc_type_section("不存在的文种")
        assert section == ""

    def test_load_note_by_name(self, loader):
        content = loader.load_note("格式规范笔记")
        assert "页面设置" in content

    def test_load_note_not_found(self, loader):
        content = loader.load_note("不存在的笔记")
        assert content == ""

    def test_load_all_notes_for_options(self, loader):
        notes = loader.load_notes_for_options(
            doc_type="通知",
            options={"check_format": True, "check_language": True, "check_errors": True}
        )
        assert "通知写作要求" in notes["doc_type"]
        assert "页面设置" in notes["format"]
        assert "开端用语" in notes["language"]
        assert "标题错误" in notes["errors"]

    def test_load_notes_with_partial_options(self, loader):
        notes = loader.load_notes_for_options(
            doc_type="请示",
            options={"check_format": True, "check_language": False, "check_errors": False}
        )
        assert "format" in notes
        assert "language" not in notes
        assert "errors" not in notes
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_note_loader.py -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.note_loader'`

- [ ] **Step 3: Implement note loader**

Create `app/services/note_loader.py`:

```python
import logging
import re
from pathlib import Path
from typing import Optional

from app import config

logger = logging.getLogger(__name__)

# Mapping of note names to filenames
NOTE_FILES = {
    "format": "格式规范笔记.md",
    "language": "用语速查.md",
    "errors": "常见错误.md",
}

DOC_TYPE_NOTE = "文种要求.md"

# Mapping of doc types to their section markers in 文种要求.md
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
    """Load writing notes from data/writing-notes/ directory."""

    def __init__(self, notes_dir: Optional[Path] = None):
        if notes_dir is None:
            notes_dir = config.DATA_DIR / "writing-notes"
        self.notes_dir = notes_dir

    def _read_file(self, filename: str) -> str:
        """Read a note file, return empty string if not found."""
        path = self.notes_dir / filename
        if not path.exists():
            logger.warning("Note file not found: %s", path)
            return ""
        return path.read_text(encoding="utf-8")

    def load_doc_type_section(self, doc_type: str) -> str:
        """Extract the section for a specific document type from 文种要求.md.

        Uses the section marker (e.g., "一、通知") to find the start,
        and the next "### " or end of file as the end boundary.
        """
        content = self._read_file(DOC_TYPE_NOTE)
        if not content:
            return ""

        marker = DOC_TYPE_SECTION_MAP.get(doc_type)
        if not marker:
            logger.warning("Unknown doc_type for section extraction: %s", doc_type)
            return ""

        # Find the section starting with the marker
        # Pattern: "### 一、通知写作要求" or similar
        pattern = rf"###\s*{re.escape(marker)}.*?[\n\r]"
        match = re.search(pattern, content)
        if not match:
            return ""

        start = match.start()
        # Find next "### " (next section) or end of file
        next_section = re.search(r"\n###\s", content[start + 1:])
        if next_section:
            end = start + 1 + next_section.start()
        else:
            end = len(content)

        return content[start:end].strip()

    def load_note(self, note_name: str) -> str:
        """Load a note by its logical name."""
        filename = NOTE_FILES.get(note_name)
        if not filename:
            logger.warning("Unknown note name: %s", note_name)
            return ""
        return self._read_file(filename)

    def load_notes_for_options(self, doc_type: str, options: dict) -> dict:
        """Load all relevant notes based on doc_type and check options.

        Returns a dict with keys: doc_type, format, language, errors
        (only includes keys where the corresponding option is True).
        """
        result = {}

        # Always load doc_type section if available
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
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_note_loader.py -v
```

Expected: All 7 tests PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/note_loader.py tests/test_note_loader.py
git commit -m "feat: add writing note loader service"
```

---

## Task 3: PDF Text Extractor

**Files:**
- Create: `app/services/pdf_text_extractor.py`
- Create: `tests/test_pdf_text_extractor.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_pdf_text_extractor.py`:

```python
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from app.services.pdf_text_extractor import extract_text_from_pdf


class TestPdfTextExtractor:
    def test_extract_text_success(self):
        mock_text = "这是公文正文内容。\n\n第二段内容。"
        with patch("app.services.pdf_text_extractor.PdfReader") as mock_reader:
            mock_page = MagicMock()
            mock_page.extract_text.return_value = mock_text
            mock_reader.return_value.pages = [mock_page]

            result = extract_text_from_pdf(Path("/fake/path.pdf"))
            assert "这是公文正文内容" in result
            assert "第二段内容" in result

    def test_extract_text_multiple_pages(self):
        with patch("app.services.pdf_text_extractor.PdfReader") as mock_reader:
            page1 = MagicMock()
            page1.extract_text.return_value = "第一页内容"
            page2 = MagicMock()
            page2.extract_text.return_value = "第二页内容"
            mock_reader.return_value.pages = [page1, page2]

            result = extract_text_from_pdf(Path("/fake/path.pdf"))
            assert "第一页内容" in result
            assert "第二页内容" in result

    def test_extract_text_empty_page(self):
        with patch("app.services.pdf_text_extractor.PdfReader") as mock_reader:
            page1 = MagicMock()
            page1.extract_text.return_value = "有内容的页"
            page2 = MagicMock()
            page2.extract_text.return_value = None  # empty page
            mock_reader.return_value.pages = [page1, page2]

            result = extract_text_from_pdf(Path("/fake/path.pdf"))
            assert "有内容的页" in result

    def test_extract_text_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            extract_text_from_pdf(Path("/nonexistent/file.pdf"))

    def test_extract_text_scan_pdf(self):
        """PDF with no extractable text should raise ValueError."""
        with patch("app.services.pdf_text_extractor.PdfReader") as mock_reader:
            page = MagicMock()
            page.extract_text.return_value = None
            mock_reader.return_value.pages = [page]

            with pytest.raises(ValueError, match="无法提取文字"):
                extract_text_from_pdf(Path("/fake/scan.pdf"))

    def test_normalize_whitespace(self):
        """Excessive whitespace should be normalized."""
        with patch("app.services.pdf_text_extractor.PdfReader") as mock_reader:
            page = MagicMock()
            page.extract_text.return_value = "段落一\n\n\n\n段落二"
            mock_reader.return_value.pages = [page]

            result = extract_text_from_pdf(Path("/fake/path.pdf"))
            assert "段落一\n\n段落二" in result  # 4 newlines -> 2
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_pdf_text_extractor.py -v
```

Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement PDF text extractor**

Create `app/services/pdf_text_extractor.py`:

```python
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Extract text from a text-based PDF file.

    Args:
        pdf_path: Path to the PDF file.

    Returns:
        Extracted text with normalized whitespace.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If no text can be extracted (likely a scanned/image PDF).
    """
    from PyPDF2 import PdfReader

    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    reader = PdfReader(str(pdf_path))
    if not reader.pages:
        raise ValueError("PDF has no pages")

    texts = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            texts.append(text.strip())

    if not texts:
        raise ValueError(
            "无法提取文字内容。该 PDF 可能是扫描件（图片型），"
            "请使用文字型 PDF 或粘贴文本内容。"
        )

    # Join pages with double newline, normalize excessive whitespace
    full_text = "\n\n".join(texts)
    # Collapse 3+ consecutive newlines to 2
    import re
    full_text = re.sub(r"\n{3,}", "\n\n", full_text)
    # Collapse multiple spaces to single space (but preserve indentation)
    full_text = re.sub(r"[ ]{2,}", " ", full_text)

    return full_text.strip()
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_pdf_text_extractor.py -v
```

Expected: All 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/pdf_text_extractor.py tests/test_pdf_text_extractor.py
git commit -m "feat: add PDF text extractor service"
```

---

## Task 4: Word Exporter

**Files:**
- Create: `app/services/word_exporter.py`
- Create: `tests/test_word_exporter.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_word_exporter.py`:

```python
import tempfile
from pathlib import Path

import pytest

from app.services.word_exporter import export_document


class TestWordExporter:
    def test_export_paste_route_basic(self):
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
            output_path = Path(tmp.name)

        try:
            export_document(
                output_path=output_path,
                revised_text="关于工作的通知\n\n各科室：\n请按时完成。",
                input_method="paste",
                changes=[],
                doc_type="通知"
            )
            assert output_path.exists()
            assert output_path.stat().st_size > 0
        finally:
            output_path.unlink(missing_ok=True)

    def test_export_upload_route_with_changes(self):
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
            output_path = Path(tmp.name)

        try:
            export_document(
                output_path=output_path,
                revised_text="修改后的请示正文",
                input_method="upload",
                changes=[
                    {
                        "type": "format",
                        "severity": "error",
                        "original": "标题用宋体",
                        "revised": "标题用小标宋体",
                        "reason": "按 GB/T 9704 要求",
                        "source": "格式规范笔记"
                    }
                ],
                doc_type="请示"
            )
            assert output_path.exists()
            assert output_path.stat().st_size > 0
        finally:
            output_path.unlink(missing_ok=True)

    def test_export_empty_revised_text(self):
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
            output_path = Path(tmp.name)

        try:
            export_document(
                output_path=output_path,
                revised_text="",
                input_method="paste",
                changes=[],
                doc_type="通知"
            )
            assert output_path.exists()
        finally:
            output_path.unlink(missing_ok=True)
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_word_exporter.py -v
```

Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement Word exporter**

Create `app/services/word_exporter.py`:

```python
import logging
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)

# GB/T 9704 format constants
PAGE_WIDTH_MM = 210
PAGE_HEIGHT_MM = 297
TOP_MARGIN_CM = 3.7
BOTTOM_MARGIN_CM = 3.5
LEFT_MARGIN_CM = 2.8
RIGHT_MARGIN_CM = 2.6
LINE_SPACING_PT = 28
FONT_SIZE_PT = 16  #三号 ≈ 16pt
TITLE_FONT_SIZE_PT = 22  #二号 ≈ 22pt


def _cm_to_twips(cm: float) -> int:
    """Convert centimeters to twips (1 cm = 567 twips)."""
    return int(cm * 567)


def _pt_to_half_pt(pt: float) -> int:
    """Convert points to half-points."""
    return int(pt * 2)


def export_document(
    output_path: Path,
    revised_text: str,
    input_method: str,
    changes: List[dict],
    doc_type: str,
) -> Path:
    """Export revised document as a .docx file.

    Args:
        output_path: Where to save the .docx file.
        revised_text: The revised document text.
        input_method: "paste" or "upload".
        changes: List of change items (for upload route appendix).
        doc_type: Document type (通知, 报告, etc.).

    Returns:
        The output path.
    """
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    doc = Document()

    # Page setup
    section = doc.sections[0]
    section.page_width = Cm(PAGE_WIDTH_MM / 10)
    section.page_height = Cm(PAGE_HEIGHT_MM / 10)
    section.top_margin = Cm(TOP_MARGIN_CM)
    section.bottom_margin = Cm(BOTTOM_MARGIN_CM)
    section.left_margin = Cm(LEFT_MARGIN_CM)
    section.right_margin = Cm(RIGHT_MARGIN_CM)

    # Set default font for the document
    style = doc.styles["Normal"]
    font = style.font
    font.name = "仿宋_GB2312"
    font.size = Pt(FONT_SIZE_PT)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")

    if input_method == "paste":
        _build_paste_document(doc, revised_text)
    else:
        _build_upload_document(doc, revised_text, changes)

    doc.save(str(output_path))
    return output_path


def _build_paste_document(doc, revised_text: str):
    """Build a fully formatted document for paste route."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    paragraphs = revised_text.split("\n")

    for i, text in enumerate(paragraphs):
        text = text.strip()
        if not text:
            continue

        p = doc.add_paragraph()
        run = p.add_run(text)

        # Simple heuristic: first non-empty line is title
        if i == 0 or (i < 3 and len(text) < 100 and "关于" in text):
            run.font.name = "方正小标宋简体"
            run.font.size = Pt(22)
            run.font.color.rgb = RGBColor(0, 0, 0)
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "方正小标宋简体")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            # Add spacing after title
            p.paragraph_format.space_after = Pt(12)
            continue

        # Check for heading patterns
        if text.startswith("一、") or text.startswith("二、") or text.startswith("三、"):
            run.font.name = "黑体"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
            run.bold = True
        elif text.startswith("（一）") or text.startswith("（二）"):
            run.font.name = "楷体_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "楷体_GB2312")
            run.bold = True
        elif text.startswith("1.") or text.startswith("2."):
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
            run.bold = True
        else:
            # Regular body text
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
            p.paragraph_format.first_line_indent = Pt(32)  # 2 characters ≈ 32pt

        # Line spacing
        p.paragraph_format.line_spacing = Pt(28)
        p.paragraph_format.space_after = Pt(0)


def _build_upload_document(doc, revised_text: str, changes: List[dict]):
    """Build document for upload route: revised text + changes appendix."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    # Add revised text section
    heading = doc.add_paragraph()
    run = heading.add_run("修改后公文")
    run.font.name = "黑体"
    run.font.size = Pt(16)
    run.bold = True
    run.element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    for line in revised_text.split("\n"):
        line = line.strip()
        if not line:
            continue
        p = doc.add_paragraph(line)
        p.paragraph_format.line_spacing = Pt(28)

    # Add changes section
    if changes:
        doc.add_page_break()
        changes_heading = doc.add_paragraph()
        run = changes_heading.add_run("修改明细")
        run.font.name = "黑体"
        run.font.size = Pt(16)
        run.bold = True
        run.element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
        changes_heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

        for i, change in enumerate(changes, 1):
            # Change number
            p = doc.add_paragraph()
            run = p.add_run(f"{i}. ")
            run.bold = True

            # Type and severity
            severity_label = {"error": "【错误】", "warning": "【警告】", "suggestion": "【建议】"}
            type_label = {"format": "格式", "language": "用语", "error": "错误", "structure": "结构"}
            label = f"{severity_label.get(change['severity'], '')}{type_label.get(change['type'], change['type'])}"
            run = p.add_run(label)
            run.bold = True
            run.font.color.rgb = RGBColor(
                220, 38, 38) if change["severity"] == "error" else RGBColor(
                217, 119, 6) if change["severity"] == "warning" else RGBColor(
                37, 99, 235)

            # Details
            doc.add_paragraph(f"原文：{change['original']}")
            doc.add_paragraph(f"修改：{change['revised']}")
            doc.add_paragraph(f"理由：{change['reason']}")
            doc.add_paragraph(f"来源：{change['source']}")
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_word_exporter.py -v
```

Expected: All 3 tests PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/word_exporter.py tests/test_word_exporter.py
git commit -m "feat: add Word document exporter service"
```

---

## Task 5: Writing Assistant Core Service

**Files:**
- Create: `app/services/writing_assistant.py`
- Create: `tests/test_writing_assistant.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_writing_assistant.py`:

```python
import json
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

from app.services.writing_assistant import WritingAssistant, _build_standard_query


class TestBuildStandardQuery:
    def test_all_options(self):
        query = _build_standard_query("通知", {"check_format": True, "check_language": True, "check_errors": True})
        assert "通知" in query
        assert "格式" in query
        assert "用语" in query
        assert "错误" in query

    def test_partial_options(self):
        query = _build_standard_query("请示", {"check_format": True, "check_language": False, "check_errors": False})
        assert "请示" in query
        assert "格式" in query
        assert "用语" not in query


class TestWritingAssistant:
    @pytest.fixture
    def assistant(self, tmp_path):
        # Create minimal note files
        notes_dir = tmp_path / "writing-notes"
        notes_dir.mkdir()
        (notes_dir / "文种要求.md").write_text("### 一、通知写作要求\n通知用于发布事项。\n")
        (notes_dir / "格式规范笔记.md").write_text("### 页面设置\nA4纸。\n")
        (notes_dir / "用语速查.md").write_text("### 开端用语\n根据、按照。\n")
        (notes_dir / "常见错误.md").write_text("### 标题错误\n文种重复。\n")

        with patch("app.services.writing_assistant.config") as mock_cfg:
            mock_cfg.DEEPSEEK_API_KEY = "test-key"
            mock_cfg.DEEPSEEK_BASE_URL = "https://api.deepseek.com"
            mock_cfg.DEEPSEEK_MODEL = "deepseek-v4-flash"
            mock_cfg.DATA_DIR = tmp_path
            yield WritingAssistant()

    @pytest.mark.asyncio
    async def test_process_paste(self, assistant):
        mock_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "revised_text": "关于工作的通知\n\n各科室：\n请按时完成工作。",
                        "changes": [
                            {
                                "type": "structure",
                                "severity": "error",
                                "original": "各科室请尽快完成工作",
                                "revised": "各科室：\n请按时完成工作",
                                "reason": "通知需有主送机关和正文",
                                "source": "文种要求笔记"
                            }
                        ]
                    })
                }
            }]
        }

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value.json.return_value = mock_response
            mock_post.return_value.raise_for_status = MagicMock()

            with patch.object(assistant.indexer, "search_chunks", return_value=[]):
                result = await assistant.process(
                    doc_type="通知",
                    input_method="paste",
                    content="各科室请尽快完成工作",
                    options={"check_format": True, "check_language": True, "check_errors": True}
                )

        assert "关于工作的通知" in result["revised_text"]
        assert len(result["changes"]) == 1
        assert result["changes"][0]["type"] == "structure"

    @pytest.mark.asyncio
    async def test_process_upload(self, assistant):
        mock_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "revised_text": "修改后的请示",
                        "changes": [
                            {
                                "type": "format",
                                "severity": "error",
                                "original": "标题用宋体",
                                "revised": "标题用小标宋体",
                                "reason": "按 GB/T 9704",
                                "source": "格式规范笔记"
                            }
                        ]
                    })
                }
            }]
        }

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value.json.return_value = mock_response
            mock_post.return_value.raise_for_status = MagicMock()

            with patch.object(assistant.indexer, "search_chunks", return_value=[]):
                result = await assistant.process(
                    doc_type="请示",
                    input_method="upload",
                    content="关于请求解决经费的请示",
                    options={"check_format": True, "check_language": True, "check_errors": True}
                )

        assert result["changes"][0]["type"] == "format"

    @pytest.mark.asyncio
    async def test_process_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.process(
                doc_type="通知",
                input_method="paste",
                content="测试",
                options={"check_format": True}
            )
        assert "[AI 功能未配置]" in result["revised_text"]

    @pytest.mark.asyncio
    async def test_standard_retrieval(self, assistant):
        mock_chunks = [
            {
                "doc_code": "GB/T 9704",
                "clause_number": "7.3.1",
                "clause_title": "通知格式",
                "text": "通知标题应居中",
                "score": 0.95
            }
        ]

        mock_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "revised_text": "排版后的通知",
                        "changes": [],
                        "referenced_standards": [
                            {
                                "doc_code": "GB/T 9704",
                                "clause_number": "7.3.1",
                                "clause_title": "通知格式",
                                "content": "通知标题应居中"
                            }
                        ]
                    })
                }
            }]
        }

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value.json.return_value = mock_response
            mock_post.return_value.raise_for_status = MagicMock()

            with patch.object(assistant.indexer, "search_chunks", return_value=mock_chunks):
                result = await assistant.process(
                    doc_type="通知",
                    input_method="paste",
                    content="测试",
                    options={"check_format": True}
                )

        assert len(result["referenced_standards"]) == 1
        assert result["referenced_standards"][0]["doc_code"] == "GB/T 9704"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_writing_assistant.py -v
```

Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement writing assistant service**

Create `app/services/writing_assistant.py`:

```python
import json
import logging
import uuid
from pathlib import Path
from typing import List, Optional

import httpx

from app import config
from app.services.note_loader import NoteLoader
from app.services.document_indexer import DocumentIndexer

logger = logging.getLogger(__name__)


# Directory for temporary session storage
SESSIONS_DIR = config.DATA_DIR / "writing_sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


def _build_standard_query(doc_type: str, options: dict) -> str:
    """Build search query for standard document retrieval."""
    parts = [doc_type]
    if options.get("check_format"):
        parts.extend(["格式", "字体", "字号", "排版"])
    if options.get("check_language"):
        parts.extend(["用语", "称谓", "结尾"])
    if options.get("check_errors"):
        parts.extend(["错误", "标题", "正文", "标点"])
    return " ".join(parts)


class WritingAssistant:
    """Core service for document writing assistance."""

    def __init__(self):
        self.note_loader = NoteLoader()
        self.indexer = DocumentIndexer()

    async def process(
        self,
        doc_type: str,
        input_method: str,
        content: str,
        options: dict,
    ) -> dict:
        """Process a writing assistance request.

        Args:
            doc_type: Document type (e.g., "通知", "请示").
            input_method: "paste" or "upload".
            content: The document text.
            options: Dict with check_format, check_language, check_errors booleans.

        Returns:
            Dict with session_id, revised_text, changes, referenced_standards.
        """
        if not config.DEEPSEEK_API_KEY:
            return {
                "session_id": str(uuid.uuid4()),
                "doc_type": doc_type,
                "input_method": input_method,
                "revised_text": "[AI 功能未配置，请在环境变量中设置 DEEPSEEK_API_KEY]",
                "changes": [],
                "referenced_standards": [],
            }

        # Load relevant notes
        notes = self.note_loader.load_notes_for_options(doc_type, options)

        # Retrieve relevant standard clauses
        standard_query = _build_standard_query(doc_type, options)
        standards = self._retrieve_standards(standard_query)

        # Build and send prompt
        prompt = self._build_prompt(doc_type, input_method, content, notes, standards)
        response = await self._call_llm(prompt)

        # Parse response
        result = self._parse_response(response, doc_type, input_method)

        # Save session for Word download
        session_id = str(uuid.uuid4())
        result["session_id"] = session_id
        self._save_session(session_id, result)

        return result

    def _retrieve_standards(self, query: str, top_k: int = 5) -> List[dict]:
        """Retrieve relevant standard clauses via RAG."""
        try:
            chunks = self.indexer.search_chunks(query, top_k=top_k)
            results = []
            for c in chunks:
                # Only include GB/T 9704 and other公文-related standards
                doc_code = c.get("doc_code", "")
                if "GB/T 9704" in doc_code or "公文" in doc_code:
                    results.append({
                        "doc_code": doc_code,
                        "clause_number": c.get("clause_number", ""),
                        "clause_title": c.get("clause_title", ""),
                        "content": (c.get("text", "") or "")[:500],
                    })
            return results
        except Exception:
            logger.exception("Standard retrieval failed")
            return []

    def _build_prompt(
        self,
        doc_type: str,
        input_method: str,
        content: str,
        notes: dict,
        standards: List[dict],
    ) -> str:
        """Build the LLM prompt."""
        parts = []
        parts.append("你是一个党政机关公文写作专家。请根据以下知识对用户的公文进行处理。\n")

        # Add doc type requirements
        if "doc_type" in notes:
            parts.append("【文种写作要求】\n" + notes["doc_type"] + "\n")

        # Add format notes
        if "format" in notes:
            parts.append("【格式规范】\n" + notes["format"] + "\n")

        # Add language notes
        if "language" in notes:
            parts.append("【用语规范】\n" + notes["language"] + "\n")

        # Add error notes
        if "errors" in notes:
            parts.append("【常见错误参考】\n" + notes["errors"] + "\n")

        # Add standard clauses
        if standards:
            parts.append("【相关国家标准条款】\n")
            for s in standards:
                parts.append(f"[{s['doc_code']} {s['clause_number']} {s['clause_title']}]")
                parts.append(s["content"] + "\n")
            parts.append("")

        # Add route-specific instructions
        if input_method == "paste":
            parts.append(
                "用户提供了无格式的公文草稿，需要生成完整排版后的正式公文。\n"
                "注意：\n"
                "1. 用户没有提供格式，因此不需要指出'格式错误'，直接按照规范格式排版即可\n"
                "2. 请指出内容、用语、结构方面的问题并说明修改理由\n"
                "3. 按照 GB/T 9704 标准设置字体、字号、行距、页边距等格式\n"
            )
        else:
            parts.append(
                "用户上传了一份已有格式的公文，请检查其中的格式、用语、内容错误并给出修改。\n"
                "注意：\n"
                "1. 请全面检查格式问题（字体、字号、排版等）\n"
                "2. 请检查用语规范和常见错误\n"
                "3. 每条修改需说明理由和来源\n"
            )

        parts.append(f"\n公文类型：{doc_type}\n")
        parts.append(f"\n用户公文：\n{content}\n")
        parts.append(
            "\n请输出以下 JSON 格式（不要包含 Markdown 代码块标记）：\n"
            "{\n"
            '  "revised_text": "修改/排版后的完整公文",\n'
            '  "changes": [\n'
            "    {\n"
            '      "type": "format|language|error|structure",\n'
            '      "severity": "error|warning|suggestion",\n'
            '      "original": "原文",\n'
            '      "revised": "修改后",\n'
            '      "reason": "修改理由",\n'
            '      "source": "来源（笔记名或规范编号）"\n'
            "    }\n"
            "  ],\n"
            '  "referenced_standards": [\n'
            "    {\n"
            '      "doc_code": "GB/T 9704",\n'
            '      "clause_number": "5.2.3",\n'
            '      "clause_title": "...",\n'
            '      "content": "..."\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        return "\n".join(parts)

    async def _call_llm(self, prompt: str) -> str:
        """Call DeepSeek API with the prompt."""
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "max_tokens": 16384,
                    "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""

    def _parse_response(self, response_text: str, doc_type: str, input_method: str) -> dict:
        """Parse LLM JSON response into structured result."""
        try:
            data = json.loads(response_text.strip())
        except json.JSONDecodeError:
            logger.error("Failed to parse LLM response as JSON: %s", response_text[:200])
            return {
                "doc_type": doc_type,
                "input_method": input_method,
                "revised_text": response_text,
                "changes": [],
                "referenced_standards": [],
            }

        # Filter out format changes for paste route
        changes = data.get("changes", [])
        if input_method == "paste":
            changes = [c for c in changes if c.get("type") != "format"]

        # Validate and normalize changes
        valid_changes = []
        for c in changes:
            if all(k in c for k in ("type", "severity", "original", "revised", "reason", "source")):
                valid_changes.append({
                    "type": c["type"],
                    "severity": c["severity"],
                    "original": str(c["original"]),
                    "revised": str(c["revised"]),
                    "reason": str(c["reason"]),
                    "source": str(c["source"]),
                })

        standards = data.get("referenced_standards", [])
        valid_standards = []
        for s in standards:
            valid_standards.append({
                "doc_code": s.get("doc_code", ""),
                "clause_number": s.get("clause_number", ""),
                "clause_title": s.get("clause_title", ""),
                "content": s.get("content", ""),
            })

        return {
            "doc_type": doc_type,
            "input_method": input_method,
            "revised_text": data.get("revised_text", ""),
            "changes": valid_changes,
            "referenced_standards": valid_standards,
        }

    def _save_session(self, session_id: str, result: dict) -> None:
        """Save session result to disk for later Word download."""
        session_path = SESSIONS_DIR / f"{session_id}.json"
        try:
            with open(session_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
        except Exception:
            logger.exception("Failed to save writing session")

    def load_session(self, session_id: str) -> Optional[dict]:
        """Load a saved session."""
        session_path = SESSIONS_DIR / f"{session_id}.json"
        if not session_path.exists():
            return None
        try:
            with open(session_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            logger.exception("Failed to load writing session")
            return None
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_writing_assistant.py -v
```

Expected: All 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/writing_assistant.py tests/test_writing_assistant.py
git commit -m "feat: add writing assistant core service"
```

---

## Task 6: API Router

**Files:**
- Create: `app/routers/writing.py`
- Modify: `app/main.py`
- Create: `tests/test_writing_api.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_writing_api.py`:

```python
import json
from unittest.mock import patch, AsyncMock, MagicMock

import pytest


class TestWritingApi:
    def test_paste_endpoint(self, client, user_token):
        mock_result = {
            "session_id": "test-session-id",
            "doc_type": "通知",
            "input_method": "paste",
            "revised_text": "关于工作的通知",
            "changes": [
                {
                    "type": "structure",
                    "severity": "error",
                    "original": "各科室请完成",
                    "revised": "各科室：\n请完成",
                    "reason": "需有主送机关",
                    "source": "文种要求笔记"
                }
            ],
            "referenced_standards": [],
        }

        with patch("app.routers.writing.writing_assistant.process", new_callable=AsyncMock) as mock_process:
            mock_process.return_value = mock_result

            resp = client.post(
                "/api/writing/assist",
                json={
                    "doc_type": "通知",
                    "input_method": "paste",
                    "input_text": "各科室请完成工作",
                    "options": {"check_format": True, "check_language": True, "check_errors": True}
                },
                headers={"Authorization": f"Bearer {user_token}"}
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["doc_type"] == "通知"
        assert data["input_method"] == "paste"
        assert len(data["changes"]) == 1
        assert "word_download_url" in data

    def test_upload_endpoint(self, client, user_token):
        mock_result = {
            "session_id": "test-upload-session",
            "doc_type": "请示",
            "input_method": "upload",
            "revised_text": "修改后的请示",
            "changes": [{"type": "format", "severity": "error", "original": "a", "revised": "b", "reason": "r", "source": "s"}],
            "referenced_standards": [],
        }

        with patch("app.routers.writing.writing_assistant.process", new_callable=AsyncMock) as mock_process:
            mock_process.return_value = mock_result

            # Create a minimal "PDF" file for upload
            import tempfile
            pdf_content = b"%PDF-1.4\n1 0 obj\n<<\n/Type /Catalog\n/Pages 2 0 R\n>>\nendobj\n"

            resp = client.post(
                "/api/writing/assist",
                data={
                    "doc_type": "请示",
                    "input_method": "upload",
                    "options": json.dumps({"check_format": True})
                },
                files={"file": ("test.pdf", pdf_content, "application/pdf")},
                headers={"Authorization": f"Bearer {user_token}"}
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["input_method"] == "upload"

    def test_paste_missing_text(self, client, user_token):
        resp = client.post(
            "/api/writing/assist",
            json={
                "doc_type": "通知",
                "input_method": "paste",
                "options": {"check_format": True}
            },
            headers={"Authorization": f"Bearer {user_token}"}
        )
        assert resp.status_code == 422

    def test_unauthorized(self, client):
        resp = client.post(
            "/api/writing/assist",
            json={"doc_type": "通知", "input_method": "paste", "input_text": "test"}
        )
        assert resp.status_code == 401

    def test_download_endpoint(self, client, user_token):
        import tempfile
        from pathlib import Path

        mock_result = {
            "session_id": "download-test",
            "doc_type": "通知",
            "input_method": "paste",
            "revised_text": "关于工作的通知",
            "changes": [],
            "referenced_standards": [],
        }

        with patch("app.routers.writing.writing_assistant.load_session", return_value=mock_result):
            with patch("app.routers.writing.export_document") as mock_export:
                with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
                    tmp_path = Path(tmp.name)

                mock_export.return_value = tmp_path

                resp = client.get(
                    "/api/writing/download-test/download",
                    headers={"Authorization": f"Bearer {user_token}"}
                )

                assert resp.status_code == 200
                assert resp.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

                tmp_path.unlink(missing_ok=True)

    def test_download_not_found(self, client, user_token):
        with patch("app.routers.writing.writing_assistant.load_session", return_value=None):
            resp = client.get(
                "/api/writing/nonexistent/download",
                headers={"Authorization": f"Bearer {user_token}"}
            )
            assert resp.status_code == 404
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_writing_api.py -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'app.routers.writing'`

- [ ] **Step 3: Implement API router**

Create `app/routers/writing.py`:

```python
import json
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.routers.dependencies import get_current_user
from app.schemas.schemas import (
    ChangeItem, StandardRef, WritingOptions, WritingRequest, WritingResponse,
)
from app.services.pdf_text_extractor import extract_text_from_pdf
from app.services.word_exporter import export_document
from app.services.writing_assistant import WritingAssistant

router = APIRouter(prefix="/api/writing", tags=["writing"])
writing_assistant = WritingAssistant()


@router.post("/assist", response_model=WritingResponse)
async def writing_assist(
    doc_type: str = Form(...),
    input_method: str = Form(..., pattern=r"^(paste|upload)$"),
    input_text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    options: str = Form('{"check_format":true,"check_language":true,"check_errors":true}'),
    user: dict = Depends(get_current_user),
):
    """Process a document writing assistance request."""
    # Parse options
    try:
        options_dict = json.loads(options)
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="Invalid options JSON")

    # Validate and extract content
    content = ""
    if input_method == "paste":
        if not input_text:
            raise HTTPException(status_code=422, detail="input_text is required for paste method")
        content = input_text
    else:  # upload
        if not file:
            raise HTTPException(status_code=422, detail="file is required for upload method")
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Only PDF files are supported")

        # Save uploaded file temporarily
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(await file.read())

        try:
            content = extract_text_from_pdf(tmp_path)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        finally:
            tmp_path.unlink(missing_ok=True)

    # Process via writing assistant
    result = await writing_assistant.process(
        doc_type=doc_type,
        input_method=input_method,
        content=content,
        options=options_dict,
    )

    return WritingResponse(
        session_id=result["session_id"],
        doc_type=result["doc_type"],
        input_method=result["input_method"],
        revised_text=result["revised_text"],
        changes=[ChangeItem(**c) for c in result["changes"]],
        referenced_standards=[StandardRef(**s) for s in result["referenced_standards"]],
        word_download_url=f"/api/writing/{result['session_id']}/download",
    )


@router.get("/{session_id}/download")
async def download_document(
    session_id: str,
    user: dict = Depends(get_current_user),
):
    """Download the revised document as a Word file."""
    session = writing_assistant.load_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found or expired")

    # Generate Word document
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        output_path = Path(tmp.name)

    export_document(
        output_path=output_path,
        revised_text=session["revised_text"],
        input_method=session["input_method"],
        changes=session["changes"],
        doc_type=session["doc_type"],
    )

    return FileResponse(
        path=str(output_path),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"{session['doc_type']}_修改稿.docx",
        background=None,
    )
```

- [ ] **Step 4: Register router in main.py**

Modify `app/main.py`, add import and register:

```python
from app.routers import auth, documents, search, ask, users, catalog, feedback, writing

# ... existing routers ...
app.include_router(feedback.router)
app.include_router(writing.router)  # Add this line
```

- [ ] **Step 5: Run test to verify it passes**

```bash
pytest tests/test_writing_api.py -v
```

Expected: All 6 tests PASS

- [ ] **Step 6: Commit**

```bash
git add app/routers/writing.py app/main.py tests/test_writing_api.py
git commit -m "feat: add writing assistant API routes"
```

---

## Task 7: Frontend Implementation

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/js/app.js`
- Modify: `app/static/css/style.css`

Frontend changes are not unit-testable in this project (no frontend test framework). Validate by running the app and testing the UI manually.

- [ ] **Step 1: Add writing assistant entry card to index.html**

In `app/static/index.html`, after the search section (`</div>` of `search-section`), add:

```html
<!-- Writing Assistant Entry -->
<div class="writing-assistant-entry" id="writing-assistant-entry">
  <div class="wa-entry-content" onclick="toggleWritingAssistant()">
    <div class="wa-entry-icon">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
        <path d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/>
      </svg>
    </div>
    <div class="wa-entry-text">
      <h3>公文写作助手</h3>
      <p>基于规范知识库与写作规则，智能修改润色您的公文</p>
    </div>
    <div class="wa-entry-arrow" id="wa-arrow">›</div>
  </div>
</div>

<!-- Writing Assistant Panel (hidden by default) -->
<div class="writing-assistant-panel" id="writing-assistant-panel" style="display:none">
  <div class="wa-header">
    <h3>公文写作助手</h3>
    <button class="wa-close" onclick="toggleWritingAssistant()">✕</button>
  </div>

  <div class="wa-step" id="wa-step-input">
    <div class="wa-field">
      <label>公文类型</label>
      <select id="wa-doc-type">
        <option value="通知">通知</option>
        <option value="报告">报告</option>
        <option value="请示">请示</option>
        <option value="函">函</option>
        <option value="纪要">纪要</option>
        <option value="批复">批复</option>
        <option value="意见">意见</option>
      </select>
    </div>

    <div class="wa-tabs">
      <button class="wa-tab active" onclick="switchWaTab('paste')" id="wa-tab-paste">粘贴文本</button>
      <button class="wa-tab" onclick="switchWaTab('upload')" id="wa-tab-upload">上传文件</button>
    </div>

    <div class="wa-tab-content" id="wa-content-paste">
      <textarea id="wa-paste-text" placeholder="粘贴您的公文草稿..."></textarea>
    </div>

    <div class="wa-tab-content" id="wa-content-upload" style="display:none">
      <div class="wa-upload-area" id="wa-upload-area">
        <input type="file" id="wa-file-input" accept=".pdf" onchange="handleWaFileSelect(event)">
        <p>点击或拖拽上传文字型 PDF</p>
        <p class="wa-upload-hint">⚠️ 仅支持文字型 PDF，不支持扫描件</p>
      </div>
      <div class="wa-file-info" id="wa-file-info" style="display:none"></div>
    </div>

    <div class="wa-options">
      <label class="wa-checkbox">
        <input type="checkbox" id="wa-check-format" checked>
        <span>格式规范</span>
      </label>
      <label class="wa-checkbox">
        <input type="checkbox" id="wa-check-language" checked>
        <span>用语规范</span>
      </label>
      <label class="wa-checkbox">
        <input type="checkbox" id="wa-check-errors" checked>
        <span>常见错误</span>
      </label>
    </div>

    <button class="btn btn-primary" id="wa-submit-btn" onclick="submitWritingAssistant()">
      开始修改
    </button>
  </div>

  <div class="wa-step" id="wa-step-loading" style="display:none">
    <div class="thinking-spinner" style="width:40px;height:40px"></div>
    <p>正在根据规范规则和知识库进行智能修改...</p>
  </div>

  <div class="wa-step" id="wa-step-result" style="display:none">
    <div class="wa-result-summary" id="wa-result-summary"></div>
    <div class="wa-result-body">
      <div class="wa-result-text">
        <div class="wa-result-toolbar">
          <span>修改后公文</span>
          <button class="btn btn-sm btn-ghost" onclick="copyWaResult()">复制全文</button>
        </div>
        <pre id="wa-revised-text"></pre>
      </div>
      <div class="wa-result-changes">
        <div class="wa-result-toolbar">
          <span>修改明细</span>
        </div>
        <div id="wa-changes-list"></div>
      </div>
    </div>
    <div class="wa-result-actions">
      <button class="btn btn-primary" id="wa-download-btn">导出 Word</button>
      <button class="btn btn-ghost" onclick="resetWritingAssistant()">重新输入</button>
    </div>
  </div>
</div>
```

- [ ] **Step 2: Add JavaScript logic to app.js**

Add to `app/static/js/app.js` (append to the file, before any closing logic):

```javascript
// ── Writing Assistant ──

let waCurrentTab = 'paste';
let waSelectedFile = null;
let waCurrentResult = null;

function toggleWritingAssistant() {
  const panel = document.getElementById('writing-assistant-panel');
  const arrow = document.getElementById('wa-arrow');
  const isVisible = panel.style.display !== 'none';
  panel.style.display = isVisible ? 'none' : 'block';
  if (arrow) arrow.style.transform = isVisible ? '' : 'rotate(90deg)';
}

function switchWaTab(tab) {
  waCurrentTab = tab;
  document.getElementById('wa-tab-paste').classList.toggle('active', tab === 'paste');
  document.getElementById('wa-tab-upload').classList.toggle('active', tab === 'upload');
  document.getElementById('wa-content-paste').style.display = tab === 'paste' ? 'block' : 'none';
  document.getElementById('wa-content-upload').style.display = tab === 'upload' ? 'block' : 'none';
}

function handleWaFileSelect(event) {
  const file = event.target.files[0];
  if (!file) return;
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    showToast('请选择 PDF 文件', 'error');
    return;
  }
  waSelectedFile = file;
  const info = document.getElementById('wa-file-info');
  info.style.display = 'block';
  info.innerHTML = `<span>${file.name}</span> <span>(${(file.size / 1024).toFixed(1)} KB)</span>`;
}

// Drag and drop for upload area
const waUploadArea = document.getElementById('wa-upload-area');
if (waUploadArea) {
  waUploadArea.addEventListener('dragover', (e) => { e.preventDefault(); waUploadArea.classList.add('dragover'); });
  waUploadArea.addEventListener('dragleave', () => { waUploadArea.classList.remove('dragover'); });
  waUploadArea.addEventListener('drop', (e) => {
    e.preventDefault();
    waUploadArea.classList.remove('dragover');
    const files = e.dataTransfer.files;
    if (files.length > 0) {
      document.getElementById('wa-file-input').files = files;
      handleWaFileSelect({ target: { files } });
    }
  });
}

async function submitWritingAssistant() {
  const docType = document.getElementById('wa-doc-type').value;
  const options = {
    check_format: document.getElementById('wa-check-format').checked,
    check_language: document.getElementById('wa-check-language').checked,
    check_errors: document.getElementById('wa-check-errors').checked,
  };

  let body;
  if (waCurrentTab === 'paste') {
    const text = document.getElementById('wa-paste-text').value.trim();
    if (!text) { showToast('请输入公文内容', 'error'); return; }
    body = { doc_type: docType, input_method: 'paste', input_text: text, options };
  } else {
    if (!waSelectedFile) { showToast('请选择 PDF 文件', 'error'); return; }
    body = new FormData();
    body.append('doc_type', docType);
    body.append('input_method', 'upload');
    body.append('file', waSelectedFile);
    body.append('options', JSON.stringify(options));
  }

  // Show loading
  document.getElementById('wa-step-input').style.display = 'none';
  document.getElementById('wa-step-loading').style.display = 'block';
  document.getElementById('wa-step-result').style.display = 'none';

  try {
    let resp;
    if (waCurrentTab === 'paste') {
      resp = await fetch('/api/writing/assist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(body)
      });
    } else {
      resp = await fetch('/api/writing/assist', {
        method: 'POST',
        credentials: 'include',
        body: body
      });
    }

    if (resp.status === 401) {
      localStorage.removeItem('user');
      window.location.href = '/static/login.html';
      return;
    }

    const data = await resp.json();
    if (!resp.ok) {
      const detail = data.detail || '请求失败';
      showToast(detail, 'error');
      resetToInput();
      return;
    }

    waCurrentResult = data;
    renderWaResult(data);
    document.getElementById('wa-step-loading').style.display = 'none';
    document.getElementById('wa-step-result').style.display = 'block';

  } catch (e) {
    showToast('请求失败：' + e.message, 'error');
    resetToInput();
  }
}

function resetToInput() {
  document.getElementById('wa-step-input').style.display = 'block';
  document.getElementById('wa-step-loading').style.display = 'none';
  document.getElementById('wa-step-result').style.display = 'none';
}

function renderWaResult(data) {
  // Summary (only for upload route)
  const summaryEl = document.getElementById('wa-result-summary');
  if (data.input_method === 'upload' && data.changes.length > 0) {
    const errors = data.changes.filter(c => c.severity === 'error').length;
    const warnings = data.changes.filter(c => c.severity === 'warning').length;
    const suggestions = data.changes.filter(c => c.severity === 'suggestion').length;
    summaryEl.innerHTML = `
      <div class="wa-summary-title">检查完成</div>
      <div class="wa-summary-stats">
        <div class="wa-stat error"><span class="wa-stat-num">${errors}</span><span class="wa-stat-label">错误</span></div>
        <div class="wa-stat warning"><span class="wa-stat-num">${warnings}</span><span class="wa-stat-label">警告</span></div>
        <div class="wa-stat suggestion"><span class="wa-stat-num">${suggestions}</span><span class="wa-stat-label">建议</span></div>
      </div>
      <div class="wa-summary-total">共发现 ${data.changes.length} 处问题</div>
    `;
    summaryEl.style.display = 'block';
  } else {
    summaryEl.style.display = 'none';
  }

  // Revised text
  document.getElementById('wa-revised-text').textContent = data.revised_text;

  // Changes list
  const changesEl = document.getElementById('wa-changes-list');
  if (data.changes.length === 0) {
    changesEl.innerHTML = '<div class="wa-no-changes">未发现需要修改的问题</div>';
  } else {
    changesEl.innerHTML = data.changes.map((c, i) => `
      <div class="wa-change-item ${c.severity}">
        <div class="wa-change-header">
          <span class="wa-change-num">${i + 1}</span>
          <span class="wa-change-badge ${c.severity}">${severityLabel(c.severity)}</span>
          <span class="wa-change-type">${typeLabel(c.type)}</span>
        </div>
        <div class="wa-change-body">
          <div class="wa-change-row"><span class="wa-change-label">原文</span><span class="wa-change-original">${escapeHtml(c.original)}</span></div>
          <div class="wa-change-row"><span class="wa-change-label">修改</span><span class="wa-change-revised">${escapeHtml(c.revised)}</span></div>
          <div class="wa-change-row"><span class="wa-change-label">理由</span><span>${escapeHtml(c.reason)}</span></div>
          <div class="wa-change-row"><span class="wa-change-label">来源</span><span class="wa-change-source">${escapeHtml(c.source)}</span></div>
        </div>
      </div>
    `).join('');
  }

  // Download button
  const downloadBtn = document.getElementById('wa-download-btn');
  if (data.word_download_url) {
    downloadBtn.style.display = 'inline-block';
    downloadBtn.onclick = () => {
      window.location.href = data.word_download_url;
    };
  } else {
    downloadBtn.style.display = 'none';
  }
}

function severityLabel(sev) {
  return { error: '错误', warning: '警告', suggestion: '建议' }[sev] || sev;
}

function typeLabel(type) {
  return { format: '格式', language: '用语', error: '错误', structure: '结构' }[type] || type;
}

function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

function copyWaResult() {
  const text = document.getElementById('wa-revised-text').textContent;
  navigator.clipboard.writeText(text).then(() => showToast('已复制到剪贴板', 'success'));
}

function resetWritingAssistant() {
  document.getElementById('wa-paste-text').value = '';
  document.getElementById('wa-file-input').value = '';
  document.getElementById('wa-file-info').style.display = 'none';
  waSelectedFile = null;
  waCurrentResult = null;
  resetToInput();
}
```

- [ ] **Step 3: Add CSS styles to style.css**

Append to `app/static/css/style.css`:

```css
/* ── Writing Assistant ── */

.writing-assistant-entry {
  max-width: 800px;
  margin: 24px auto 0;
  padding: 0 24px;
}

.wa-entry-content {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 20px 24px;
  background: var(--bg-card);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius);
  cursor: pointer;
  transition: var(--transition);
}

.wa-entry-content:hover {
  border-color: var(--accent);
  box-shadow: var(--shadow-glow);
}

.wa-entry-icon {
  width: 44px;
  height: 44px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--accent-dim);
  border-radius: var(--radius-sm);
  color: var(--accent);
  flex-shrink: 0;
}

.wa-entry-icon svg {
  width: 24px;
  height: 24px;
}

.wa-entry-text {
  flex: 1;
}

.wa-entry-text h3 {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 4px;
}

.wa-entry-text p {
  font-size: 13px;
  color: var(--text-muted);
}

.wa-entry-arrow {
  font-size: 20px;
  color: var(--text-muted);
  transition: var(--transition);
}

.writing-assistant-panel {
  max-width: 800px;
  margin: 16px auto 0;
  padding: 0 24px;
}

.wa-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}

.wa-header h3 {
  font-size: 18px;
  font-weight: 600;
}

.wa-close {
  width: 32px;
  height: 32px;
  border: none;
  background: transparent;
  color: var(--text-muted);
  font-size: 18px;
  cursor: pointer;
  border-radius: var(--radius-sm);
  transition: var(--transition);
}

.wa-close:hover {
  background: var(--bg-elevated);
  color: var(--text-primary);
}

.wa-field {
  margin-bottom: 16px;
}

.wa-field label {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
  margin-bottom: 6px;
}

.wa-field select {
  width: 100%;
  padding: 10px 12px;
  font-size: 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-card);
  color: var(--text-primary);
}

.wa-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.wa-tab {
  padding: 10px 16px;
  font-size: 14px;
  font-weight: 500;
  border: none;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  transition: var(--transition);
}

.wa-tab.active {
  color: var(--accent);
  border-bottom-color: var(--accent);
}

.wa-tab:hover {
  color: var(--text-primary);
}

.wa-tab-content textarea {
  width: 100%;
  min-height: 200px;
  padding: 12px;
  font-size: 14px;
  line-height: 1.6;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-card);
  color: var(--text-primary);
  resize: vertical;
}

.wa-upload-area {
  border: 2px dashed var(--border);
  border-radius: var(--radius-sm);
  padding: 40px 24px;
  text-align: center;
  cursor: pointer;
  transition: var(--transition);
  position: relative;
}

.wa-upload-area:hover,
.wa-upload-area.dragover {
  border-color: var(--accent);
  background: var(--accent-dim);
}

.wa-upload-area input[type="file"] {
  position: absolute;
  inset: 0;
  opacity: 0;
  cursor: pointer;
}

.wa-upload-area p {
  color: var(--text-secondary);
  font-size: 14px;
}

.wa-upload-hint {
  font-size: 12px;
  color: var(--warning);
  margin-top: 8px;
}

.wa-file-info {
  margin-top: 12px;
  padding: 10px 12px;
  background: var(--success-bg);
  border-radius: var(--radius-sm);
  font-size: 13px;
  color: var(--success);
}

.wa-options {
  display: flex;
  gap: 20px;
  margin: 16px 0;
}

.wa-checkbox {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: var(--text-secondary);
  cursor: pointer;
}

.wa-checkbox input {
  width: 16px;
  height: 16px;
  accent-color: var(--accent);
}

#wa-submit-btn {
  width: 100%;
  margin-top: 8px;
}

/* Result */
.wa-result-summary {
  background: var(--bg-card);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius);
  padding: 20px;
  margin-bottom: 20px;
  text-align: center;
}

.wa-summary-title {
  font-size: 16px;
  font-weight: 600;
  margin-bottom: 16px;
}

.wa-summary-stats {
  display: flex;
  justify-content: center;
  gap: 32px;
  margin-bottom: 12px;
}

.wa-stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.wa-stat-num {
  font-size: 28px;
  font-weight: 700;
  line-height: 1;
}

.wa-stat.error .wa-stat-num { color: var(--danger); }
.wa-stat.warning .wa-stat-num { color: var(--warning); }
.wa-stat.suggestion .wa-stat-num { color: var(--info); }

.wa-stat-label {
  font-size: 12px;
  color: var(--text-muted);
}

.wa-summary-total {
  font-size: 13px;
  color: var(--text-muted);
}

.wa-result-body {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
  margin-bottom: 20px;
}

@media (max-width: 768px) {
  .wa-result-body {
    grid-template-columns: 1fr;
  }
}

.wa-result-text,
.wa-result-changes {
  background: var(--bg-card);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius);
  overflow: hidden;
}

.wa-result-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 14px;
  font-weight: 500;
}

.wa-result-text pre {
  padding: 16px;
  font-size: 14px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 500px;
  overflow-y: auto;
}

.wa-no-changes {
  padding: 40px 16px;
  text-align: center;
  color: var(--text-muted);
  font-size: 14px;
}

.wa-change-item {
  padding: 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.wa-change-item:last-child {
  border-bottom: none;
}

.wa-change-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.wa-change-num {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted);
  width: 20px;
}

.wa-change-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 4px;
}

.wa-change-badge.error {
  background: var(--danger-bg);
  color: var(--danger);
}

.wa-change-badge.warning {
  background: var(--warning-bg);
  color: var(--warning);
}

.wa-change-badge.suggestion {
  background: rgba(37, 99, 235, 0.07);
  color: var(--info);
}

.wa-change-type {
  font-size: 12px;
  color: var(--text-muted);
}

.wa-change-row {
  display: flex;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 13px;
  line-height: 1.5;
}

.wa-change-label {
  color: var(--text-muted);
  flex-shrink: 0;
  width: 36px;
}

.wa-change-original {
  text-decoration: line-through;
  color: var(--danger);
}

.wa-change-revised {
  color: var(--success);
  font-weight: 500;
}

.wa-change-source {
  color: var(--text-muted);
  font-size: 12px;
}

.wa-result-actions {
  display: flex;
  gap: 12px;
  justify-content: center;
}
```

- [ ] **Step 4: Manual validation**

Start the dev server and test:

```bash
cd "D:/QReference to Standards"
uvicorn app.main:app --reload --port 8000
```

Verify:
1. 首页搜索区域下方显示"公文写作助手"入口卡片
2. 点击卡片展开助手面板
3. 可以切换"粘贴文本"和"上传文件"标签
4. 选择公文类型、填写内容后点击"开始修改"
5. Loading 状态显示正常
6. 结果页面显示修改后文本和修改明细
7. 上传路线显示错误汇总统计
8. 导出 Word 按钮可下载文件

- [ ] **Step 5: Commit**

```bash
git add app/static/index.html app/static/js/app.js app/static/css/style.css
git commit -m "feat: add writing assistant frontend UI"
```

---

## Task 8: Dependencies and Cleanup

**Files:**
- Modify: `requirements.txt`
- Create: `tests/test_integration.py` (append)

- [ ] **Step 1: Add dependencies to requirements.txt**

Append to `requirements.txt`:

```
# ── Document writing assistant ──
python-docx>=1.1.0
PyPDF2>=3.0.0
```

- [ ] **Step 2: Install dependencies**

```bash
pip install python-docx PyPDF2
```

- [ ] **Step 3: Run full test suite**

```bash
pytest tests/test_schemas.py tests/test_note_loader.py tests/test_pdf_text_extractor.py tests/test_word_exporter.py tests/test_writing_assistant.py tests/test_writing_api.py -v
```

Expected: All tests PASS

- [ ] **Step 4: Run existing tests to check for regressions**

```bash
pytest tests/ -v --ignore=tests/test_integration.py
```

Expected: Existing tests continue to PASS (writing assistant tests should not break anything)

- [ ] **Step 5: Commit**

```bash
git add requirements.txt
git commit -m "chore: add python-docx and PyPDF2 dependencies for writing assistant"
```

---

## Self-Review Checklist

### 1. Spec Coverage

| Spec Requirement | Implementing Task |
|-----------------|-------------------|
| 首页入口卡片 + 内联展开 | Task 7 |
| 三步流程（输入/处理中/结果） | Task 7 |
| 粘贴文本路线（生成排版） | Task 5, 6 |
| 上传 PDF 路线（检查修改） | Task 3, 5, 6 |
| paste 不指出格式错误 | Task 5 (prompt + filter) |
| upload 显示错误汇总 | Task 7 (frontend) |
| 笔记按需提取章节 | Task 2 |
| 规范检索（RAG） | Task 5 |
| 规则驱动检索策略 | Task 5 |
| 导出 Word | Task 4, 6 |
| 双路线 Word 差异 | Task 4 |
| 扩展性（新增笔记/规范/文种） | Task 2, 5 (design) |

**Coverage: Complete — all spec requirements have implementing tasks.**

### 2. Placeholder Scan

- No TBD/TODO/fill in later ❌
- No "implement later" or "add appropriate error handling" ❌
- No "similar to Task N" references ❌
- All code blocks contain complete code ✅
- All test code is complete ✅

### 3. Type Consistency

| Type/Name | Defined In | Used In | Status |
|-----------|-----------|---------|--------|
| `WritingRequest` | Task 1 | Task 6 | ✅ |
| `WritingResponse` | Task 1 | Task 5, 6 | ✅ |
| `ChangeItem` | Task 1 | Task 5, 6, 7 | ✅ |
| `StandardRef` | Task 1 | Task 5, 6 | ✅ |
| `WritingOptions` | Task 1 | Task 6 | ✅ |
| `NoteLoader.load_notes_for_options` | Task 2 | Task 5 | ✅ |
| `extract_text_from_pdf` | Task 3 | Task 6 | ✅ |
| `export_document` | Task 4 | Task 6 | ✅ |
| `WritingAssistant.process` | Task 5 | Task 6 | ✅ |
| `session_id` (UUID string) | Task 5 | Task 6 | ✅ |

**Consistency: Verified — no mismatched names or signatures.**

---

## Execution Handoff

**Plan complete and saved to `docs/superpowers/plans/2026-05-27-document-writing-assistant.md`.**

**Two execution options:**

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints for review

**Which approach?**
