# 测绘地理信息行业规范法规知识库 — 设计方案

## 1. 项目概述

构建一个面向测绘地理信息行业的规范与法规知识库系统，供内部人员（~30人）通过 Web 界面以自然语言检索规范条文。系统基于 Python 技术栈，部署于外网服务器，支持语义搜索和 AI 辅助总结。

## 2. 技术选型

| 模块 | 技术 | 选型理由 |
|------|------|----------|
| Web 框架 | FastAPI + Uvicorn | 异步高性能，自动生成 OpenAPI 文档，原生支持静态文件托管 |
| 数据库 | MySQL + SQLAlchemy | 生产级关系数据库，SQLAlchemy 提供连接池与 ORM 支持，测试可用 SQLite 无缝切换 |
| OCR | PaddleOCR (PP-OCRv5) | 最新版，中文识别精度进一步提升，支持更复杂的版面分析 |
| 向量模型 | shibing624/text2vec-base-chinese | 针对中文优化的 Sentence-BERT 模型，768维向量 |
| 前端 | 原生 HTML + CSS + JS | 无需构建工具，由 FastAPI 直接托管，轻量无依赖 |
| AI 总结 | DeepSeek API (可选配置) | 极低成本，仅在用户主动请求时调用 |
| 认证 | JWT Token | 轻量级认证方案，区分管理员和普通用户 |

## 3. 系统架构

### 3.1 总体架构

```
┌───────────────────────────────────────────────────────────┐
│                    用户浏览器 (Web UI)                       │
│ 搜索 / 浏览条款 / AI总结 / 文档管理                           │
└──────────────────────┬───────────────────────────────────┘
                       │ HTTPS
┌──────────────────────▼───────────────────────────────────┐
│              Nginx (反向代理 + SSL 终止)                     │
└──────────────────────┬───────────────────────────────────┘
                       │
┌──────────────────────▼───────────────────────────────────┐
│               FastAPI 应用服务 (Uvicorn)                     │
│                                                           │
│  ┌────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │
│  │文档管理 │  │ 语义搜索  │  │ AI总结   │  │ 认证管理 │   │
│  │ API    │  │ API      │  │ API      │  │ API     │   │
│  └───┬────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘   │
│      │             │             │              │          │
│  ┌───┴─────────────┴─────────────┴──────────────┴──────┐  │
│  │                 业务逻辑层                             │  │
│  │  - OCR流水线调度 / 文本后处理 / 向量索引管理              │  │
│  └────────────────────────┬────────────────────────────┘  │
│                           │                                │
│  ┌────────────────────────▼────────────────────────────┐  │
│  │                 数据访问层                            │  │
│  │  - SQLAlchemy + PyMySQL (生产)                       │  │
│  │  - SQLite via SQLAlchemy (测试)                      │  │
│  └─────────────────────────────────────────────────────┘  │
└───────────────────────────────────────────────────────────┘
```

### 3.2 数据流水线架构

```
PDF上传 → PyMuPDF(逐页渲染图片, dpi=300)
              → PaddleOCR(PP-OCRv5, 中文识别)
                  → 文本后处理(排序/合并/分段)
                      → 按条款切分(识别编号模式)
                          → text2vec 向量化
                              → MySQL 入库(文本+向量)
```

## 4. 数据处理流水线

### 4.1 PDF 解析
- 使用 `PyMuPDF` 将 PDF 每页渲染为图片
- 扫描件设置 `dpi=300` 确保 OCR 精度
- 支持批量上传多份规范文件

### 4.2 PaddleOCR 识别
- 使用 PaddleOCR PP-OCRv5 模型，`lang='ch', use_angle_cls=True`
- 利用 v5 的版面分析能力，更好地处理多栏排版和表格
- 输出每页的文字块（含文本内容及位置坐标）
- OCR 进度通过异步任务状态跟踪

### 4.3 文本后处理
- **坐标排序**: 按 y 坐标从上到下、x 坐标从左到右排序文字块
- **段落合并**: 根据 y 坐标距离阈值判断是否属于同一段落
- **条款切分**: 按编号模式（"第X条"、"X.Y.Z"、"X.Y"、"X."）切分
- **元数据提取**: 提取规范名称、编号、章节标题等

### 4.4 向量化
- 模型: `shibing624/text2vec-base-chinese`，768维
- 切分粒度: 以单个条款/段落为单元
- 每个单元生成向量并以 JSON 文本形式存入 MySQL

### 4.5 增量入库
- 支持边做边入库: 上传新 PDF 时自动流水线处理
- 不中断已有搜索服务
- 支持删除和重新索引

