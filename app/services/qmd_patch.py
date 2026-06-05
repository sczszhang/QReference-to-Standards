"""Patch QMD to use locally downloaded Qwen3-Embedding model from ModelScope.

Must be imported BEFORE any qmd module to take effect.
"""

import os
from pathlib import Path


def patch_qmd_embedder():
    """Patch QMD's Embedder to use locally cached Qwen3-Embedding-0.6B.

    The model is downloaded from ModelScope (since HuggingFace is not accessible).
    On Windows, ModelScope replaces '.' with '___' in directory names, so we
    look for the actual download directory.
    """
    hf_cache = Path.home() / ".cache" / "huggingface" / "hub" / "Qwen"
    if not hf_cache.exists():
        return False

    # Find the actual model directory (ModelScope may rename it on Windows)
    model_dir = None
    for entry in hf_cache.iterdir():
        if entry.is_dir() and "Qwen3-Embedding" in entry.name:
            # Verify it has the required files
            if (entry / "model.safetensors").exists():
                model_dir = entry
                break

    if model_dir is None:
        return False

    try:
        from qmd.core.embedding import Embedder

        Embedder.MODEL_NAME = str(model_dir)
        Embedder.DIM = 1024
        # Qwen3 models require trust_remote_code
        if hasattr(Embedder, "TRUST_REMOTE_CODE"):
            Embedder.TRUST_REMOTE_CODE = True
        return True
    except ImportError:
        return False



def _find_cached_model(name_fragment: str) -> Path | None:
    """Find a locally cached model dir by name fragment."""
    hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
    if not hf_cache.exists():
        return None
    for org_dir in hf_cache.iterdir():
        if not org_dir.is_dir():
            continue
        for model_dir in org_dir.iterdir():
            if model_dir.is_dir() and name_fragment in model_dir.name:
                if (model_dir / "model.safetensors").exists():
                    return model_dir
    return None


def patch_qmd_reranker():
    """Point Reranker to the locally cached model path.

    QMD's built-in Reranker._load() already uses AutoModelForCausalLM (the
    correct architecture for Qwen3-Reranker-0.6B) and checks the same local
    path.  We just set MODEL_NAME so the fallback in _load() is authoratative.
    """
    try:
        from qmd.core.rerank import Reranker

        model_dir = _find_cached_model("Reranker")
        if model_dir is not None:
            Reranker.MODEL_NAME = str(model_dir)
    except ImportError:
        pass


# Auto-patch on import
patch_qmd_embedder()
patch_qmd_reranker()

