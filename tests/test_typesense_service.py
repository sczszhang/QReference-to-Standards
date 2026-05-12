"""Tests for typesense_service.py — Typesense search client."""
import pytest
from unittest.mock import patch, MagicMock

# Override conftest's autouse test_env fixture so unit tests don't need MySQL.
@pytest.fixture(autouse=True)
def test_env():
    yield

from app.services.typesense_service import (
    get_client, search, upsert_clause, delete_clause, RichSearchResult,
)

_EMBEDDING = [0.1] * 768


class TestSearch:
    def test_search_returns_results(self):
        """Mock Typesense and verify search returns formatted results with highlights."""
        mock_response = {
            "hits": [
                {
                    "document": {
                        "id": "1", "clause_number": "4.2.3",
                        "content": "高程精度要求为±0.5m",
                        "standard_code": "GB/T 7929-2017",
                        "standard_title": "地形图图式",
                        "doc_id": 1, "page_number": 12,
                    },
                    "text_match_info": {"score": 123456},
                    "highlights": [
                        {"field": "content", "snippet": "高程精度要求为<b>±0.5m</b>",
                         "indices": [4, 5, 6]},
                    ],
                }
            ],
            "found": 1,
        }

        with patch("app.services.typesense_service.get_client") as mock_get, \
             patch("app.services.vector_service.embed_text", return_value=_EMBEDDING):
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = mock_response
            mock_get.return_value = mock_client

            results = search("高程精度", top_k=5)

        assert len(results) == 1
        assert results[0].clause_id == 1
        assert results[0].clause_number == "4.2.3"
        assert results[0].highlight_snippet == "高程精度要求为<b>±0.5m</b>"
        assert results[0].score > 0

    def test_search_empty_results(self):
        """No matches -> empty list."""
        with patch("app.services.typesense_service.get_client") as mock_get, \
             patch("app.services.vector_service.embed_text", return_value=_EMBEDDING):
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.return_value = {
                "hits": [], "found": 0
            }
            mock_get.return_value = mock_client
            results = search("zzzznothingzzzz", top_k=5)
        assert results == []

    def test_search_with_doc_id(self):
        """doc_id filter passed to Typesense as filter_by."""
        with patch("app.services.typesense_service.get_client") as mock_get, \
             patch("app.services.vector_service.embed_text", return_value=_EMBEDDING):
            mock_client = MagicMock()
            mock_documents = MagicMock()
            collection_ref = MagicMock()
            collection_ref.documents = mock_documents
            collections_mock = MagicMock()
            collections_mock.__getitem__.return_value = collection_ref
            mock_client.collections = collections_mock
            mock_documents.search.return_value = {"hits": [], "found": 0}
            mock_get.return_value = mock_client
            search("高程精度", top_k=5, doc_id=1)
            call_kwargs = mock_documents.search.call_args[0][0]
            assert "filter_by" in call_kwargs
            assert "doc_id:=1" in call_kwargs["filter_by"]

    def test_search_fallback_on_connection_error(self):
        """Typesense unreachable -> return None (trigger fallback)."""
        with patch("app.services.typesense_service.get_client") as mock_get, \
             patch("app.services.vector_service.embed_text", return_value=_EMBEDDING):
            mock_client = MagicMock()
            mock_client.collections.__getitem__.return_value.documents.search.side_effect = ConnectionError("Typesense down")
            mock_get.return_value = mock_client
            result = search("高程精度", top_k=5)
            assert result is None


class TestUpsertDelete:
    def test_upsert_clause(self):
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_get.return_value = mock_client
            result = upsert_clause({
                "id": 1, "clause_number": "4.2.3", "content": "test",
                "standard_code": "GB/T 1", "standard_title": "Test",
                "doc_id": 1, "page_number": 1, "content_embedding": [0.1] * 768,
            })
            assert result is True

    def test_delete_clause(self):
        with patch("app.services.typesense_service.get_client") as mock_get:
            mock_client = MagicMock()
            mock_get.return_value = mock_client
            result = delete_clause(1)
            assert result is True
