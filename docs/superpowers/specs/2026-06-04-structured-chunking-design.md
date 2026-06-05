# 结构化分块策略设计文档

**日期:** 2026-06-04
**范围:** chunk 创建逻辑重构（`app/services/chunker.py` 及相关索引流程）
**背景:** 当前 `TextChunker` 使用滑动窗口（chunk_size=400, overlap=100），对规范等结构化文档会截断条款边界，导致召回语义不完整。

---

## 1. 目标

- 规范、标准、通知等有编号层级的文档：以条款为原子单元，短条款合并、长条款内部切分、chunk 语义完整
- 范文（讲话稿、总结等无编号文档）：保持原有滑动窗口策略
- 兼容现有数据库、QMD 索引、API 接口

---

## 2. 核心设计

### 2.1 策略路由

新增策略选择层，`DocumentChunker` 根据 `doc_type` 决定使用哪种分块策略：

```python
class ChunkingStrategy(Protocol):
    def chunk(self, segments: List[dict], doc_id: int, doc_code: str,
              doc_type: str, **kwargs) -> List[dict]: ...

class TextChunkerStrategy: ...      # 现有滑动窗口（范文使用）
class StructuredChunkerStrategy: ... # 新结构化分块（非范文使用）
```

路由规则：
- `doc_type == "范文"` → `TextChunkerStrategy`
- 其他所有类型 → `StructuredChunkerStrategy`

### 2.2 条款树构建（`ClauseTreeBuilder`）

输入：`clause_splitter.split_by_headings()` 产生的 segments
输出：`ClauseNode` 树

**层级识别规则（支持工程规范 + 法律法规）：**

识别前先**归一化** `clause_number`，把中文数字、混合表述转成统一格式：

| 原始编号 | 归一化后 | 层级 | 说明 |
|----------|----------|------|------|
| "第一章" | "1" | 章 (level=1) | 中文数字+章 |
| "第1章" | "1" | 章 (level=1) | 阿拉伯数字+章 |
| "第一节" | "1.1" | 节 (level=2) | 中文数字+节 |
| "第1节" | "1.1" | 节 (level=2) | 阿拉伯数字+节 |
| "第一条" | "1.1.1" | 条 (level=3) | 中文数字+条（挂接到当前章下） |
| "第1条" | "1.1.1" | 条 (level=3) | 阿拉伯数字+条 |
| "第1条之一" | "1.1.1-1" | 条 (level=3) | 修正案常用格式 |
| "（一）" | "1.1.1.1" | 项 (level=4) | 中文括号数字 |
| "1." | "1.1.1.1.1" | 目 (level=5) | 阿拉伯数字+点 |
| "5.2.3" | "5.2.3" | 条 (level=3) | 工程规范原生格式 |
| "5.2" | "5.2" | 节 (level=2) | 工程规范原生格式 |
| "(1)" | "5.2.3.1" | 项 (level=4) | 半角括号数字 |

**归一化逻辑：**
1. 提取前缀关键词（章/节/条/款/项/目）确定基础层级
2. 中文数字（一二三四）→ 阿拉伯数字
3. 无上级上下文时，章级条款挂接到虚拟章节点（如 "第一条" → "1.1.1" 表示第1章第1条）
4. 混合编号（"第一条 第一款 第一项"）拆分为独立节点，分别挂接到对应父级

> **法律法规特殊处理：** 法律中"款"通常**无编号**（条下的自然段）。如果 `clause_splitter` 把款识别为独立 segment（无 `clause_number`），则把它挂接到前一条的父节点下，标记为 `level=3.5`（介于条和项之间），合并时与条同级处理。

**树构建流程：**
1. 按 `clause_number` 排序 segments
2. 根据数字层级自动挂接父子关系（"5.2.3" 的父节点是 "5.2"）
3. 无编号的引言/附录挂接到虚拟根节点

**数据结构：**
```python
class ClauseNode:
    number: str           # "5.2.3"
    title: str            # "混凝土强度要求"
    content: str          # 正文（不含标题）
    level: int            # 层级深度
    parent: Optional[ClauseNode]
    children: List[ClauseNode]
```

### 2.3 合并与切分策略（三条规则）

#### 规则1：短条款向上合并（Merge Up）

**条件：** 单条条款（标题+正文）token 数 < `merge_threshold`（默认 150）

**动作：** 与**同级兄弟条款**按顺序合并，直到满足：
- 合并后总 token 数 ≥ `merge_target`（默认 300），或
- 遇到父节点边界（章末、节末）

