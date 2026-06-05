import logging
import re
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)


def _strip_markdown(text: str) -> str:
    """Remove common Markdown formatting markers while preserving text content."""
    # Remove heading markers (##, ###, etc.)
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    # Remove bold/italic markers (**text** or *text*)
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'\*(.+?)\*', r'\1', text)
    # Remove inline code markers
    text = re.sub(r'`(.+?)`', r'\1', text)
    # Remove image/link markup but keep alt text / link text
    text = re.sub(r'!\[([^\]]*)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'\[([^\]]*)\]\([^)]+\)', r'\1', text)
    # Remove horizontal rules (---, ***, ___)
    text = re.sub(r'^[-*_]{3,}\s*$', '', text, flags=re.MULTILINE)
    # Remove leading list markers (- , * , +, digit.) at line start
    text = re.sub(r'^[*-+]\s+', '', text, flags=re.MULTILINE)
    text = re.sub(r'^\d+[\.\．、]\s+', '', text, flags=re.MULTILINE)
    # Remove blockquote markers
    text = re.sub(r'^>\s?', '', text, flags=re.MULTILINE)
    return text.strip()

PAGE_WIDTH_MM = 210
PAGE_HEIGHT_MM = 297
TOP_MARGIN_CM = 3.7
BOTTOM_MARGIN_CM = 3.5
LEFT_MARGIN_CM = 2.8
RIGHT_MARGIN_CM = 2.6
LINE_SPACING_PT = 28
FONT_SIZE_PT = 16  # 三号
TITLE_FONT_SIZE_PT = 22  # 二号


def export_document(
    output_path: Path,
    revised_text: str,
    input_method: str,
    changes: List[dict],
    doc_type: str,
) -> Path:
    """Export revised document as a .docx file."""
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    doc = Document()

    section = doc.sections[0]
    section.page_width = Cm(PAGE_WIDTH_MM / 10)
    section.page_height = Cm(PAGE_HEIGHT_MM / 10)
    section.top_margin = Cm(TOP_MARGIN_CM)
    section.bottom_margin = Cm(BOTTOM_MARGIN_CM)
    section.left_margin = Cm(LEFT_MARGIN_CM)
    section.right_margin = Cm(RIGHT_MARGIN_CM)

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


def _is_signature_or_date(text: str) -> bool:
    """Detect if a line is a signature block (落款) or date (成文日期)."""
    # Organization name: short line ending with common org suffixes
    if re.search(r'(局|厅|办|室|处|科|组|委|会|院|中心|公司|集团|人民政府|委员会)(?:$|〔)',
                 text) and len(text) < 50:
        return True
    # Date in Chinese or Arabic format
    if re.search(r'(?:年|年月日$|月日$)', text) and len(text) < 50:
        return True
    return False


def _build_paste_document(doc, revised_text: str):
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    # Strip Markdown formatting before processing lines
    revised_text = _strip_markdown(revised_text)
    paragraphs = revised_text.split("\n")
    for i, text in enumerate(paragraphs):
        text = text.strip()
        if not text:
            continue
        p = doc.add_paragraph()
        run = p.add_run(text)

        # Title: first content line, or a standalone line with "关于" + "通知/报告/请示/函/纪要/批复/意见/通报"
        if i == 0 or (len(text) < 100 and "关于" in text and any(
            w in text for w in ("通知", "报告", "请示", "函", "纪要", "批复", "意见", "通报")
        )):
            run.font.name = "方正小标宋简体"
            run.font.size = Pt(22)
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "方正小标宋简体")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(12)
            continue

        # First-level headings: 一、二、三、四、...十、
        if re.match(r'^[一二三四五六七八九十]+、', text):
            run.font.name = "黑体"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
            run.bold = True
        # Second-level headings: （一）（二）...
        elif re.match(r'^（[一二三四五六七八九十]+）', text):
            run.font.name = "楷体_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "楷体_GB2312")
            run.bold = True
        # Sub-items: 1. 2. 3. ... — 仿宋，不加粗
        elif re.match(r'^\d+[\.\．、]', text):
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
        # 落款/成文日期 — 右对齐
        elif _is_signature_or_date(text):
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        else:
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
            p.paragraph_format.first_line_indent = Pt(32)

        p.paragraph_format.line_spacing = Pt(28)
        p.paragraph_format.space_after = Pt(0)


def _build_upload_document(doc, revised_text: str, changes: List[dict]):
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    revised_text = _strip_markdown(revised_text)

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
            p = doc.add_paragraph()
            run = p.add_run(f"{i}. ")
            run.bold = True

            severity_label = {"error": "【错误】", "warning": "【警告】", "suggestion": "【建议】"}
            type_label = {"format": "格式", "language": "用语", "error": "错误", "structure": "结构"}
            label = f"{severity_label.get(change['severity'], '')}{type_label.get(change['type'], change['type'])}"
            run = p.add_run(label)
            run.bold = True
            run.font.color.rgb = RGBColor(
                220, 38, 38) if change["severity"] == "error" else RGBColor(
                217, 119, 6) if change["severity"] == "warning" else RGBColor(
                37, 99, 235)

            doc.add_paragraph(f"原文：{change['original']}")
            doc.add_paragraph(f"修改：{change['revised']}")
            doc.add_paragraph(f"理由：{change['reason']}")
            doc.add_paragraph(f"来源：{change['source']}")