## 5. 数据库设计

使用 SQLAlchemy MetaData 定义表结构，自动适配 MySQL（生产）和 SQLite（测试）。

### 5.1 表定义

**users（用户表）**
```python
Column("id", Integer, primary_key=True, autoincrement=True)
Column("username", String(255), unique=True, nullable=False)
Column("password_hash", Text, nullable=False)
Column("role", String(50), nullable=False, server_default="user")
Column("created_at", DateTime, server_default=func.now())
```

**documents（规范文档表）**
```python
Column("id", Integer, primary_key=True, autoincrement=True)
Column("title", String(255), nullable=False)            # 规范名称
Column("code", String(255))                              # 规范编号 (如 GB/T 7929-2017)
Column("description", Text)                              # 规范简介
Column("filename", String(255))                          # 原始文件名
Column("file_path", Text)                                # 存储路径
Column("page_count", Integer)                            # 总页数
Column("status", String(50))                             # pending | processing | done | failed
Column("created_at", DateTime, server_default=func.now())
```

**clauses（条款表，搜索核心）**
```python
Column("id", Integer, primary_key=True, autoincrement=True)
Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
Column("clause_number", String(100))                     # 条款编号 (如 "4.2.3")
Column("title", String(255))                             # 条款标题
Column("content", Text, nullable=False)                  # 条款正文
Column("page_number", Integer)                           # 来源页码
Column("section_path", String(255))                      # 章节路径
Column("created_at", DateTime, server_default=func.now())
```

**vss_clauses（向量索引表）**
```python
Column("rowid", Integer, primary_key=True)
Column("embedding", Text, nullable=False)                # JSON 格式的向量数据
```

向量搜索采用纯 Python 余弦相似度计算，兼容所有数据库后端。

## 6. API 接口设计

### 6.1 认证

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/auth/login` | 登录，返回 JWT |
| POST | `/api/auth/register` | 注册 (仅管理员) |

### 6.2 文档管理 (仅管理员)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/documents/upload` | 上传 PDF（支持多文件） |
| GET | `/api/documents` | 文档列表 |
| GET | `/api/documents/{id}` | 文档详情 |
| GET | `/api/documents/{id}/status` | 文档处理状态 |
| DELETE | `/api/documents/{id}` | 删除文档及条款 |
| POST | `/api/documents/{id}/reindex` | 重新索引 |

### 6.3 搜索 (所有用户)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/search` | 语义搜索 |

**请求**:
```json
{
    "query": "1:500地形图的高程精度要求",
    "top_k": 10,
    "doc_id": null
}
```

**响应**:
```json
{
    "query": "1:500地形图的高程精度要求",
    "results": [
        {
            "clause_id": 1024,
            "clause_number": "4.2.3",
            "content": "1:500比例尺地形图...",
            "document": {
                "title": "1:500 1:1000 1:2000地形图图式",
                "code": "GB/T 7929-2017"
            },
            "page_number": 12,
            "score": 0.89
        }
    ],
    "total": 5
}
```

### 6.4 AI 总结 (所有用户，可选)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/ask` | AI 总结搜索结果 |

**请求**:
```json
{
    "query": "1:500地形图的高程精度要求",
    "results": [1024, 1025, 1026]
}
```

**响应**: 流式 SSE 输出总结内容。

## 7. 前端界面设计

### 7.1 页面结构

- **登录页**：账号密码登录
- **首页/搜索页**：搜索框 + 搜索结果列表 + AI 总结面板
- **文档管理页**（管理员）：规范列表、上传入口、进度跟踪

### 7.2 搜索页布局

两栏布局：
- **左栏**：搜索结果列表，按相关度排序，展示条款原文 + 来源信息
- **右栏**：AI 总结面板（点击"AI 总结"后触发）

### 7.3 交互细节

- 搜索框支持模糊输入，实时提示
- 搜索结果关键词高亮
- 每条结果显示相似度分数、规范名称/编号、页码
- AI 总结以流式方式逐句输出，提升体验
- 可复制总结内容

## 8. AI 总结设计

### 8.1 触发方式
- 仅在用户点击"AI 总结"按钮后触发
- 不自动调用，避免浪费 API 费用

### 8.2 工作流程
1. 提取当前搜索命中的 top-K 条款原文
2. 将条款内容、编号、来源规范拼成上下文
3. 调用 DeepSeek API 生成结构化总结
4. 强制要求 AI 标注每条要求对应的条款编号和规范名称
5. 流式输出结果到前端

