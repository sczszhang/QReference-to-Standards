from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.pdf_text_extractor import extract_text_from_pdf


class TestExtractTextFromPdf:
    """Tests for extract_text_from_pdf with mocked PyPDF2.PdfReader."""

    @patch("PyPDF2.PdfReader")
    def test_extract_text_success(self, mock_reader_class):
        """Single page with text."""
        mock_page = MagicMock()
        mock_page.extract_text.return_value = "Hello, this is a test PDF page."
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page]
        mock_reader_class.return_value = mock_reader

        with patch.object(Path, "exists", return_value=True):
            result = extract_text_from_pdf(Path("/fake/path/test.pdf"))

        assert result == "Hello, this is a test PDF page."

    @patch("PyPDF2.PdfReader")
    def test_extract_text_multiple_pages(self, mock_reader_class):
        """Two pages with text."""
        mock_page1 = MagicMock()
        mock_page1.extract_text.return_value = "First page content."
        mock_page2 = MagicMock()
        mock_page2.extract_text.return_value = "Second page content."
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page1, mock_page2]
        mock_reader_class.return_value = mock_reader

        with patch.object(Path, "exists", return_value=True):
            result = extract_text_from_pdf(Path("/fake/path/test.pdf"))

        assert result == "First page content.\n\nSecond page content."

    @patch("PyPDF2.PdfReader")
    def test_extract_text_empty_page(self, mock_reader_class):
        """One page with text, one with None (no text)."""
        mock_page1 = MagicMock()
        mock_page1.extract_text.return_value = "Page with text."
        mock_page2 = MagicMock()
        mock_page2.extract_text.return_value = None
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page1, mock_page2]
        mock_reader_class.return_value = mock_reader

        with patch.object(Path, "exists", return_value=True):
            result = extract_text_from_pdf(Path("/fake/path/test.pdf"))

        assert result == "Page with text."

    def test_extract_text_file_not_found(self):
        """FileNotFoundError when PDF does not exist."""
        with pytest.raises(FileNotFoundError, match="PDF file not found"):
            extract_text_from_pdf(Path("/nonexistent/path/file.pdf"))

    @patch("PyPDF2.PdfReader")
    def test_extract_text_scan_pdf(self, mock_reader_class):
        """ValueError with Chinese message when no text can be extracted."""
        mock_page = MagicMock()
        mock_page.extract_text.return_value = None
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page]
        mock_reader_class.return_value = mock_reader

        with patch.object(Path, "exists", return_value=True):
            with pytest.raises(ValueError, match="无法提取文字内容"):
                extract_text_from_pdf(Path("/fake/path/scan.pdf"))

    @patch("PyPDF2.PdfReader")
    def test_normalize_whitespace(self, mock_reader_class):
        """Excessive newlines and spaces are collapsed."""
        mock_page = MagicMock()
        mock_page.extract_text.return_value = "Line one.\n\n\n\n\nLine two.    with spaces"
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page]
        mock_reader_class.return_value = mock_reader

        with patch.object(Path, "exists", return_value=True):
            result = extract_text_from_pdf(Path("/fake/path/test.pdf"))

        assert result == "Line one.\n\nLine two. with spaces"
