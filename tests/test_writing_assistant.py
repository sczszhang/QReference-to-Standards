"""Tests for app.services.writing_assistant."""

import json
import pytest
from unittest.mock import Mock, patch

from app.services.writing_assistant import WritingAssistant


@pytest.fixture
def assistant():
    return WritingAssistant()


@pytest.fixture
def mock_llm_response():
    return {
        "revised_text": "修改后的通知文本。",
        "changes": [
            {
                "type": "language",
                "original": "请尽快处理",
                "suggestion": "请予处理",
                "reason": "公文用语应规范",
            },
            {
                "type": "content",
                "original": "关于xxx的通知",
                "suggestion": "关于xxx的通知",
                "reason": "标题应准确",
            },
        ],
        "referenced_standards": [
            {
                "doc_code": "GB/T 9704",
                "clause_number": "5.2",
                "clause_title": "标题",
                "text": "标题应当准确简要地概括公文的主要内容",
            }
        ],
    }


@pytest.fixture
def mock_llm_with_format_change():
    return {
        "revised_text": "修改后的通知文本。",
        "changes": [
            {
                "type": "format",
                "original": "标题未居中",
                "suggestion": "标题居中",
                "reason": "格式规范要求标题居中",
            },
            {
                "type": "language",
                "original": "请尽快处理",
                "suggestion": "请予处理",
                "reason": "公文用语应规范",
            },
        ],
        "referenced_standards": [],
    }


class TestBuildStandardQuery:
    def test_query_contains_doc_type(self, assistant):
        query = assistant._build_standard_query("通知", {}, {})
        assert "通知" in query

    def test_query_contains_relevant_keywords(self, assistant):
        query = assistant._build_standard_query(
            "报告",
            {"check_format": True, "check_language": True, "check_errors": True},
            {"errors": "常见错误示例"},
        )
        assert "报告" in query
        assert "格式" in query
        assert "用语" in query
        assert "常见错误" in query


@pytest.mark.asyncio
class TestProcessPaste:
    async def test_process_paste_returns_revised_text_and_changes(
        self, assistant, mock_llm_response
    ):
        with patch.object(
            assistant.indexer, "search_chunks", return_value=[]
        ) as mock_search:
            with patch(
                "httpx.AsyncClient.post"
            ) as mock_post:
                mock_response = Mock()
                mock_response.status_code = 200
                mock_response.json.return_value = {
                    "choices": [
                        {"message": {"content": json.dumps(mock_llm_response)}}
                    ]
                }
                mock_post.return_value = mock_response

                result = await assistant.process(
                    doc_type="通知",
                    input_method="paste",
                    content="请尽快处理此事。",
                    options={
                        "check_format": True,
                        "check_language": True,
                        "check_errors": True,
                    },
                )

        assert "session_id" in result
        assert result["revised_text"] == "修改后的通知文本。"
        assert len(result["changes"]) == 2
        mock_search.assert_called_once()


@pytest.mark.asyncio
class TestProcessUpload:
    async def test_process_upload_includes_format_changes(
        self, assistant, mock_llm_with_format_change
    ):
        with patch.object(assistant.indexer, "search_chunks", return_value=[]):
            with patch("httpx.AsyncClient.post") as mock_post:
                mock_response = Mock()
                mock_response.status_code = 200
                mock_response.json.return_value = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(mock_llm_with_format_change)
                            }
                        }
                    ]
                }
                mock_post.return_value = mock_response

                result = await assistant.process(
                    doc_type="通知",
                    input_method="upload",
                    content="请尽快处理此事。",
                    options={
                        "check_format": True,
                        "check_language": True,
                        "check_errors": True,
                    },
                )

        format_changes = [c for c in result["changes"] if c["type"] == "format"]
        assert len(format_changes) == 1
        assert format_changes[0]["original"] == "标题未居中"


@pytest.mark.asyncio
class TestProcessNoApiKey:
    async def test_process_returns_fallback_when_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.process(
                doc_type="通知",
                input_method="paste",
                content="请尽快处理此事。",
                options={},
            )

        assert "fallback_message" in result
        assert "AI 功能未配置" in result["fallback_message"]
        assert result["revised_text"] == "请尽快处理此事。"
        assert result["changes"] == []
        assert result["referenced_standards"] == []


