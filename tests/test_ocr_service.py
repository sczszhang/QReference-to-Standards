"""Tests for ocr_service.py"""
import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from PIL import Image


class TestPDFTypeDetection:
    def test_detect_text_pdf(self):
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 3

        pages = []
        for i in range(3):
            p = MagicMock()
            p.get_text.return_value = "A" * 200
            p.get_images.return_value = []
            pages.append(p)

        mock_doc.__getitem__ = lambda self, i: pages[i]
        mock_doc.__iter__ = lambda self: iter(pages)

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "text"

    def test_detect_scanned_pdf(self):
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 2

        pages = []
        for i in range(2):
            p = MagicMock()
            p.get_text.return_value = ""
            p.get_images.return_value = [{"image": i}]
            pages.append(p)

        mock_doc.__getitem__ = lambda self, i: pages[i]
        mock_doc.__iter__ = lambda self: iter(pages)

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "scanned"

    def test_detect_mixed_pdf(self):
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 2

        p1 = MagicMock()
        p1.get_text.return_value = "A" * 200
        p1.get_images.return_value = []

        p2 = MagicMock()
        p2.get_text.return_value = ""
        p2.get_images.return_value = [{"image": 1}]

        mock_doc.__getitem__ = lambda self, i: [p1, p2][i]
        mock_doc.__iter__ = lambda self: iter([p1, p2])

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "mixed"


