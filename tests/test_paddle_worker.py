"""Tests for paddle_worker — subprocess launch and JSON protocol."""
import json
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest


class TestPaddleWorkerProtocol:
    """Test the JSON I/O protocol without launching actual GPU processes."""

    def test_process_page_output_structure(self, tmp_path):
        """Verify process_page returns correct dict structure."""
        from PIL import Image
        img_path = tmp_path / "1.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        page_result = MagicMock()
        page_result.get.side_effect = lambda key, default=None: {
            "rec_texts": ["测试文本"],
            "rec_scores": [0.95],
            "dt_polys": [[[10, 20], [100, 20], [100, 40], [10, 40]]],
        }.get(key, default)
        mock_ocr.predict.return_value = [page_result]

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[
            {"type": "text", "bbox": [0, 0, 400, 50], "res": {"text": "测试文本"}},
        ]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert "page_number" in result
        assert "text_blocks" in result
        assert "layout_regions" in result
        assert result["page_number"] == 1
        assert len(result["text_blocks"]) == 1
        assert result["text_blocks"][0]["text"] == "测试文本"

    def test_process_page_empty_image(self, tmp_path):
        """Verify process_page handles images with no text."""
        from PIL import Image
        img_path = tmp_path / "2.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[]]

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["text_blocks"] == []
        assert result["layout_regions"] == []

    def test_process_page_no_text_blocks_skipped(self, tmp_path):
        """Verify blocks with whitespace-only text are skipped."""
        from PIL import Image
        img_path = tmp_path / "3.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[
            ([[0, 0], [50, 0], [50, 20], [0, 20]], ("   ", 0.5)),
        ]]

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["text_blocks"] == []

    def test_layout_error_returns_empty_regions(self, tmp_path):
        """Verify layout analysis failure doesn't crash the worker."""
        from PIL import Image
        img_path = tmp_path / "4.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[]]

        mock_layout = MagicMock()
        mock_layout.predict.side_effect = RuntimeError("GPU OOM")

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["layout_regions"] == []
        assert result["error"] is not None