@pytest.mark.asyncio
class TestStandardRetrieval:
    async def test_standards_passed_through_and_included(
        self, assistant, mock_llm_response
    ):
        standard_chunks = [
            {
                "doc_code": "GB/T 9704",
                "clause_number": "5.2",
                "clause_title": "标题",
                "text": "标题应当准确简要地概括公文的主要内容",
                "score": 0.95,
            }
        ]

        with patch.object(
            assistant.indexer, "search_chunks", return_value=standard_chunks
        ) as mock_search:
            with patch("httpx.AsyncClient.post") as mock_post:
                mock_response = Mock()
                mock_response.status_code = 200
                mock_response.json.return_value = {
                    "choices": [
                        {"message": {"content": json.dumps(mock_llm_response)}}
                    ]
                }
                mock_post.return_value = mock_response

                result = await assistant.process(
                    doc_type="通知",
                    input_method="paste",
                    content="关于xxx的通知",
                    options={"check_format": True},
                )

        mock_search.assert_called_once()
        assert len(result["referenced_standards"]) == 1
        assert result["referenced_standards"][0]["doc_code"] == "GB/T 9704"


@pytest.mark.asyncio
class TestPasteFiltersFormatChanges:
    async def test_paste_filters_out_format_changes(self, assistant, mock_llm_with_format_change):
        with patch.object(assistant.indexer, "search_chunks", return_value=[]):
            with patch("httpx.AsyncClient.post") as mock_post:
                mock_response = Mock()
                mock_response.status_code = 200
                mock_response.json.return_value = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(mock_llm_with_format_change)
                            }
                        }
                    ]
                }
                mock_post.return_value = mock_response

                result = await assistant.process(
                    doc_type="通知",
                    input_method="paste",
                    content="请尽快处理此事。",
                    options={
                        "check_format": True,
                        "check_language": True,
                        "check_errors": True,
                    },
                )

        format_changes = [c for c in result["changes"] if c["type"] == "format"]
        assert len(format_changes) == 0
        language_changes = [c for c in result["changes"] if c["type"] == "language"]
        assert len(language_changes) == 1


@pytest.mark.asyncio
class TestChatAndCollect:
    async def test_chat_returns_reply_and_collected_info(self, assistant):
        mock_response = {
            "reply": "明白了，请问是什么主题？",
            "collected_info": {"doc_type": "通知"},
            "is_ready": False,
            "missing_critical": ["topic"],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_response)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "我想写一个通知"}],
                collected_info={},
            )

        assert result["reply"] == "明白了，请问是什么主题？"
        assert result["collected_info"]["doc_type"] == "通知"
        assert result["is_ready"] is False

    async def test_chat_ready_when_info_complete(self, assistant):
        mock_response = {
            "reply": "信息已收集完整，正在生成提纲...",
            "collected_info": {"doc_type": "通知", "topic": "安全检查"},
            "is_ready": True,
            "missing_critical": [],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_response)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "写个安全检查通知"}],
                collected_info={"doc_type": "通知", "topic": "安全检查"},
            )

        assert result["is_ready"] is True

    async def test_chat_fallback_when_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.chat_and_collect(
                messages=[{"role": "user", "content": "test"}],
                collected_info={},
            )
        assert "未配置" in result["reply"]


@pytest.mark.asyncio
class TestPolishText:
    async def test_polish_returns_revised_text(self, assistant):
        mock_result = {
            "polished_text": "请各单位认真贯彻执行。",
            "changes": [
                {
                    "type": "language",
                    "original": "请各单位认真执行",
                    "revised": "请各单位认真贯彻执行",
                    "reason": "公文常用表述",
                }
            ],
        }
        with patch("httpx.AsyncClient.post") as mock_post:
            mock_resp = Mock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps(mock_result)}}]
            }
            mock_post.return_value = mock_resp

            result = await assistant.polish_text("请各单位认真执行")

        assert result["polished_text"] == "请各单位认真贯彻执行。"
        assert len(result["changes"]) == 1
        assert result["changes"][0]["original"] == "请各单位认真执行"

    async def test_polish_fallback_when_no_api_key(self, assistant):
        with patch("app.services.writing_assistant.config.DEEPSEEK_API_KEY", None):
            result = await assistant.polish_text("test")
        assert result["polished_text"] == "test"
        assert "未配置" in result.get("fallback_message", "")
