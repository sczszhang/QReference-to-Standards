# OCR 模块独立化与 QMD 搜索重构设计

## 背景与目标

当前系统使用 text2vec 向量搜索 + 关键词混合搜索，结果召回质量有限，难以支撑 AI 综合问答。本设计将 OCR 流水线解耦为独立模块，引入 QMD-Py 混合搜索引擎替换现有向量搜索，新增 RAG 问答能力，并支持多人协同审核规范文档。

## 架构概览

```
┌─────────────────────────────────────────────────────────────┐
│                        FastAPI App                          │
├─────────────┬─────────────┬─────────────┬─────────────────┤
│  /api/auth  │ /api/upload │ /api/search │   /api/ask      │
│  /api/users │  (async)    │  (QMD)      │   (RAG)         │
└─────────────┴──────┬──────┴──────┬──────┴─────────────────┘
                     │             │
            ┌────────▼─────────┐  ▼
            │   OcrPipeline    │ QMD-Py Collection
            │  (状态机驱动)     │  (BM25 + 向量 + 重排序)
            └────────┬─────────┘
                     │
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   ┌─────────┐ ┌──────────┐ ┌──────────┐
   │  PyMuPDF │ │ GLM-OCR  │ │ RuleEngine│
   │ 渲染图片  │ │  → Markdown│ │ 章节拆分  │
   └─────────┘ └──────────┘ └──────────┘
                     │
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   ┌─────────┐ ┌──────────┐ ┌──────────┐
   │data/    │ │ MySQL    │ │ QMD      │
   │standards│ │ clauses  │ │ SQLite   │
   │  .md    │ │ (元数据)  │ │ (索引)   │
   └─────────┘ └──────────┘ └──────────┘
```

## OCR 流水线（OcrPipeline）

### 状态机

```
pending → processing → markdown_ready → splitting → reviewing → indexed
            │                 │              │            │          │
            └─ 失败 → failed  └─ 失败 → failed  └─ 失败 → failed   │
                                                                   │
                                          ←← 审核驳回 ←←←←←←←←←←←←┘
```

### 阶段说明

| 阶段 | 说明 | 失败处理 |
|------|------|---------|
| processing | PyMuPDF 渲染 + GLM-OCR 识别 | 重试 3 次，指数退避 |
| markdown_ready | Markdown 文件已写入 `data/standards/` | 管理员可手动编辑后重新拆分 |
| splitting | RuleEngine 解析章节结构，写入 clauses 表 | 返回上一状态调整 |
| reviewing | 多人协同审核中 | 驳回可返回 splitting |
| indexed | 审核通过，QMD 索引完成 | — |

### 文件输出

- **原始 PDF**：`data/uploads/{doc_id}_{filename}.pdf`
- **页面图片**：`data/page_images/{doc_id}/page_001.jpg`
- **Markdown 源文档**：`data/standards/{normalized_code}/{normalized_code}.md`
- **章节元数据**：`data/standards/{normalized_code}/{normalized_code}.json`

### 标准编号规范化

```python
def normalize_code(code: str) -> str:
    return code.replace('/', '-').replace(' ', '').replace('\\', '-')
```

示例：`GB/T 12345-2020` → `GB-T-12345-2020`

## 数据库 Schema

### 修改现有表

```sql
-- documents 扩展
ALTER TABLE documents ADD COLUMN code_normalized VARCHAR(100);
ALTER TABLE documents ADD COLUMN md_path VARCHAR(500);
ALTER TABLE documents ADD COLUMN review_state VARCHAR(20) DEFAULT 'pending';
ALTER TABLE documents ADD COLUMN indexed_at DATETIME;
```

### 新增表

```sql
-- 图片/表格/公式元数据（替代现有 figures 表）
CREATE TABLE standard_assets (
    id INT PRIMARY KEY AUTO_INCREMENT,
    doc_id INT NOT NULL,
    asset_type ENUM('figure', 'table', 'equation') NOT NULL,
    local_id VARCHAR(50) NOT NULL,        -- 如 "fig_4_1", "table_3_2"
    caption VARCHAR(500),
    content TEXT,                          -- 表格(JSON)或公式(LaTeX)
    image_path VARCHAR(500),               -- 图片文件路径
    page_number INT,
    bbox_json TEXT,
    created_at DATETIME DEFAULT NOW()
);

-- 章节级审核状态
CREATE TABLE clause_reviews (
    id INT PRIMARY KEY AUTO_INCREMENT,
    clause_id INT NOT NULL,
    reviewer_id INT,
    status ENUM('pending','passed','rejected','uncertain') DEFAULT 'pending',
    started_at DATETIME,
    completed_at DATETIME,
    version INT DEFAULT 1,                 -- 乐观锁
    UNIQUE KEY uk_clause (clause_id)
);

-- 审核批注
CREATE TABLE review_comments (
    id INT PRIMARY KEY AUTO_INCREMENT,
    clause_id INT NOT NULL,
    reviewer_id INT NOT NULL,
    comment_type ENUM('inline','general') DEFAULT 'general',
    target_text VARCHAR(500),
    suggestion TEXT,
    resolved BOOLEAN DEFAULT FALSE,
    created_at DATETIME DEFAULT NOW()
);

-- 审核操作日志
CREATE TABLE review_audit_log (
    id INT PRIMARY KEY AUTO_INCREMENT,
    doc_id INT NOT NULL,
    clause_id INT,
    actor_id INT NOT NULL,
    action VARCHAR(50) NOT NULL,
    old_status VARCHAR(20),
    new_status VARCHAR(20),
    note TEXT,
    created_at DATETIME DEFAULT NOW()
);

-- OCR 处理日志
CREATE TABLE ocr_jobs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    doc_id INT NOT NULL,
    stage VARCHAR(30) NOT NULL,
    status ENUM('running', 'success', 'failed') NOT NULL,
    error_message TEXT,
    started_at DATETIME,
    completed_at DATETIME
);
```

