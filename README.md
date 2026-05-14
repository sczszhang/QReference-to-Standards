# 测绘地理信息规范法规知识库

基于语义搜索的测绘规范法规知识库系统，支持 PDF 上传、OCR 识别、布局分析、规则引擎后处理和语义检索。

## 功能

- **PDF 规范上传**：上传扫描件或文字型 PDF，自动检测 PDF 类型，分流 OCR / 文本提取
- **布局分析**：识别页面中的文本、标题、表格、公式、图形区域
- **规则引擎后处理**：全局归一化、换行断句、自然段还原、条款拆分、字段提取
- **术语库纠错**：基于测绘专业术语库对 OCR 结果进行校正
- **语义搜索**：用自然语言搜索规范条款，支持按文档筛选
- **Hybrid 搜索**（可选）：配置 Typesense 后启用向量 + 关键词混合检索
- **原文展示**：直接展示条款原文，标注来源规范名称、编号、页码
- **AI 总结**（可选）：一键生成搜索结果的核心要求总结

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置并启动

需要运行中的 MySQL 实例（默认连接 `root:qwer1234@localhost:3306/knowledge_base`）：
- MySQL 8.0+ 推荐，需支持 utf8mb4 字符集

```bash
# 直接启动（使用 run.py 中的默认配置）
python run.py

# 或通过环境变量自定义
set DB_USER=root
set DB_PASSWORD=qwer1234
set DB_HOST=localhost
set DB_PORT=3306
set DB_NAME=knowledge_base

set SECRET_KEY="your-secret-key"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

首次启动会自动下载 PaddleOCR、PP-StructureV3 和 text2vec 模型（约 1GB），请耐心等待。

打开 http://localhost:8000 即可使用。

### 3. 术语库（可选）

在 `data/term_library/term_library.json` 中配置测绘专业术语，用于 OCR 结果校正：

```json
{
  "version": "1.0",
  "terms": [
    {"term": "全站仪", "wrong_forms": ["全站议"], "category": "仪器"},
    {"term": "伸缩尺", "wrong_forms": ["仲缩尺", "申缩尺"], "category": "工具"}
  ]
}
```

不配置术语库不影响系统运行，仅跳过 OCR 校正步骤。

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
| `PADDLE_GPU_MEMORY_FRACTION` | Paddle GPU 显存比例，默认 `0.5`，其余留作布局分析 |
| `TYPESENSE_HOST` | Typesense 主机，默认 `localhost` |
| `TYPESENSE_PORT` | Typesense 端口，默认 `8108` |
| `TYPESENSE_PROTOCOL` | Typesense 协议，默认 `http` |
| `TYPESENSE_API_KEY` | Typesense API 密钥，默认 `xyz` |
| `TYPESENSE_COLLECTION` | Typesense 集合名，默认 `clauses` |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（AI 总结功能需要） |

## OCR 处理流程

```
PDF 上传
  │
  ├─ detect_pdf_type() ── 文字型 / 扫描件 / 混合型判别
  │
  ├─ [text]  PyMuPDF 提取文本 → _extract_text_blocks()
  │
  ├─ [scanned/mixed]  paddle_worker 子进程
  │      │  PP-OCRv4 (文字识别)
  │      │  PP-StructureV3 (布局分析)
  │      └─ JSON 行协议通信，每 N 页自动重启释放 GPU 缓存
  │
  ├─ 干扰项去除（页眉/页脚/页码/标准编号）
  ├─ 规则引擎
  │      ├─ normalize_text() — 全半角、空格、前缀归一化
  │      ├─ segment_paragraphs() — 换行断句、自然段还原
  │      └─ split_clauses() — 条款切分（支持中文/数字编号）
  ├─ 术语库校验 (TermLibrary)
  ├─ 图形/表格/公式提取并入库
  └─ 向量化 → vss_clauses ( + Typesense 同步，可选 )
```

## 项目结构

```
app/
├── main.py                  # FastAPI 入口
├── config.py                # 配置（DB / JWT / OCR / Typesense）
├── database.py              # 数据库初始化、迁移
├── models.py                # 数据模型（Document / Clause）
├── schemas/                 # Pydantic 请求/响应模型
├── routers/
│   ├── documents.py         # 文档上传、处理、CRUD
│   ├── search.py            # 搜索接口
│   ├── auth.py              # 登录/注册/JWT
│   └── ...
└── services/
    ├── ocr_service.py       # OCR 统一入口（PDF类型检测、子进程管理）
    ├── paddle_worker.py     # Paddle 隔离子进程（OCR + 布局分析）
    ├── rule_engine.py       # 规则引擎后处理流水线
    ├── term_library.py      # 术语库加载/匹配/OCR校正
    ├── text_processor.py    # 文本块排序、段落合并、Markdown 组装
    ├── vector_service.py    # text2vec 向量化
    ├── typesense_service.py # Typesense 混合搜索
    └── intent_service.py    # 查询意图分类
```

## 测试

测试需要运行中的 MySQL 实例以及 `knowledge_base_test` 数据库：

```bash
# 创建测试数据库（仅首次）
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS knowledge_base_test CHARACTER SET utf8mb4;"

# 运行全部测试
set DB_PASSWORD=qwer1234
pytest tests/ -v
```

## 技术栈

- **后端**：FastAPI + SQLAlchemy + MySQL
- **OCR**：PaddleOCR (PP-OCRv4) + PP-StructureV3（布局分析）
- **搜索**：text2vec 向量搜索 / Typesense 混合搜索（可选）
- **规则引擎**：纯 Python 实现（无框架依赖）
- **前端**：原生 HTML + CSS + JavaScript
