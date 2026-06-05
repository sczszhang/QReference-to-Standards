import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Extract text from a text-based PDF file."""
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

    full_text = "\n\n".join(texts)
    full_text = re.sub(r"\n{3,}", "\n\n", full_text)
    full_text = re.sub(r"[ ]{2,}", " ", full_text)

    return full_text.strip()


def extract_text_from_docx(docx_path: Path) -> str:
    """Extract text from a .docx file (paragraphs + tables)."""
    from docx import Document

    docx_path = Path(docx_path)
    if not docx_path.exists():
        raise FileNotFoundError(f"DOCX file not found: {docx_path}")

    doc = Document(str(docx_path))

    # Paragraphs
    texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]

    # Tables (key info often lives in tables in bid documents)
    for i, table in enumerate(doc.tables):
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            rows.append(" | ".join(cells))
        texts.append(f"[表格{i + 1}]\n" + "\n".join(rows))

    if not texts:
        raise ValueError("无法从 Word 文档中提取文字内容")

    full_text = "\n\n".join(texts)
    full_text = re.sub(r"\n{3,}", "\n\n", full_text)
    full_text = re.sub(r"[ ]{2,}", " ", full_text)

    return full_text.strip()


def extract_text_from_doc(doc_path: Path) -> str:
    """Extract text from an old-format .doc file via antiword."""
    import subprocess

    if not doc_path.exists():
        raise FileNotFoundError(f"DOC file not found: {doc_path}")

    try:
        result = subprocess.run(
            ["antiword", str(doc_path)],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            raise ValueError(
                f"antiword 提取失败（{result.returncode}），"
                "该 .doc 文件可能格式不兼容"
            )
        text = result.stdout.strip()
        if not text:
            raise ValueError("无法从 .doc 文件中提取文字内容")
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ ]{2,}", " ", text)
        return text
    except FileNotFoundError:
        raise ValueError("系统缺少 antiword 工具，无法解析 .doc 文件")
    except subprocess.TimeoutExpired:
        raise ValueError("提取 .doc 文件超时（>30s）")


def extract_text_from_txt(path: Path) -> str:
    """Extract text from a plain text file (.txt, .md, .rtf)."""
    if not path.exists():
        raise FileNotFoundError(f"Text file not found: {path}")

    # Try UTF-8 first, then fallback to common encodings
    encodings = ["utf-8", "gbk", "gb2312", "latin-1"]
    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                text = f.read().strip()
            if not text:
                raise ValueError("文本文件为空")
            return text
        except UnicodeDecodeError:
            continue
    raise ValueError(f"无法解码文本文件，尝试的编码: {', '.join(encodings)}")


def extract_text(path: Path) -> str:
    """Auto-detect file type and extract text."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_text_from_pdf(path)
    elif suffix == ".docx":
        return extract_text_from_docx(path)
    elif suffix == ".doc":
        return extract_text_from_doc(path)
    elif suffix in (".txt", ".md", ".rtf"):
        return extract_text_from_txt(path)
    else:
        raise ValueError(f"不支持的文件格式: {suffix}，仅支持 PDF、DOC、DOCX、TXT、MD、RTF")
