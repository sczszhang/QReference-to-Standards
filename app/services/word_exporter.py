import logging
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)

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


def _build_paste_document(doc, revised_text: str):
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

        if i == 0 or (i < 3 and len(text) < 100 and "关于" in text):
            run.font.name = "方正小标宋简体"
            run.font.size = Pt(22)
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "方正小标宋简体")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_after = Pt(12)
            continue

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
            run.font.name = "仿宋_GB2312"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), "仿宋_GB2312")
            p.paragraph_format.first_line_indent = Pt(32)

        p.paragraph_format.line_spacing = Pt(28)
        p.paragraph_format.space_after = Pt(0)


def _build_upload_document(doc, revised_text: str, changes: List[dict]):
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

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
