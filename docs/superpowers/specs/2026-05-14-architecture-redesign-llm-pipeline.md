# 架构重构：PDF → Markdown → LLM 结构化 → RAG 查询

## 背景

当前流水线 `OCR → text_blocks → rule_engine(正则拆分) → clauses` 存在根本性问题：
- 规则引擎用正则匹配字符模式，无法理解文档语义
- 表格数据行（`0.1 1:500 0.05`）被误判为条款编号
- 目录/前言/附录需要逐一硬编码到 `_META_SECTIONS`
- OCR 输出扁平文本丢失表格结构和公式
- PPStructureV3 原生的结构化 Markdown 输出未被利用

## 目标

用 LLM 替代规则引擎，发挥语义理解能力提升准确性。

## 整体架构

```
PDF 上传
  │
  ▼
PPStructureV3 (本地 GPU)
  → 产出完整 Markdown（表格保持 HTML、公式保持 LaTeX、图片保持布局标注）
  │
  ▼
管理员审核 Markdown（对照原图修正 OCR 错误、表格格式、公式）
  md_status: pending → reviewed
  │
  ▼
DeepSeek V4 Flash（调用一次 / 文档）
  → 输入：审核后的完整 Markdown
  → 输出：结构化条款列表 JSON
  [
    {"number": "5.3.2", "title": "平面控制",
     "content_md": "...", "type": "normal",
     "page": 10, "keywords": ["控制测量", "平面"]},
    ...
  ]
  │
  ├─ 全文 Markdown 存入 documents.content_md
  ├─ 结构化条款存入 clauses 表（is_corrected=0）
  ├─ md_offset / md_length 记录条款在 Markdown 中的位置
  │
  ▼
管理员逐条审核条款 → is_corrected=1 → 触发向量化 + 样本积累
  │
  ▼
用户查询
  │
  ▼
DeepSeek V4 Flash（RAG 模式）
  → 输入：用户问题 + 匹配条款的原文 Markdown 片段
  → 输出：结构化答案（含引用条款编号和页码）
  │
  ▼
前端展示：AI 总结 + 原始条款列表（可点击展开 Markdown 原文 + 原页面图片）
```

## 存储模型

### documents 表新增

| 字段 | 类型 | 说明 |
|---|---|---|
| content_md | TEXT | 审核后的完整 Markdown |
| md_status | VARCHAR(20) | pending / reviewed / done |

### clauses 表新增

| 字段 | 类型 | 说明 |
|---|---|---|
| md_offset | INT | 在 content_md 中的字符偏移 |
| md_length | INT | 对应 Markdown 片段长度 |

## 处理流水线变更

### 删除

- 规则引擎的条款拆分逻辑：`split_clauses`、`_parse_clause_start`、`_CLAUSE_PATTERNS`
- `_META_SECTIONS` 硬编码列表
- `extract_fields` 中的正则字段提取

### 保留

- `normalize_text`（Unicode 归一化、全半角统一）
- `term_library.py`（术语库加载与匹配）
- OCR 子进程管理（`start_paddle_worker` 等）
- 页面干扰去除（`_remove_interference`）

### 新增

- `llm_service.structure_document(markdown: str) → List[Clause]`
  - 调用 DeepSeek V4 Flash
  - 输入完整 Markdown，输出结构化条款 JSON
- Markdown 审核界面（admin 新标签页）
- 向量化触发改为「审核后」而非「入库时自动」

## 前端变更

### 新增：Markdown 审核页

- 左侧：原页面图片
- 右侧：Markdown 渲染预览 + 编辑区
- 底部：页面导航
- 审核后标记 md_status = reviewed，触发 DeepSeek 结构化

### 修改：条款审核页

- 增加 md_offset → Markdown 原文跳转
- 条款内容改为 Markdown 渲染（保留表格/公式）

### 修改：搜索结果页

- AI 总结区（DeepSeek RAG 输出）
- 条款列表附带引用链接（可跳转原图、可展开 Markdown 原文）

## 文件变更

| 文件 | 变更 |
|---|---|
| `app/routers/documents.py` | 重写 process_document（MD 输出 + LLM 结构化） |
| `app/routers/ask.py` | 改为 RAG 模式（原文片段 + 问题 → DeepSeek） |
| `app/services/llm_service.py` | 新增 structure_document |
| `app/services/rule_engine.py` | 删除 split_clauses / _CLAUSE_PATTERNS 相关 |
| `app/database.py` | 新增 content_md / md_status / md_offset / md_length |
| `app/models.py` | 新增对应字段 |
| `app/static/admin.html` | 新增 Markdown 审核标签页 |
| `app/static/js/app.js` | 新增 MD 审核 + RAG 搜索结果渲染 |
| `app/static/css/style.css` | 新增 MD 审核布局样式 |

## 验证

1. 上传 PDF → PPStructureV3 产出 Markdown → 管理员审核 MD → DeepSeek 结构化 → 条款入库
2. 条款审核 → 向量化
3. 搜索 → DeepSeek RAG 返回含引用的答案
4. 对照：同一份 PDF，新旧流水线出条款数量和准确性对比
