# 搜索策略优化设计

测绘地理信息规范法规知识库的搜索策略优化，引入 Typesense 作为专职搜索引擎。

## 背景

当前系统使用 MySQL + sentence-transformers（text2vec-base-chinese）自建混合搜索（向量语义 + 关键词重叠评分）。存在以下问题：

- 自建关键词评分过于简单（bigram 重叠率），无法利用倒排索引
- 没有字段权重，标题命中与正文命中得分无区分
- 没有高亮上下文片段，返回结果仅有全文，缺乏浏览效率
- 没有查询意图识别，规范编号/条款编号与普通概念查询混在一起处理

## 架构

```
用户查询 → 意图识别规则分类器
               │
       ┌───────┴───────┐
       ▼               ▼
  MySQL 直查     Typesense 混合搜索
  (规范/条款)    (向量+全文+字段权重+高亮)
       │               │
       └───────┬───────┘
               ▼
          结果组装
  规范编号 · 条款编号 · 高亮上下文片段
```

### 组件

- **意图识别模块**：`app/services/intent_service.py` — 规则分类器，将查询分为 4 类
- **Typesense 搜索模块**：`app/services/typesense_service.py` — Typesense 客户端封装、搜索逻辑
- **数据同步脚本**：`scripts/sync_typesense.py` — 初始导入和增量同步

### 容错

Typesense 不可用时自动降级到当前 MySQL 向量搜索。MySQL 始终是数据源。

## 查询意图识别

规则分类，顺序匹配：

| 类型 | 匹配模式 | 行为 |
|------|----------|------|
| CODE_QUERY | `^(GB\|CH\|CJJ\|JGJ\|DL\|SL\|TB)[ /]?\d+[-–—]\d{4}$` | 查 documents 表返回文档信息 |
| CLAUSE_QUERY | `^(\d+\.\d+(\.\d+)?)$` / `^第[一二三四五六七八九十百千\d]+条$` | 查 clauses 表返回具体条款 |
| FILTERED_SEARCH | 查询中包含规范编号 + 其他概念文本（如 "GB/T 7929 高程精度"） | 提取规范编号 → 限定 doc_id → Typesense 搜索 |
| CONCEPT_SEARCH | 其他所有查询（不匹配以上任一类） | Typesense 全库混合搜索 |

## Typesense Schema

### Collection: clauses

| 字段 | 类型 | 权重 | 说明 |
|------|------|------|------|
| id | int32 | - | 主键 |
| clause_number | string | 3 | 如 "4.2.3" |
| clause_title | string | 4 | 条款标题 |
| content | string | 1 | 条款正文（Markdown，含 figure:// 引用） |
| standard_code | string | 5 | 规范编号 |
| standard_title | string | 5 | 规范名称 |
| doc_id | int32 | - | 过滤用 |
| page_number | int32 | - | 页码 |
| content_embedding | float[] | - | text2vec 768 维向量 |

权重倍数确保标题/规范号匹配的条款显著排名靠前。

### 搜索配置

- **mode**: hybrid（全文关键词 + 向量余弦相似度）
- **min_score**: 0.25（与当前系统一致，防止低质量匹配）
- **token_separators**: 中文无需分词器，Typesense 内置 tokenizer 支持 CJK 字符
- **vector_config**: 768 维，cosine 距离

### 高亮配置

- highlight_fields: content, standard_code, standard_title, clause_number
- highlight_full_fields: content（全文扫描）
- snippet_size: 100（上下文片段约 100 字）
- highlight_affix_num_tokens: 30

## 数据同步

### 全量导入

`scripts/sync_typesense.py --rebuild` 读取所有 clauses + documents，生成嵌入向量，批量写入 Typesense。

### 增量同步

- OCR 完成 → 自动写入 Typesense
- 管理员编辑修正 → 同时更新 Typesense
- 全量重导入作为兜底

## 搜索结果展示

每个结果条目包含：

```
┌──────────────────────────────────────────┐
│ GB/T 7929-2017  地形图图式  4.2.3        │ ← 规范编号 + 名称 + 条款编号
│                                          │
│ ...精度要求为<b>±0.5m</b>...              │ ← 高亮片段
│                                  得分 0.89│
└──────────────────────────────────────────┘
```

`SearchResultItem` 新增 `highlight` 字段包含 `snippet`、`standard_number`、`clause_number`。

## 改动清单

### 新增文件

| 文件 | 用途 |
|------|------|
| `app/services/intent_service.py` | 查询意图识别分类器 |
| `app/services/typesense_service.py` | Typesense 搜索服务 |
| `scripts/sync_typesense.py` | 数据同步脚本 |
| `tests/test_intent_service.py` | 意图识别单元测试 |
| `tests/test_typesense_service.py` | Typesense 服务测试 |

### 修改文件

| 文件 | 改动 |
|------|------|
| `app/routers/search.py` | 接入 Typesense 搜索路径，保留降级 |
| `app/schemas/schemas.py` | SearchResultItem 新增 highlight 字段 |
| `app/config.py` | 新增 Typesense 配置项 |
| `requirements.txt` | 新增 typesense 包依赖 |

## 测试策略

- 意图识别：纯函数单元测试，覆盖所有正则模式和边界
- Typesense 服务：mock 客户端，验证搜索路径分发和降级逻辑
- 同步脚本：验证数据读取和 Typesense 文档结构
