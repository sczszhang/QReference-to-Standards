"""Tests for Pydantic schemas."""

import pytest
from pydantic import ValidationError

from app.schemas.schemas import (
    WritingRequest,
    WritingResponse,
    WritingOptions,
    ChangeItem,
    StandardRef,
)


# ── WritingRequest ──

class TestWritingRequest:
    def test_valid_paste_request(self):
        req = WritingRequest(
            doc_type="report",
            input_method="paste",
            input_text="This is the document text.",
        )
        assert req.doc_type == "report"
        assert req.input_method == "paste"
        assert req.input_text == "This is the document text."
        assert req.options.check_format is True
        assert req.options.check_language is True
        assert req.options.check_errors is True

    def test_valid_upload_request(self):
        req = WritingRequest(
            doc_type="contract",
            input_method="upload",
        )
        assert req.doc_type == "contract"
        assert req.input_method == "upload"
        assert req.input_text is None

    def test_invalid_doc_type(self):
        with pytest.raises(ValidationError) as exc_info:
            WritingRequest(
                doc_type="",
                input_method="paste",
                input_text="Some text.",
            )
        assert "doc_type" in str(exc_info.value)

    def test_paste_requires_input_text(self):
        with pytest.raises(ValidationError) as exc_info:
            WritingRequest(
                doc_type="memo",
                input_method="paste",
            )
        assert "input_text" in str(exc_info.value)


# ── WritingResponse ──

class TestWritingResponse:
    def test_response_structure(self):
        response = WritingResponse(
            session_id="sess-123",
            doc_type="report",
            input_method="paste",
            revised_text="Revised document text.",
            changes=[
                ChangeItem(
                    type="format",
                    severity="warning",
                    original="old",
                    revised="new",
                    reason="formatting issue",
                    source="manual",
                )
            ],
            referenced_standards=[
                StandardRef(
                    doc_code="GB/T 1.1",
                    clause_number="5.2",
                    clause_title="Title",
                    content="Standard content.",
                )
            ],
            word_download_url="/api/download/sess-123",
        )
        assert response.session_id == "sess-123"
        assert response.doc_type == "report"
        assert response.input_method == "paste"
        assert response.revised_text == "Revised document text."
        assert len(response.changes) == 1
        assert response.changes[0].type == "format"
        assert len(response.referenced_standards) == 1
        assert response.referenced_standards[0].doc_code == "GB/T 1.1"
        assert response.word_download_url == "/api/download/sess-123"


# ── ChangeItem ──

class TestChangeItem:
    def test_valid_severity_values(self):
        for severity in ("error", "warning", "suggestion"):
            item = ChangeItem(
                type="format",
                severity=severity,
                original="x",
                revised="y",
                reason="reason",
                source="source",
            )
            assert item.severity == severity

    def test_invalid_severity(self):
        with pytest.raises(ValidationError) as exc_info:
            ChangeItem(
                type="format",
                severity="critical",
                original="x",
                revised="y",
                reason="reason",
                source="source",
            )
        assert "severity" in str(exc_info.value)
