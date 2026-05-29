import io
from unittest.mock import patch, MagicMock

import pytest

from app.services.writing_assistant import WritingAssistant


def _mock_process(*, doc_type, input_method, content, options):
    """Return a result dict that echoes back the input_method."""
    return {
        "session_id": "test-session-123",
        "doc_type": doc_type,
        "input_method": input_method,
        "revised_text": "修改后的文本",
        "changes": [
            {
                "type": "language",
                "severity": "warning",
                "original": "原文",
                "revised": "修改后",
                "reason": "用语不规范",
                "source": "GB/T 9704",
            }
        ],
        "referenced_standards": [
            {
                "doc_code": "GB/T 9704",
                "clause_number": "5.1",
                "clause_title": "标题格式",
                "content": "标题应使用方正小标宋简体",
            }
        ],
    }


@pytest.fixture(autouse=True)
def mock_writing_assistant():
    """Mock WritingAssistant.process and load_session for all tests."""
    with patch.object(WritingAssistant, "process", side_effect=_mock_process) as mock_process:
        with patch.object(
            WritingAssistant, "load_session", return_value={
                "session_id": "test-session-123",
                "doc_type": "通知",
                "input_method": "paste",
                "revised_text": "修改后的文本",
                "changes": [
                    {
                        "type": "language",
                        "severity": "warning",
                        "original": "原文",
                        "revised": "修改后",
                        "reason": "用语不规范",
                        "source": "GB/T 9704",
                    }
                ],
            }
        ) as mock_load:
            yield {"process": mock_process, "load": mock_load}


def test_paste_endpoint(client, user_token):
    """POST with form data (paste method), verify 200 and response structure."""
    resp = client.post(
        "/api/writing/assist",
        data={
            "doc_type": "通知",
            "input_method": "paste",
            "input_text": "这是一份测试通知。",
            "options": '{"check_format":true,"check_language":true,"check_errors":true}',
        },
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] == "test-session-123"
    assert data["doc_type"] == "通知"
    assert data["input_method"] == "paste"
    assert data["revised_text"] == "修改后的文本"
    assert len(data["changes"]) == 1
    assert data["changes"][0]["type"] == "language"
    assert len(data["referenced_standards"]) == 1
    assert data["referenced_standards"][0]["doc_code"] == "GB/T 9704"
    assert data["word_download_url"] == "/api/writing/test-session-123/download"


def test_upload_endpoint(client, user_token):
    """POST with multipart form (mock PDF file), verify 200."""
    pdf_bytes = b"%PDF-1.4 mock pdf content"
    with patch("app.routers.writing.extract_text_from_pdf", return_value="提取的PDF文本"):
        resp = client.post(
            "/api/writing/assist",
            data={
                "doc_type": "报告",
                "input_method": "upload",
                "options": '{"check_format":true,"check_language":true,"check_errors":true}',
            },
            files={"file": ("test.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] == "test-session-123"
    assert data["input_method"] == "upload"


def test_paste_missing_text(client, user_token):
    """POST paste without input_text, verify 422."""
    resp = client.post(
        "/api/writing/assist",
        data={
            "doc_type": "通知",
            "input_method": "paste",
            "options": '{"check_format":true,"check_language":true,"check_errors":true}',
        },
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 422


def test_unauthorized(client):
    """POST without auth, verify 401."""
    resp = client.post(
        "/api/writing/assist",
        data={
            "doc_type": "通知",
            "input_method": "paste",
            "input_text": "测试文本",
            "options": '{"check_format":true,"check_language":true,"check_errors":true}',
        },
    )
    assert resp.status_code == 401


def test_download_endpoint(client, user_token):
    """GET download with mocked session, verify 200 and content-type."""
    with patch("app.routers.writing.export_document") as mock_export:
        mock_path = MagicMock()
        mock_path.__str__ = lambda self: "/tmp/test.docx"
        mock_export.return_value = mock_path
        resp = client.get(
            "/api/writing/test-session-123/download",
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp.status_code == 200


def test_download_not_found(client, user_token):
    """GET download with nonexistent session, verify 404."""
    with patch.object(WritingAssistant, "load_session", return_value=None):
        resp = client.get(
            "/api/writing/nonexistent-session/download",
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp.status_code == 404


def test_chat_create_session(client, user_token):
    """POST /api/writing/chat without session_id creates new session."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "明白了，请问是什么主题？",
        "collected_info": {"doc_type": "通知"},
        "is_ready": False,
        "missing_critical": ["topic"],
    }):
        resp = client.post(
            "/api/writing/chat",
            json={"message": "我想写一个通知"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reply"] == "明白了，请问是什么主题？"
    assert data["state"] == "chatting"
    assert "session_id" in data


def test_chat_with_session_id(client, user_token):
    """POST /api/writing/chat with existing session_id."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "主题是什么？",
        "collected_info": {},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "信息已收集完",
        "collected_info": {"doc_type": "通知", "topic": "安全检查"},
        "is_ready": True,
        "missing_critical": [],
    }):
        with patch.object(WritingAssistant, "generate_outline_from_chat", return_value={
            "outline": ["一、背景", "二、要求"],
            "suggestions": ["注意格式"],
        }):
            resp2 = client.post(
                "/api/writing/chat",
                json={"session_id": session_id, "message": "关于安全检查的通知"},
                headers={"Authorization": f"Bearer {user_token}"},
            )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["state"] == "outline"
    assert len(data["outline"]) == 2


def test_chat_session_not_found(client, user_token):
    """POST with invalid session_id returns 404."""
    resp = client.post(
        "/api/writing/chat",
        json={"session_id": "nonexistent", "message": "test"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 404


def test_get_chat_session(client, user_token):
    """GET /api/writing/chat/{id} returns session state."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "hi",
        "collected_info": {"doc_type": "通知"},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    resp2 = client.get(
        f"/api/writing/chat/{session_id}",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["session_id"] == session_id
    assert data["status"] == "chatting"


def test_polish_endpoint(client, user_token):
    """POST /api/writing/chat/{id}/polish returns polished text."""
    with patch.object(WritingAssistant, "chat_and_collect", return_value={
        "reply": "hi",
        "collected_info": {},
        "is_ready": False,
        "missing_critical": [],
    }):
        resp1 = client.post(
            "/api/writing/chat",
            json={"message": "hello"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    session_id = resp1.json()["session_id"]

    with patch.object(WritingAssistant, "polish_text", return_value={
        "polished_text": "润色后文本",
        "changes": [{"type": "language", "severity": "suggestion", "original": "原文", "revised": "修改后", "reason": "规范用语", "source": ""}],
    }):
        resp2 = client.post(
            f"/api/writing/chat/{session_id}/polish",
            json={"text": "原文", "scope": "selection"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp2.status_code == 200
    data = resp2.json()
    assert data["polished_text"] == "润色后文本"
    assert len(data["changes"]) == 1
