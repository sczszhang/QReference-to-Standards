# 测绘地理信息规范法规知识库

基于语义搜索的测绘规范法规知识库系统，支持 PDF 上传、GLM-OCR 识别、规则引擎后处理、语义检索、写作辅助和标书分析。

## 功能

- **PDF 文档上传**：上传扫描件或文字型 PDF/Word/Markdown，自动处理
- **GLM-OCR 识别**：基于智谱 GLM-OCR MaaS 云 API，将 PDF 页面图片转为 Markdown
- **规则引擎后处理**：全局归一化、换行断句、自然段还原、条款拆分、字段提取
- **术语库纠错**：基于测绘专业术语库对 OCR 结果进行校正
- **语义搜索**：用自然语言搜索规范条款，支持按文档类型筛选
- **Hybrid 搜索**：QMD-Py 向量 + 关键词混合检索，适应领域特定查询
- **条款结构化**：自动识别章节层级，拆分条款并建立树状结构
- **Chunk 索引**：将长文档分段为检索块，提升检索精度
- **原文展示**：条款原文展示，标注来源规范名称、编号、页码
- **AI 总结**：一键生成搜索结果的核心要求总结
- **规范目录**：按标准编号分组浏览规范总览
- **写作助手**：基于 DeepSeek 的公文写作辅助，支持文种格式、用语规范检查
- **范文管理**：上传范文文档，自动分析写作技巧并提取风格特征
- **范文风格分析**：LLM 驱动的写作技巧提取，按文体分类（讲话稿、调研报告等）
- **标书分析**：上传招标文件，自动分析投标要点、需求清单和资格条件
- **Markdown 审核**：人工审核 OCR/Markdown 结果，确认后进入结构化流程
- **反馈纠错**：用户可对 OCR 识别结果提交纠错反馈，管理员审核处理
- **图形/公式提取**：识别并存储页面中的图形、公式区域及标题
- **管理后台**：文档管理、用户管理、反馈审核、Markdown 审核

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

核心配置项（参考 `.env`）：

| 变量 | 说明 |
|------|------|
| `DB_USER` / `DB_PASSWORD` | 数据库用户密码 |
| `DB_HOST` / `DB_PORT` | 数据库主机端口，默认 `localhost:3306` |
| `DB_NAME` | 数据库名，默认 `knowledge_base` |
| `SECRET_KEY` | JWT 签名密钥（**必填**，生产环境必须修改） |
| `ZHIPU_API_KEY` | 智谱 API 密钥（GLM-OCR MaaS 模式需要） |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（写作助手、范文分析、AI 总结需要） |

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

## 文档处理流程

```
上传文档
  │
  ├─ PDF → PyMuPDF 逐页渲染为 JPEG（200 DPI）
  │       → GLM-OCR MaaS → Markdown
  │
  ├─ Word/Markdown → 直接文本提取
  │
  ├─ 规则引擎 (rule_engine.py)
  │      ├─ normalize_text() — 全半角、空格、前缀归一化
  │      ├─ segment_paragraphs() — 换行断句、自然段还原
  │      ├─ split_clauses() — 条款切分（支持中文/数字编号）
  │      └─ extract_fields() — 章节标题、条款类型、强制性提取
  │
  ├─ 术语库校验 (term_library.py)
  │
  ├─ 图形/公式提取并入库 (figures 表)
  │
  ├─ 条款结构化 (clause_splitter.py)
  │      └─ 按标题拆分 → 建立树状编号 → 写入 clauses 表
  │
  ├─ 向量化 → vss_clauses（余弦相似度搜索）
  │
  └─ Chunk 分段 → QMD-Py 混合索引
         └─ chunker.py → chunks 表 → QMD index (向量+全文)
```

## 范文风格分析

支持对上传的范文文档进行写作技巧提取。分析由 DeepSeek 驱动，按标题关键词自动归类：

| 类别 | 匹配规则 |
|------|----------|
| 讲话稿 | 标题含"在...上(的)讲话" |
| 社论 | 《求是》社论、"社论$" |
| 调研报告 | 以"深度调研"开头或"调查$"结尾 |
| 理论文章 | "体系化学理化研究阐释" |
| 学习问答 | "学习问答" 开头 |
| 学习体会 | "学习好贯彻好" 开头 |
| 文化中国 | "文化中国" 开头 |
| 卷首语 | "本期导读" 开头 |
| 人物特写 | 含"最美/时代楷模/英雄" |
| 通用理论文章 | 未匹配以上规则的文档 |

