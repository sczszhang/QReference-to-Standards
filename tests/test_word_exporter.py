import tempfile
from pathlib import Path

import pytest

from app.services.word_exporter import export_document


class TestExportPasteRoute:
    def test_export_paste_route_basic(self):
        revised_text = "关于推进数字化转型工作的通知\n\n一、总体要求\n\n（一）指导思想\n\n1. 坚持创新驱动\n\n2. 坚持数据赋能\n\n正文内容在这里。"
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "output.docx"
            result = export_document(
                output_path=output_path,
                revised_text=revised_text,
                input_method="paste",
                changes=[],
                doc_type="official",
            )
            assert result.exists()
            assert result.stat().st_size > 0


class TestExportUploadRoute:
    def test_export_upload_route_with_changes(self):
        revised_text = "修改后的正文内容。\n\n第二段内容。"
        changes = [
            {
                "severity": "error",
                "type": "format",
                "original": "原格式错误",
                "revised": "修正后格式",
                "reason": "不符合公文格式要求",
                "source": "GB/T 9704",
            },
            {
                "severity": "warning",
                "type": "language",
                "original": "原用语",
                "revised": "修改用语",
                "reason": "用语不够规范",
                "source": "公文规范",
            },
            {
                "severity": "suggestion",
                "type": "structure",
                "original": "原结构",
                "revised": "建议结构",
                "reason": "结构可优化",
                "source": "专家建议",
            },
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "output.docx"
            result = export_document(
                output_path=output_path,
                revised_text=revised_text,
                input_method="upload",
                changes=changes,
                doc_type="official",
            )
            assert result.exists()
            assert result.stat().st_size > 0


class TestExportEdgeCases:
    def test_export_empty_revised_text(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "output.docx"
            result = export_document(
                output_path=output_path,
                revised_text="",
                input_method="paste",
                changes=[],
                doc_type="official",
            )
            assert result.exists()
            assert result.stat().st_size > 0
