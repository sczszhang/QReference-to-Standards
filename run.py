"""启动脚本 — 默认使用 MySQL 数据库，直接设置数据库和 JWT 配置。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# ── CUDA kernel cache 持久化（避免每次启动都重新 JIT 编译）──
_cuda_cache_dir = Path(__file__).parent / "data" / "cuda_kernel_cache"
_cuda_cache_dir.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("CUDA_CACHE_PATH", str(_cuda_cache_dir))
os.environ.setdefault("CUDA_CACHE_MAXSIZE", str(2 * 1024 * 1024 * 1024))  # 2 GB

# ── cuDNN 算法搜索: HEURISTIC 而非 EXHAUSTIVE（第一次加载仍慢，但不会每次穷举）──
os.environ.setdefault("CUDNN_ALGO_SEARCH", "HEURISTIC")

# ── PaddlePaddle oneDNN 兼容性开关（PP-OCRv4 / PP-StructureV3 需要）──
os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")

# ── MySQL 配置（可通过环境变量覆盖）──
os.environ.setdefault("DB_USER", "root")
os.environ.setdefault("DB_PASSWORD", "qwer1234")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "3306")
os.environ.setdefault("DB_NAME", "knowledge_base")

# ── JWT 密钥（生产环境务必设置）──
os.environ.setdefault("SECRET_KEY", "f274b2d9058794e1669fd223062ca504ef7a0e2343964114808bb72c367d0b5b")

# ── 向量模型离线模式（防止首次请求时联网下载挂死）──
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

# ── PaddlePaddle GPU 显存比例（0~1，剩余留给 PP-Structure 布局分析）──
os.environ.setdefault("PADDLE_GPU_MEMORY_FRACTION", "0.5")

# ── Typesense 搜索服务（可选，不配置则走向量搜索回退）──
os.environ.setdefault("TYPESENSE_HOST", "localhost")
os.environ.setdefault("TYPESENSE_PORT", "8108")
os.environ.setdefault("TYPESENSE_PROTOCOL", "http")
os.environ.setdefault("TYPESENSE_API_KEY", "xyz")
os.environ.setdefault("TYPESENSE_COLLECTION", "clauses")

# ── DeepSeek API（可选，不配置则 AI 摘要不可用）──
os.environ.setdefault("DEEPSEEK_API_KEY", "sk-ed15e0b1193449958544e4abb8937288")

# ── 确保术语库目录存在──
_term_lib_dir = Path(__file__).parent / "data" / "term_library"
_term_lib_dir.mkdir(parents=True, exist_ok=True)

import uvicorn

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
