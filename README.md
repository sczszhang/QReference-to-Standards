# 测绘地理信息规范法规知识库

基于语义搜索的测绘规范法规知识库系统，支持 PDF 上传、OCR 识别、语义检索和 AI 辅助总结。

## 功能

- **PDF 规范上传**：上传扫描件 PDF，自动 OCR 识别和索引
- **语义搜索**：用自然语言搜索规范条款，支持按文档筛选
- **原文展示**：直接展示条款原文，标注来源规范名称、编号、页码
- **AI 总结**（可选）：一键生成搜索结果的核心要求总结

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置并启动

需要运行中的 MySQL 实例（默认连接 `root:qwer1234@localhost:3306/knowledge_base`），启动时自动创建表和索引：

```bash
# 直接启动（使用 run.py 中的默认配置）
python run.py

# 或通过环境变量自定义 MySQL 连接
set DB_USER=root
set DB_PASSWORD=qwer1234
set DB_HOST=localhost
set DB_PORT=3306
set DB_NAME=knowledge_base

set SECRET_KEY="f274b2d9058794e1669fd223062ca504ef7a0e2343964114808bb72c367d0b5b"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

首次启动会自动下载 PaddleOCR 和 text2vec 模型（约 500MB），请耐心等待。

打开 http://localhost:8000 即可使用。

## 配置

| 环境变量 | 说明 |
|---------|------|
| `DATABASE_URL` | 数据库连接 URL（默认由 DB_* 变量拼接） |
| `DB_USER` | 数据库用户名，默认 `root` |
| `DB_PASSWORD` | 数据库密码 |
| `DB_HOST` | 数据库主机，默认 `localhost` |
| `DB_PORT` | 数据库端口，默认 `3306` |
| `DB_NAME` | 数据库名，默认 `knowledge_base` |
| `SECRET_KEY` | JWT 签名密钥（**必填**，生产环境必须修改） |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（AI 总结功能需要） |

## 测试

测试需要运行中的 MySQL 实例以及 `knowledge_base_test` 数据库：

```bash
# 创建测试数据库（仅首次）
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS knowledge_base_test CHARACTER SET utf8mb4;"

pip install pytest pytest-asyncio
pytest tests/
```

## 技术栈

- **后端**：FastAPI + SQLAlchemy + MySQL
- **OCR**：PaddleOCR (PP-OCRv5)
- **向量模型**：shibing624/text2vec-base-chinese
- **前端**：原生 HTML + CSS + JavaScript