**元数据标记：**
```python
{
    "chunk_type": "merged",
    "clause_numbers": ["5.2.1", "5.2.2", "5.2.3"],
    "primary_clause": "5.2.1",
    "clause_number": "5.2.1~5.2.3",
    "clause_title": "5.2.1 材料要求（合并）",
}
```

> 合并只发生在同级条款之间，不跨层级合并，避免混淆父子逻辑。

#### 规则2：中等条款独立成块（Single）

**条件：** 条款 token 数在 [`merge_threshold`, `split_threshold`] 之间（默认 150~600）

**动作：** 直接作为一个 chunk，整条保留。

**元数据标记：**
```python
{
    "chunk_type": "single",
    "clause_numbers": ["5.2.4"],
    "primary_clause": "5.2.4",
}
```

#### 规则3：长条款内部切分（Split Down）

**条件：** 条款 token 数 > `split_threshold`（默认 600）

**动作：** 在条款**内部**按优先级切分，但**表格作为特殊单元整体保留**：

**切分优先级：**
1. **表格边界** — HTML 表格（`<table>...</table>`）作为一个整体原子单元，不内部切分
2. **公式边界** — LaTeX 公式（`$...$`、`$$...$$`、\(...\)、\[...\]）作为一个整体原子单元，不内部切分
3. **段落边界**（`\n\n`）
4. **列表项边界**（`- `、`1. ` 等开头）
5. **句子边界**（句号/分号，兜底）

**不可切分单元处理规则（表格 + 公式）：**

| 场景 | 处理方式 |
|------|----------|
| 表格独立存在（前后都是段落） | 表格作为一个完整 unit，不参与和其他段落的合并 |
| 表格超长（超过 `split_threshold` 的 50%） | 按 `<tr>` 行切分，每段保留 `<thead>`（如有）或第一行 `<tr>` 作为表头，并在 chunk 开头标注"表 X-X 续" |
| 表格前后紧邻的短段落 | 表格和前后的文本段落不合并，避免表格语义被稀释 |
| 多个短表格连续出现 | 每个表格仍是独立 unit，但多个表格可以在同一个 chunk 中（只要总大小不超 `max_chunk_size`） |

| 场景 | 处理方式 |
|------|----------|
| 单元独立存在（前后都是段落） | 单元作为一个完整 unit，不参与和其他段落的合并 |
| 单元超长（超过 `split_threshold`） | 表格可按 `<tr>` 行切分（保留表头）；公式**无论如何不切分**，即使超长也整体保留 |
| 单元前后紧邻的短段落 | 单元和前后的文本段落不合并，避免语义被稀释 |
| 多个短单元连续出现 | 每个单元仍是独立 unit，但多个单元可以在同一个 chunk 中（只要总大小不超 `max_chunk_size`） |

**示例：**
```html
5.2.5 抗震设计的一般规定

本条规定了混凝土结构的抗震等级划分...

$$ M = \alpha_1 f_c b x (h_0 - \frac{x}{2}) + f_y' A_s' (h_0 - a_s') $$

<table>
  <tr><th>抗震等级</th><th>框架梁</th><th>框架柱</th></tr>
  <tr><td>一级</td><td>0.30</td><td>0.40</td></tr>
</table>

当采用预制构件时，尚应符合下列要求...
```
切分结果：
- Chunk 1: "5.2.5 抗震设计的一般规定\n\n本条规定了..."（纯文本段落）
- Chunk 2: "5.2.5 抗震设计的一般规定\n\n$$ M = ... $$"（完整公式）
- Chunk 3: "5.2.5 抗震设计的一般规定\n\n<table>...完整表格...</table>"（完整表格）
- Chunk 4: "5.2.5 抗震设计的一般规定\n\n当采用预制构件时..."（后续文本）

**关键设计：** 切分后的每个 chunk 都**附加完整条款标题**（"5.2.5 抗震设计的一般规定"），确保召回任意片段都知道所属条款。

**元数据标记：**
```python
{
    "chunk_type": "split",
    "clause_numbers": ["5.2.5"],
    "primary_clause": "5.2.5",
    "split_index": 2,
    "total_splits": 5,
}
```

### 2.4 参数配置

新增到 `app/config.py`：

```python
STRUCTURED_CHUNK_MERGE_THRESHOLD = 150   # tokens，低于此值触发合并
STRUCTURED_CHUNK_MERGE_TARGET = 300      # 合并后目标大小
STRUCTURED_CHUNK_SPLIT_THRESHOLD = 600   # 超过此值触发内部切分
STRUCTURED_CHUNK_MAX_SIZE = 800          # 绝对上限，硬截断
```

### 2.5 标题页/封面页过滤