## API 设计

### 上传与处理

```
POST /api/upload
→ {doc_id, status: "pending"}

POST /api/documents/{id}/process
→ {job_id, status: "processing"}

GET /api/documents/{id}/status
→ {
    doc_id,
    status,              -- pending/processing/markdown_ready/splitting/reviewing/indexed/failed
    progress_percent,
    current_stage,
    error_message
}
```

### 搜索（QMD 替换现有搜索）

```
POST /api/search
Body: {query: "1:500 地形图精度指标", top_k: 10, doc_code?: "GB/T 12345"}

→ {
    query: "1:500 地形图精度指标",
    results: [
        {
            doc_code: "GB/T 12345-2020",
            doc_title: "工程测量规范",
            clause_number: "4.2.1",
            content: "1:500 地形图平面点位中误差不应大于 0.05m...",
            score: 0.92,
            page_number: 15,
            assets: [
                {type: "table", local_id: "table_3_1", caption: "精度指标表", content: "..."}
            ]
        }
    ]
}
```

### AI 问答（新增）

```
POST /api/ask
Body: {question: "1:500 地形图的精度要求是什么？"}

→ {
    question: "1:500 地形图的精度要求是什么？",
    answer: "根据《工程测量规范》(GB/T 12345-2020) 第 4.2.1 条...",
    sources: [
        {
            doc_code: "GB/T 12345-2020",
            clause_number: "4.2.1",
            content: "1:500 地形图平面点位中误差...",
            score: 0.92
        }
    ],
    referenced_assets: [
        {type: "table", caption: "精度指标表", content: "| 等级 | 中误差 |..."}
    ]
}
```

### 协同审核

```
POST /api/documents/{id}/assign
Body: {reviewer_ids: [2, 3], strategy: "chapter_split"}

GET /api/documents/{id}/review-board

POST /api/clauses/{id}/lock
→ {success: true, expires_at: "..."}

POST /api/clauses/{id}/heartbeat

PUT /api/clauses/{id}/content
Body: {content: "...", version: 3}

POST /api/clauses/{id}/review
Body: {status: "passed", note: "内容准确"}

POST /api/clauses/{id}/comment
Body: {type: "inline", target_text: "...", suggestion: "..."}

POST /api/documents/{id}/finalize
```

## QMD 索引策略

- **索引目标**：`data/standards/` 目录下的所有 Markdown 文件
- **分块策略**：按二级标题（`## 4.2 平面控制测量`）切分 chunk
- **元数据**：每个 chunk 携带 `doc_code`, `clause_number`, `page_number`, `mandatory_type`
- **更新机制**：审核通过时增量索引；支持管理员全量重建
- **索引存储**：`data/search.index`（SQLite 文件，作为搜索引擎索引而非业务数据库）

## 多人协同审核规则

- **分配策略**：`chapter_split` 按章节数量均分，每人负责不同章节
- **锁定机制**：编辑锁 15 分钟，心跳续期（5 分钟一次）
- **乐观锁**：保存时携带 version，冲突返回 409
- **无交叉审核**：每个章节仅由一个审核员负责
- **聚合规则**：所有必需章节 passed → 管理员可执行 finalize → indexed

## 错误处理

| 阶段 | 失败场景 | 处理策略 |
|------|---------|---------|
| PDF 渲染 | 文件损坏/加密 | status=failed，支持重新上传 |
| GLM-OCR | API 超时/限流 | 自动重试 3 次，指数退避 |
| 章节拆分 | Markdown 格式异常 | 保存原始 Markdown，管理员手动编辑后重试 |
| QMD 索引 | SQLite 锁冲突 | 延迟重试，单线程队列避免并发写 |

## RAG Prompt 模板

```markdown
你是一个测绘地理信息领域的专业助手。请根据以下规范条款回答用户问题。
如果条款中包含表格数据，请完整引用表格内容。

相关规范条款：
---
[来源: {doc_code} 第 {clause_number} 条]
{content}

[表格: {caption}]
{table_content}
---

用户问题：{question}

请给出准确、专业的回答，并标注来源规范编号和条款号。
```

## 迁移策略

1. 运行 `python scripts/migrate_to_qmd.py` 重建 Markdown 文件
2. 初始化 QMD 索引
3. `vss_clauses` 表保留备份，后续废弃

## 配置项

```bash
# QMD
QMD_INDEX_PATH=data/search.index
QMD_MODEL_EMBED=Qwen3-Embedding-0.6B
QMD_MODEL_RERANK=Qwen3-Reranker-0.6B

# OCR
OCR_MAX_RETRIES=3
OCR_RETRY_DELAY_BASE=2

# 审核
REVIEW_LOCK_TIMEOUT_MINUTES=15
REVIEW_HEARTBEAT_INTERVAL_SECONDS=300
```