### 8.3 成本控制
- DeepSeek API 百万 token 约 0.5-1 元
- 每次总结约消耗 2000-4000 token
- 预估每次调用成本约 0.001-0.004 元
- AI 总结为可选功能，可在配置中关闭或设置 API Key

## 9. 部署方案

### 9.1 服务器要求

| 项目 | 推荐配置 |
|------|---------|
| CPU | 4核 |
| 内存 | 8GB |
| 磁盘 | 50GB SSD |
| 系统 | Ubuntu 22.04 LTS |
| 网络 | 公网 IP + 域名 |
| Python | 3.11+ |
| MySQL | 8.0+ |

### 9.2 部署组件

- **MySQL 8.0+**: 关系数据库，存储用户、文档、条款数据
- **Nginx**: 反向代理、SSL 终止、静态资源缓存
- **Uvicorn**: ASGI 服务器，运行 FastAPI 应用
- **Supervisor/Systemd**: 进程守护

### 9.3 启动流程

```bash
# 克隆代码
git clone <repo>
cd surveying-knowledge-base

# 创建 MySQL 数据库
mysql -u root -p -e "CREATE DATABASE knowledge_base CHARACTER SET utf8mb4"

# 配置数据库连接
export DB_PASSWORD="your_password"
# Windows: `set DB_PASSWORD=your_password` (CMD) 或 `$env:DB_PASSWORD="your_password"` (PowerShell)

# 安装依赖
pip install -r requirements.txt

# 初始化数据库表
python -c "from app.database import init_db; init_db()"

# 首次运行自动下载 PaddleOCR 和 text2vec 模型

# 启动
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 9.4 Nginx 配置要点

```
server {
    listen 443 ssl;
    server_name knowledge.example.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";  # SSE 支持
        proxy_set_header Host $host;
        proxy_read_timeout 86400;  # 长轮询超时
    }

    # 大文件上传支持
    client_max_body_size 200M;
}
```

## 10. 安全设计

- JWT Token 认证，过期时间可配置
- 密码使用 bcrypt 哈希存储
- 管理员/普通用户权限分离
- 上传文件类型限制（仅 PDF）
- CSRF 防护
- HTTPS 强制
- 请求频率限制（搜索接口防滥用）

## 11. 项目结构

```
surveying-knowledge-base/
├── app/
│   ├── __init__.py
│   ├── main.py               # FastAPI 应用入口
│   ├── config.py              # 配置管理（含 MySQL 连接配置）
│   ├── database.py            # SQLAlchemy 引擎 + 表定义
│   ├── models.py              # 数据模型定义（dataclass）
│   ├── routers/
│   │   ├── auth.py            # 认证路由
│   │   ├── documents.py       # 文档管理路由
│   │   ├── search.py          # 搜索路由
│   │   └── ask.py             # AI 总结路由
│   ├── services/
│   │   ├── ocr_service.py     # PaddleOCR 服务
│   │   ├── text_processor.py  # 文本后处理
│   │   ├── vector_service.py  # 向量化服务（Python 余弦相似度）
│   │   └── llm_service.py     # AI 总结服务
│   ├── schemas/
│   │   └── schemas.py         # Pydantic 模型
│   └── static/
│       ├── index.html         # 前端首页
│       ├── login.html         # 登录页
│       ├── admin.html         # 管理页
│       ├── css/
│       │   └── style.css
│       └── js/
│           └── app.js         # 前端逻辑
├── data/
│   └── uploads/               # PDF 源文件
├── tests/
│   ├── conftest.py            # 测试夹具（SQLite 自动切换）
│   └── test_integration.py    # 集成测试
├── requirements.txt
└── README.md
```

## 12. 实施路线

### Phase 1: 核心搜索（MVP）
- FastAPI 项目骨架搭建
- 数据库设计 + 初始化（MySQL + SQLAlchemy）
- PaddleOCR 集成 + 文本后处理
- text2vec 向量化 + Python 余弦相似度搜索
- 搜索 API + 前端搜索页
- 管理员上传功能

### Phase 2: 体验增强
- AI 总结（DeepSeek API 集成）
- 搜索结果关键词高亮
- 用户认证系统
- 文档状态跟踪（OCR 进度）

### Phase 3: 生产化
- Nginx 部署 + HTTPS
- MySQL 主从 / 备份策略
- 进程守护
- 性能优化

## 13. 非功能性需求

- 单次搜索响应时间 < 1 秒
- OCR 处理速度约 2-3 秒/页（GPU 可用时更快）
- 支持 30 人并发搜索
- 支持增量导入，不影响现有数据
- 向量索引占用空间约 50MB/万条条款