分析结果存储在 `data/writing-notes/范文写作技巧.json`，同时同步生成 `.md` 文件。

在管理后台可通过 **范文分析：增量** 和 **范文分析：全量** 按钮触发分析。

## 写作助手

基于 DeepSeek 的公文写作辅助工具，支持：

- **文种要求速查**：按公文类型（通知、报告、请示、函、纪要等）提供写作规范
- **格式规范检查**：对照 GB/T 9704-2012 检查格式
- **用语规范建议**：公文常用语速查
- **常见错误检核**：文字、用语、格式常见错误对照
- **范文写作技巧**：按文体类别提供开头方式、论证方法、语言风格等写作公式

所有知识库内容存储在 `data/writing-notes/` 目录下的 JSON 文件中，支持在线更新。

## 项目结构

```
app/
├── main.py                    # FastAPI 入口
├── config.py                  # 配置（从 .env 加载）
├── database.py                # 数据库初始化、迁移
├── models.py                  # 数据模型
├── schemas/
│   └── schemas.py             # Pydantic 请求/响应模型
├── routers/
│   ├── auth.py                # 登录/注册/JWT
│   ├── documents.py           # 文档上传、处理、CRUD、范文分析
│   ├── search.py              # 搜索接口
│   ├── ask.py                 # AI 总结接口
│   ├── catalog.py             # 规范目录
│   ├── feedback.py            # 纠错反馈
│   ├── bid.py                 # 标书分析
│   ├── writing.py             # 写作助手
│   ├── users.py               # 用户管理
│   └── dependencies.py        # 通用依赖（认证等）
├── services/
│   ├── glm_ocr_service.py     # GLM-OCR MaaS 云 API 调用
│   ├── rule_engine.py         # 规则引擎后处理流水线
│   ├── term_library.py        # 术语库加载/匹配/OCR校正
│   ├── vector_service.py      # text2vec 向量化 + 搜索
│   ├── llm_service.py         # DeepSeek LLM 调用
│   ├── rag_engine.py          # RAG 检索增强引擎
│   ├── clause_splitter.py     # 条款树状拆分
│   ├── chunker.py             # 文档分段（chunk）
│   ├── document_indexer.py    # QMD-Py 索引封装
│   ├── query_enhancer.py      # 查询增强
│   ├── context_builder.py     # 检索上下文构建
│   ├── writing_assistant.py   # 写作助手逻辑
│   ├── writing_session_manager.py  # 写作会话管理
│   ├── bid_service.py         # 标书分析服务
│   ├── bid_session_manager.py # 标书分析会话管理
│   ├── base_session_manager.py     # 会话基类
│   ├── pdf_text_extractor.py  # PDF 文本提取
│   ├── note_loader.py         # 写作知识库加载
│   ├── word_exporter.py       # Word 导出
│   └── prompts/               # LLM 提示词模板
│       └── style_presets.py   # 写作风格预设
├── static/
│   ├── index.html             # 搜索页面
│   ├── admin.html             # 管理后台
│   ├── login.html             # 登录
│   ├── css/style.css          # 样式
│   └── js/app.js              # 前端逻辑
scripts/
├── analyze_fanwen_style.py    # 范文写作技巧分析（LLM）
├── convert_notes_to_json.py   # 写作知识库格式转换
└── reprocess_docs.py          # 文档重处理工具
data/
├── writing-notes/             # 写作知识库
│   ├── 范文写作技巧.json       # 范文风格分析结果
│   ├── 范文写作技巧.md         # 同上，Markdown 格式
│   └── ... (其他笔记文件)
├── search.index               # QMD-Py 向量索引
├── term_library/              # 术语库
└── standards/                 # 标准原文缓存
```

## 搜索技术

系统使用 **QMD-Py** 混合检索方案：

- **向量搜索**：基于 Qwen3-Embedding 模型生成稠密向量，语义匹配
- **全文搜索**：内置 FTS5 全文索引，关键词精准匹配
- **混合重排**：结合向量相似度和关键词得分进行重排序
- **Chunk 级检索**：文档被分段为 400 字符的检索块，提高精度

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
- **搜索**：QMD-Py（向量 + FTS5 混合检索）
- **向量模型**：Qwen3-Embedding（本地部署）
- **LLM**：DeepSeek API（写作助手、范文分析、AI 总结）
- **规则引擎**：纯 Python 实现（无框架依赖）
- **前端**：原生 HTML + CSS + JavaScript
