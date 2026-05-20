import sys
from unittest.mock import MagicMock

import pytest
from pathlib import Path

qmd = pytest.importorskip("qmd", reason="qmd not installed in current environment")


@pytest.fixture
def indexer(tmp_path):
    # conftest.py mocks sentence_transformers globally; restore the real
    # module so QMD can load an actual embedding model.
    if isinstance(sys.modules.get("sentence_transformers"), MagicMock):
        del sys.modules["sentence_transformers"]
    import sentence_transformers  # noqa: F401

    # Patch QMD to use a locally cached embedding model so tests work
    # without HuggingFace network access.
    from qmd.core.embedding import Embedder
    from pathlib import Path as _Path

    hf_cache = _Path.home() / ".cache" / "huggingface" / "hub"
    model_dir = hf_cache / "models--shibing624--text2vec-base-chinese"
    if model_dir.exists():
        ref = (model_dir / "refs" / "main").read_text().strip()
        snap_dir = model_dir / "snapshots" / ref
        Embedder.MODEL_NAME = str(snap_dir)
        Embedder.DIM = 768

    from app.services.document_indexer import DocumentIndexer

    db_path = tmp_path / "test.index"
    return DocumentIndexer(db_path)


def test_index_and_search(indexer, tmp_path):
    md_path = tmp_path / "test.md"
    md_path.write_text("# 测试规范\n\n## 4.1 精度指标\n\n点位中误差不应大于 0.05m。", encoding="utf-8")

    indexer.index_document("GB-T-TEST-2024", md_path, {"title": "测试规范"})
    results = indexer.search("精度指标", top_k=5, rerank=False)

    assert len(results) > 0
    assert "精度" in results[0].text
