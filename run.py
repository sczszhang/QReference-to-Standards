"""启动脚本 — 配置从 .env 自动加载，仅处理动态路径初始化。"""
import sys
from pathlib import Path

# 确保术语库目录存在
Path(__file__).parent.joinpath("data/term_library").mkdir(parents=True, exist_ok=True)

import uvicorn

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
