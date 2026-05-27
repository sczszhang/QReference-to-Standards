import logging
import re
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

    full_text = "\n\n".join(texts)
    full_text = re.sub(r"\n{3,}", "\n\n", full_text)
    full_text = re.sub(r"[ ]{2,}", " ", full_text)

    return full_text.strip()