规范文档的标题页（"GB 50010 混凝土结构设计规范"）或封面页（出版信息、ISBN、批准单位）如果作为 chunk 被索引，搜索时会被召回但无实质条款价值。需要过滤掉这些 segment。

**判断规则（满足任意一条即跳过）：**

| 条件 | 说明 |
|------|------|
| `is_title=True` | `clause_splitter` 标记的第一个 heading（可选，逐步支持） |
| 无编号 + 极短 + 含文档关键词 | `clause_number` 为空，token < 50，且含"规范/标准/通知/办法/规定/规程" |
| 无编号 + 纯元信息 | `clause_number` 为空，token < 100，且匹配 ≥2 个元信息正则（日期、ISBN、出版社、批准发布） |

**代码：**

```python
def _is_title_page(segment: dict) -> bool:
    """判断 segment 是否是标题页/封面页，应跳过索引。"""
    if segment.get("is_title"):
        return True
    
    content = segment.get("content", "")
    clause_number = segment.get("clause_number") or ""
    if clause_number:
        return False
    
    tokens = estimate_tokens(content)
    if tokens < 50 and any(kw in content for kw in ("规范", "标准", "通知", "办法", "规定", "规程")):
        return True
    
    meta_patterns = [
        r'\d{4}年\d{1,2}月',
        r'ISBN\s*\d',
        r'出版社|出版单位',
        r'批准|发布|实施',
    ]
    meta_matches = sum(1 for p in meta_patterns if re.search(p, content))
    if tokens < 100 and meta_matches >= 2:
        return True
    
    return False
```

### 2.6 引用检测（轻量级）

分块阶段用正则扫描正文，检测条款引用模式：

```python
CLAUSE_REF_PATTERNS = [
    r"第\s*(\d+[.\d]*)\s*条",           # "第5.2.3条"
    r"见\s*[本标准]*\s*第\s*(\d+[.\d]*)", # "见本标准第5.2.3"
]
```

检测到的引用编号写入 chunk 元数据的 `related_clauses` 字段，供后续检索增强使用。

---

## 3. 完整 Chunk 元数据结构

```python
{
    # === 保留字段（兼容现有系统）===
    "chunk_id": "GB50010__5_2_1~5_2_3__0",
    "doc_id": 42,
    "doc_code": "GB50010",
    "chunk_index": 0,
    "total_chunks": 15,
    "text": "...",
    "clause_number": "5.2.1~5.2.3",
    "clause_title": "材料要求（合并）",
    "section_path": "5.2",
    "chapter_title": "5 结构设计",
    "page_number": 42,
    "prev_chunk_id": "...",
    "next_chunk_id": "...",
    
    # === 新增字段 ===
    "chunk_type": "merged",              # single | merged | split
    "primary_clause": "5.2.1",           # 主条款编号
    "clause_numbers": ["5.2.1", "5.2.2", "5.2.3"],  # 完整列表
    "parent_clause": "5.2",              # 直接父节点
    "sibling_range": "5.2.1~5.2.6",      # 同级范围
    "related_clauses": ["5.1.2", "5.3.1"],  # 引用检测出的相关条款
}
```

### 兼容性说明

| 系统 | 影响 |
|------|------|
| 数据库 `chunks` 表 | `metadata_json` 列直接存储新增字段，无 schema 变更 |
| QMD 索引 | `collection.add_document` 的 metadata dict 新增字段，现有代码兼容 |
| 搜索 API | 返回字段增加，但现有代码使用 `.get("field", "")` 模式，不会报错 |
| 前端 | `clause_number` 用 `~` 表示合并范围，现有展示逻辑无需改动 |

---

## 4. 文件变更范围

| 文件 | 动作 | 说明 |
|------|------|------|
| `app/services/chunker.py` | 大幅修改 | 新增 `ClauseTreeBuilder`、`StructuredChunker`，重构 `DocumentChunker` |
| `app/config.py` | 新增配置 | 结构化分块参数 |
| `scripts/rebuild_all_chunks.py` | 修改 | 传入 `doc_type` 参数，支持策略路由 |
| `tests/test_chunker.py` | 新增 | 结构化分块单元测试 |

---

## 5. 验证标准

1. 重建一篇规范文档的 chunks，检查：
   - 无条款被拦腰截断（`chunk_type=single` 的 chunk 应包含完整条款）
   - 短条款已合并（`chunk_type=merged` 的 `clause_numbers` 包含多条）
   - 长条款已切分（`chunk_type=split` 的 `total_splits > 1`，且每段带标题）
2. 范文类型文档重建后，chunk 模式与现有保持一致
3. 搜索召回测试：同一查询，新 chunk 策略的 Top-5 结果语义完整性优于旧策略
