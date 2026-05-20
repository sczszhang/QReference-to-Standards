# 测绘地理信息规范法规知识库

基于语义搜索的测绘规范法规知识库系统，支持 PDF 上传、GLM-OCR 识别、规则引擎后处理和语义检索。

## 功能

- **PDF 规范上传**：上传扫描件或文字型 PDF，自动处理
- **GLM-OCR 识别**：基于智谱 GLM-OCR MaaS 云 API，将 PDF 页面图片转为 Markdown
- **规则引擎后处理**：全局归一化、换行断句、自然段还原、条款拆分、字段提取
- **术语库纠错**：基于测绘专业术语库对 OCR 结果进行校正
- **语义搜索**：用自然语言搜索规范条款，支持按文档筛选
- **Hybrid 搜索**：向量 + 关键词混合检索，适应领域特定查询
- **原文展示**：条款原文展示，标注来源规范名称、编号、页码
- **AI 总结**（可选）：一键生成搜索结果的核心要求总结
- **规范目录**：按标准编号分组浏览规范总览
- **反馈纠错**：用户可对 OCR 识别结果提交纠错反馈，管理员审核处理
- **图形/公式提取**：识别并存储页面中的图形、公式区域及标题

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置

```bash
# 创建配置文件
cp .env .env.local   # 或直接编辑 .env

# 修改数据库连接等配置
```

参考 `.env` 文件中的配置项：

| 变量 | 说明 |
|------|------|
| `DB_USER` / `DB_PASSWORD` | 数据库用户密码 |
| `DB_HOST` / `DB_PORT` | 数据库主机端口，默认 `localhost:3306` |
| `DB_NAME` | 数据库名，默认 `knowledge_base` |
| `SECRET_KEY` | JWT 签名密钥（**必填**，生产环境必须修改） |
| `ZHIPU_API_KEY` | 智谱 API 密钥（GLM-OCR MaaS 模式需要） |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（AI 总结功能需要，可选） |

### 3. 启动

需要运行中的 MySQL 实例（默认连接 `root@localhost:3306/knowledge_base`，utf8mb4 字符集）：

```bash
python run.py
```

打开 http://localhost:8000 即可使用。

### 4. 术语库（可选）

在 `data/term_library/term_library.json` 中配置测绘专业术语，用于 OCR 结果校正：

```json
{
  "version": "1.0",
  "terms": [
    {"term": "全站仪", "wrong_forms": ["全站议"], "category": "仪器"}
  ]
}
```

不配置术语库不影响系统运行，仅跳过 OCR 校正步骤。

## OCR 处理流程

```
PDF 上传
  │
  ├─ PyMuPDF 逐页渲染为 JPEG（200 DPI）
  │
  ├─ GLM-OCR MaaS（智谱云 API）
  │      将页面图片转为 Markdown
  │
  ├─ 规则引擎
  │      ├─ normalize_text() — 全半角、空格、前缀归一化
  │      ├─ segment_paragraphs() — 换行断句、自然段还原
  │      ├─ split_clauses() — 条款切分（支持中文/数字编号）
  │      └─ extract_fields() — 章节标题、条款类型、强制性提取
  │
  ├─ 术语库校验 (TermLibrary)
  │
  ├─ 图形/公式提取并入库 (figures 表)
  │
  └─ 向量化 → vss_clauses（余弦相似度搜索）
```

## 项目结构

```
app/
├── main.py                  # FastAPI 入口
├── config.py                # 配置（从 .env 加载）
├── database.py              # 数据库初始化、迁移
├── models.py                # 数据模型
├── schemas/
│   └── schemas.py           # Pydantic 请求/响应模型
├── routers/
│   ├── auth.py              # 登录/注册/JWT
│   ├── documents.py         # 文档上传、处理、CRUD
│   ├── search.py            # 搜索接口
│   ├── ask.py               # AI 总结接口
│   ├── catalog.py           # 规范目录
│   ├── feedback.py          # 纠错反馈
│   ├── users.py             # 用户管理
│   └── dependencies.py      # 通用依赖（认证等）
└── services/
    ├── glm_ocr_service.py   # GLM-OCR MaaS 云 API 调用
    ├── rule_engine.py       # 规则引擎后处理流水线
    ├── term_library.py      # 术语库加载/匹配/OCR校正
    ├── vector_service.py    # text2vec 向量化 + 搜索
    ├── llm_service.py       # DeepSeek AI 总结
    └── intent_service.py    # 查询意图分类
```

## 测试

测试需要运行中的 MySQL 实例以及 `knowledge_base_test` 数据库：

```bash
# 创建测试数据库（仅首次）
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS knowledge_base_test CHARACTER SET utf8mb4;"

# 运行全部测试
DB_PASSWORD=qwer1234 pytest tests/ -v
```

## 技术栈

- **后端**：FastAPI + SQLAlchemy + MySQL
- **OCR**：GLM-OCR MaaS（智谱云 API）
- **搜索**：text2vec 向量搜索 + 关键词混合排序
- **规则引擎**：纯 Python 实现（无框架依赖）
- **前端**：原生 HTML + CSS + JavaScript
