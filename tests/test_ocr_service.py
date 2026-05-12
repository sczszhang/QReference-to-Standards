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


class TestInterferenceRemoval:
    def test_page_number_removed(self):
        from app.services.ocr_service import _is_interference
        region = {"type": "text", "bbox": [0, 950, 50, 970], "content": "12"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is True
        assert reason == "page_number"

    def test_standard_header_removed(self):
        from app.services.ocr_service import _is_interference
        region = {"type": "text", "bbox": [0, 0, 200, 20], "content": "GB/T 7929-2017"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is True
        assert reason == "standard_header"

    def test_normal_content_not_removed(self):
        from app.services.ocr_service import _is_interference
        region = {"type": "text", "bbox": [0, 400, 200, 420], "content": "4.2.3 高程精度"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is False

    def test_remove_interference(self):
        from app.services.ocr_service import _remove_interference
        regions = [
            {"type": "text", "bbox": [0, 0, 200, 20], "content": "GB/T 7929"},
            {"type": "text", "bbox": [0, 400, 200, 420], "content": "4.2.3 高程精度"},
        ]
        valid = _remove_interference(regions, 600, 1000)
        assert len(valid) == 1
        assert valid[0]["content"] == "4.2.3 高程精度"
