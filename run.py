"""启动脚本 — 默认使用 MySQL 数据库，直接设置数据库和 JWT 配置。"""
import os
import sys

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# ── PaddlePaddle oneDNN 兼容性开关（PP-Structure 布局分析需要）──
os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")

# ── MySQL 配置（可通过环境变量覆盖）──
os.environ.setdefault("DB_USER", "root")
os.environ.setdefault("DB_PASSWORD", "qwer1234")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "3306")
os.environ.setdefault("DB_NAME", "knowledge_base")

# ── JWT 密钥（生产环境务必修改）──
os.environ.setdefault("SECRET_KEY", "f274b2d9058794e1669fd223062ca504ef7a0e2343964114808bb72c367d0b5b")

# ── 向量模型离线模式（防止首次请求时联网下载挂死）──
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

# ── DeepSeek API（可选）──
os.environ.setdefault("DEEPSEEK_API_KEY", "sk-ed15e0b1193449958544e4abb8937288")

import uvicorn

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
