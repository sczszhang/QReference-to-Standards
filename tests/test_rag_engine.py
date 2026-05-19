import pytest
from unittest.mock import Mock, patch
from app.services.rag_engine import RagEngine


def test_ask_with_mock_llm():
    engine = RagEngine()
    with patch.object(engine.indexer, 'search') as mock_search:
        mock_search.return_value = [
            Mock(document_id="GB-T-TEST-2024", text="精度指标 0.05m", score=0.95, metadata={"code": "GB/T TEST-2024"})
        ]
        with patch.object(engine, '_call_llm') as mock_llm:
            mock_llm.return_value = "根据规范，精度指标为 0.05m。"
            result = engine.ask("精度指标是多少？")

    assert "0.05m" in result["answer"]
    assert len(result["sources"]) == 1
