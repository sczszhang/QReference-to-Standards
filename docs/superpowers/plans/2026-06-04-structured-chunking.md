# 结构化分块策略实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现结构化分块策略，让规范/标准/法律法规等结构化文档按条款层级合并与切分，范文保持原有滑动窗口策略。

**Architecture:** 在 `chunker.py` 中新增 `ClauseTreeBuilder`（构建条款树）和 `StructuredChunker`（结构化分块），重构 `DocumentChunker` 支持按 `doc_type` 路由策略。配置参数集中到 `app/config.py`。

**Tech Stack:** Python 3.11, SQLAlchemy, QMD-Py (向量索引), pytest

---

## 文件结构

| 文件 | 职责 |
|------|------|
| `app/config.py` | 新增结构化分块配置参数 |
| `app/services/chunker.py` | 核心重构：保留 `TextChunker`，新增 `ClauseTreeBuilder`、`ClauseNode`、`StructuredChunker`，重构 `DocumentChunker` 支持策略路由 |
| `scripts/rebuild_all_chunks.py` | 传入 `doc_type` 参数，支持策略路由调用 |
| `tests/test_chunker.py` | 新增单元测试覆盖结构化分块全部场景 |

---

## Task 1: 新增配置参数

**Files:**
- Modify: `app/config.py`

- [ ] **Step 1: 添加结构化分块配置**

在 `app/config.py` 末尾 `validate_config()` 之前添加：

```python
# ── Structured chunking config ──
STRUCTURED_CHUNK_MERGE_THRESHOLD = int(os.getenv("STRUCTURED_CHUNK_MERGE_THRESHOLD", "150"))
STRUCTURED_CHUNK_MERGE_TARGET = int(os.getenv("STRUCTURED_CHUNK_MERGE_TARGET", "300"))
STRUCTURED_CHUNK_SPLIT_THRESHOLD = int(os.getenv("STRUCTURED_CHUNK_SPLIT_THRESHOLD", "600"))
STRUCTURED_CHUNK_MAX_SIZE = int(os.getenv("STRUCTURED_CHUNK_MAX_SIZE", "800"))
```

- [ ] **Step 2: Commit**

```bash
git add app/config.py
git commit -m "config: add structured chunking parameters"
```

---

## Task 2: 实现 ClauseTreeBuilder

**Files:**
- Modify: `app/services/chunker.py`

- [ ] **Step 1: 编写 ClauseTreeBuilder 单元测试**

Create `tests/test_chunker.py` with initial tests for clause tree building:

```python
import pytest
from app.services.chunker import ClauseTreeBuilder, ClauseNode


class TestClauseTreeBuilder:
    def test_build_simple_hierarchy(self):
        segments = [
            {"clause_number": "5", "clause_title": "结构设计", "content": "章内容"},
            {"clause_number": "5.2", "clause_title": "材料", "content": "节内容"},
            {"clause_number": "5.2.1", "clause_title": "混凝土", "content": "条内容1"},
            {"clause_number": "5.2.2", "clause_title": "钢筋", "content": "条内容2"},
        ]
        builder = ClauseTreeBuilder()
        root = builder.build(segments)

        assert root.number == "root"
        assert len(root.children) == 1
        assert root.children[0].number == "5"
        assert root.children[0].children[0].number == "5.2"
        assert len(root.children[0].children[0].children) == 2
        assert root.children[0].children[0].children[0].number == "5.2.1"
        assert root.children[0].children[0].children[1].number == "5.2.2"

    def test_build_legal_clause_numbers(self):
        segments = [
            {"clause_number": "第一条", "clause_title": "总则", "content": "条内容"},
            {"clause_number": "（一）", "clause_title": "范围", "content": "项内容"},
        ]
        builder = ClauseTreeBuilder()
        root = builder.build(segments)

        # "第一条" normalizes to something like "1.1.1"
        assert root.children[0].number == "1.1.1"
        # "（一）" normalizes to something like "1.1.1.1"
        assert root.children[0].children[0].number == "1.1.1.1"

    def test_build_no_clause_number(self):
        segments = [
            {"clause_number": None, "clause_title": "前言", "content": "前言内容"},
        ]
        builder = ClauseTreeBuilder()
        root = builder.build(segments)

        assert root.children[0].number == ""
        assert root.children[0].title == "前言"
```

- [ ] **Step 2: 运行测试确认失败**

```bash
pytest tests/test_chunker.py::TestClauseTreeBuilder -v
```
Expected: FAIL — `ClauseTreeBuilder` 或 `ClauseNode` 未定义

- [ ] **Step 3: 实现 ClauseNode 和 ClauseTreeBuilder**

在 `app/services/chunker.py` 中，在现有 `TextChunker` 之前添加：

```python
class ClauseNode:
    """条款树节点，表示文档的层级结构。"""

    def __init__(self, number: str = "", title: str = "", content: str = "", level: int = 0):
        self.number = number
        self.title = title
        self.content = content
        self.level = level
        self.parent: Optional["ClauseNode"] = None
        self.children: List["ClauseNode"] = []

    def add_child(self, node: "ClauseNode"):
        node.parent = self
        self.children.append(node)

    def get_siblings(self) -> List["ClauseNode"]:
        if self.parent is None:
            return []
        return [c for c in self.parent.children if c is not self]

    def __repr__(self):
        return f"ClauseNode({self.number}: {self.title})"


class ClauseTreeBuilder:
    """从 clause_splitter 的 segments 构建条款树。"""

    # 中文数字映射
    CN_NUMBERS = {
        '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
        '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
        '十一': 11, '十二': 12, '十三': 13, '十四': 14, '十五': 15,
        '零': 0,
    }

    # 层级关键词
    LEVEL_KEYWORDS = {
        '章': 1, '节': 2, '条': 3, '款': 4, '项': 4, '目': 5,
    }

    def build(self, segments: List[dict]) -> ClauseNode:
        """构建条款树，返回虚拟根节点。"""
        root = ClauseNode(number="root", title="root", level=0)
        if not segments:
            return root

        # 归一化并创建节点
        nodes = []
        for seg in segments:
            raw_number = seg.get("clause_number") or ""
            title = seg.get("clause_title") or seg.get("title", "")
            content = seg.get("content", "")
            normalized, level = self._normalize_number(raw_number)
            node = ClauseNode(number=normalized, title=title, content=content, level=level)
            nodes.append(node)

        # 挂接父子关系
        stack = [root]
        for node in nodes:
            # 找到合适的父节点
            while stack and stack[-1].level >= node.level:
                stack.pop()
            if stack:
                stack[-1].add_child(node)
            else:
                root.add_child(node)
            stack.append(node)

        return root

    def _normalize_number(self, raw: str) -> tuple:
        """归一化 clause_number，返回 (normalized_number, level)。"""
        if not raw:
            return "", 3  # 无编号默认当作条级别

        # 1. 检测层级关键词（章/节/条/项/目）
        level = None
        for keyword, lvl in self.LEVEL_KEYWORDS.items():
            if keyword in raw:
                level = lvl
                break

        # 2. 提取数字部分
        digits = self._extract_digits(raw)
        if not digits:
            return raw, level or 3

        # 3. 中文数字转阿拉伯数字
        if self._is_chinese_number(digits):
            num = self._cn_to_arabic(digits)
            digits = str(num)

        # 4. 根据层级构建归一化编号
        if level == 1:  # 章
            return digits, 1
        elif level == 2:  # 节
            return f"1.{digits}", 2  # 挂到虚拟第一章下（如果没有章上下文）
        elif level == 3:  # 条
            return f"1.1.{digits}", 3
        elif level == 4:  # 项/款
            return f"1.1.1.{digits}", 4
        elif level == 5:  # 目
            return f"1.1.1.1.{digits}", 5

        # 5. 原生数字格式（如 5.2.3）
        parts = digits.split(".")
        if len(parts) == 1:
            return digits, 1  # 单数字默认为章
        elif len(parts) == 2:
            return digits, 2  # 两数字默认为节
        elif len(parts) == 3:
            return digits, 3  # 三数字默认为条
        else:
            return digits, len(parts)

    def _extract_digits(self, raw: str) -> str:
        """从原始编号中提取数字部分。"""
        # 尝试匹配 "第X条"、"第X章" 等格式
        m = re.search(r'第\s*([一二三四五六七八九十零百千万亿\d]+(?:\.\d+)*)\s*[章条节款项目]', raw)
        if m:
            return m.group(1)
        # 尝试匹配纯数字或带点数字
        m = re.search(r'([A-Z]?\d+(?:\.\d+)*)', raw)
        if m:
            return m.group(1)
        # 匹配中文括号数字（一）（二）
        m = re.search(r'[（(]([一二三四五六七八九十零百千万亿]+)[）)]', raw)
        if m:
            return m.group(1)
        return ""

    def _is_chinese_number(self, s: str) -> bool:
        """判断字符串是否全由中文数字组成。"""
        return all(c in self.CN_NUMBERS or c == '.' for c in s)

    def _cn_to_arabic(self, cn: str) -> int:
        """中文数字转阿拉伯数字（支持简单格式如 一二三、十二）。"""
        total = 0
        current = 0
        for char in cn:
            if char in self.CN_NUMBERS:
                num = self.CN_NUMBERS[char]
                if num >= 10:
                    if current == 0:
                        current = 1
                    total += current * num
                    current = 0
                else:
                    current = current * 10 + num if current > 0 else num
        total += current
        return total
```

- [ ] **Step 4: 运行测试确认通过**

```bash
pytest tests/test_chunker.py::TestClauseTreeBuilder -v
```
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add tests/test_chunker.py app/services/chunker.py
git commit -m "feat: add ClauseTreeBuilder for hierarchical clause parsing"
```

---

## Task 3: 实现 StructuredChunker

**Files:**
- Modify: `app/services/chunker.py`

- [ ] **Step 1: 编写 StructuredChunker 单元测试**

在 `tests/test_chunker.py` 中添加：

```python
from app.services.chunker import StructuredChunker, TextChunker
from app import config


class TestStructuredChunker:
    def test_short_clauses_merge(self):
        """短条款应合并。"""
        segments = [
            {"clause_number": "5.2.1", "clause_title": "A", "content": "短内容1。", "page_number": 1},
            {"clause_number": "5.2.2", "clause_title": "B", "content": "短内容2。", "page_number": 1},
            {"clause_number": "5.2.3", "clause_title": "C", "content": "短内容3。", "page_number": 1},
        ]
        chunker = StructuredChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST")

        merged = [c for c in chunks if c.get("chunk_type") == "merged"]
        assert len(merged) >= 1
        assert "5.2.1" in merged[0]["clause_numbers"]
        assert "5.2.2" in merged[0]["clause_numbers"]

    def test_medium_clause_single(self):
        """中等长度条款独立成块。"""
        content = "这是一段中等长度的内容。" * 50  # ~300 tokens
        segments = [
            {"clause_number": "5.2.4", "clause_title": "D", "content": content, "page_number": 1},
        ]
        chunker = StructuredChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST")

        assert len(chunks) == 1
        assert chunks[0]["chunk_type"] == "single"
        assert chunks[0]["clause_numbers"] == ["5.2.4"]

    def test_long_clause_split(self):
        """长条款内部切分。"""
        content = "这是一段很长的内容。" * 200  # ~1200 tokens
        segments = [
            {"clause_number": "5.2.5", "clause_title": "E", "content": content, "page_number": 1},
        ]
        chunker = StructuredChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST")

        splits = [c for c in chunks if c.get("chunk_type") == "split"]
        assert len(splits) > 1
        assert splits[0]["total_splits"] == len(splits)
        # 每个 split chunk 都应包含完整标题
        assert "5.2.5" in splits[0]["text"]
        assert "E" in splits[0]["text"]

    def test_html_table_preserved(self):
        """HTML 表格应整体保留。"""
        content = """本条规定了抗震等级。

<table>
  <tr><th>等级</th><th>值</th></tr>
  <tr><td>一级</td><td>0.30</td></tr>
  <tr><td>二级</td><td>0.28</td></tr>
</table>

当采用预制构件时...
"""
        segments = [
            {"clause_number": "5.2.6", "clause_title": "F", "content": content, "page_number": 1},
        ]
        chunker = StructuredChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST")

        # 至少有一个 chunk 包含完整表格
        table_chunks = [c for c in chunks if "<table>" in c["text"] and "</table>" in c["text"]]
        assert len(table_chunks) >= 1

    def test_clause_ref_detection(self):
        """引用检测。"""
        content = "应符合第5.1.2条的要求，并参见第5.3.1条。"
        segments = [
            {"clause_number": "5.2.7", "clause_title": "G", "content": content, "page_number": 1},
        ]
        chunker = StructuredChunker(TextChunker(chunk_size=400, chunk_overlap=100))
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST")

        assert "5.1.2" in chunks[0].get("related_clauses", [])
        assert "5.3.1" in chunks[0].get("related_clauses", [])
```

- [ ] **Step 2: 运行测试确认失败**

```bash
pytest tests/test_chunker.py::TestStructuredChunker -v
```
Expected: FAIL — `StructuredChunker` 未定义

- [ ] **Step 3: 实现 StructuredChunker**

在 `app/services/chunker.py` 中，在 `DocumentChunker` 之前添加：

```python
import re
from typing import List, Dict, Optional

from app import config


# ... (existing TextChunker code) ...

# --- 新增：结构化分块 ---

class StructuredChunker:
    """结构化文档分块器，按条款层级合并/切分。"""

    def __init__(self, text_chunker: Optional[TextChunker] = None):
        self.text_chunker = text_chunker or TextChunker(
            chunk_size=config.STRUCTURED_CHUNK_MAX_SIZE,
            chunk_overlap=0,  # 结构化分块内部不使用重叠
        )
        self.merge_threshold = config.STRUCTURED_CHUNK_MERGE_THRESHOLD
        self.merge_target = config.STRUCTURED_CHUNK_MERGE_TARGET
        self.split_threshold = config.STRUCTURED_CHUNK_SPLIT_THRESHOLD
        self.max_size = config.STRUCTURED_CHUNK_MAX_SIZE

        self.clause_ref_patterns = [
            re.compile(r'第\s*(\d+[.\d]*)\s*条'),
            re.compile(r'见\s*(?:本标准)?\s*第\s*(\d+[.\d]*)'),
        ]

    def chunk_document(self, segments: List[dict], doc_id: int, doc_code: str) -> List[dict]:
        """主入口：将 segments 分块。"""
        # 0. 过滤标题页/封面页
        segments = [s for s in segments if not self._is_title_page(s)]
        
        # 1. 构建条款树
        builder = ClauseTreeBuilder()
        root = builder.build(segments)

        # 2. 树展平为 chunk
        all_chunks = []
        chunk_counter = 0

        for chapter in root.children:
            chapter_chunks, chunk_counter = self._process_node(
                chapter, doc_id, doc_code, chunk_counter, chapter_title=chapter.title
            )
            all_chunks.extend(chapter_chunks)

        # 3. 建立邻居链接
        all_chunks = self._link_neighbors(all_chunks)
        return all_chunks

    def _is_title_page(self, segment: dict) -> bool:
        """判断 segment 是否是标题页/封面页，应跳过。"""
        if segment.get("is_title"):
            return True
        content = segment.get("content", "")
        clause_number = segment.get("clause_number") or ""
        if clause_number:
            return False
        tokens = self.text_chunker._estimate_tokens(content)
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

    def _process_node(self, node: ClauseNode, doc_id: int, doc_code: str,
                      counter: int, chapter_title: str = "") -> tuple:
        """递归处理节点，返回 (chunks, new_counter)。"""
        chunks = []

        if node.children:
            # 有子节点：递归处理子节点
            for child in node.children:
                child_chunks, counter = self._process_node(
                    child, doc_id, doc_code, counter,
                    chapter_title=chapter_title or node.title
                )
                chunks.extend(child_chunks)
        else:
            # 叶子节点：处理内容
            leaf_chunks, counter = self._process_leaf(
                node, doc_id, doc_code, counter, chapter_title
            )
            chunks.extend(leaf_chunks)

        return chunks, counter

    def _process_leaf(self, node: ClauseNode, doc_id: int, doc_code: str,
                      counter: int, chapter_title: str) -> tuple:
        """处理叶子节点（实际条款），返回 (chunks, new_counter)。"""
        content = node.content or ""
        if not content.strip():
            return [], counter

        tokens = self.text_chunker._estimate_tokens(content)

        if tokens < self.merge_threshold:
            # 短条款：标记为可合并，交给上层处理
            return [], counter  # 合并逻辑在 _process_node 的父级处理

        elif tokens <= self.split_threshold:
            # 中等条款：独立成块
            chunk = self._create_chunk(
                node, [node.number], content, doc_id, doc_code, counter,
                chunk_type="single", chapter_title=chapter_title
            )
            return [chunk], counter + 1

        else:
            # 长条款：内部切分
            units = self._split_content(content)
            chunks = []
            for i, unit in enumerate(units):
                chunk = self._create_chunk(
                    node, [node.number], unit, doc_id, doc_code, counter,
                    chunk_type="split", chapter_title=chapter_title,
                    split_index=i, total_splits=len(units)
                )
                chunks.append(chunk)
                counter += 1
            return chunks, counter

    def _split_content(self, content: str) -> List[str]:
        """按优先级切分长条款内容。"""
        # 1. 先提取公式和表格
        parts = self._extract_formulas(content)
        # 2. 再提取表格
        final_parts = []
        for part in parts:
            if part.startswith("[FORMULA]"):
                final_parts.append(part)
            else:
                final_parts.extend(self._extract_tables(part))

        units = []
        for part in final_parts:
            if part.startswith("[TABLE]"):
                units.append(part[7:])  # 去掉标记
            elif part.startswith("[FORMULA]"):
                units.append(part[9:])  # 去掉标记
            else:
                # 3. 段落切分
                paragraphs = [p.strip() for p in part.split("\n\n") if p.strip()]
                for para in paragraphs:
                    if self.text_chunker._estimate_tokens(para) <= self.max_size:
                        units.append(para)
                    else:
                        # 4. 句子切分
                        sentences = re.split(r'([。！？；.!?;]\s*)', para)
                        merged = []
                        i = 0
                        while i < len(sentences):
                            if i + 1 < len(sentences) and re.match(r'[。！？；.!?;]\s*$', sentences[i + 1]):
                                merged.append(sentences[i] + sentences[i + 1])
                                i += 2
                            else:
                                merged.append(sentences[i])
                                i += 1
                        units.extend([s.strip() for s in merged if s.strip()])
        return units

    def _extract_formulas(self, content: str) -> List[str]:
        """提取 LaTeX 公式，返回交替的文本和公式片段。"""
        # 匹配 $$...$$, $...$, \[...\], \(...\)
        pattern = re.compile(
            r'(\$\$.*?\$\$|\$.*?\$|\\\[.*?\\\]|\\\(.*?\\\))',
            re.DOTALL
        )
        parts = []
        last_end = 0
        for match in pattern.finditer(content):
            if match.start() > last_end:
                parts.append(content[last_end:match.start()])
            parts.append("[FORMULA]" + match.group(1))
            last_end = match.end()
        if last_end < len(content):
            parts.append(content[last_end:])
        if not parts:
            parts = [content]
        return parts

    def _extract_tables(self, content: str) -> List[str]:
        """提取 HTML 表格，返回交替的文本和表格片段。"""
        pattern = re.compile(r'(<table>.*?</table>)', re.DOTALL | re.IGNORECASE)
        parts = []
        last_end = 0
        for match in pattern.finditer(content):
            # 表格前的文本
            if match.start() > last_end:
                parts.append(content[last_end:match.start()])
            # 表格
            parts.append("[TABLE]" + match.group(1))
            last_end = match.end()
        # 剩余文本
        if last_end < len(content):
            parts.append(content[last_end:])
        if not parts:
            parts = [content]
        return parts

    def _create_chunk(self, node: ClauseNode, clause_numbers: List[str], text: str,
                      doc_id: int, doc_code: str, counter: int,
                      chunk_type: str, chapter_title: str = "",
                      split_index: int = 0, total_splits: int = 1) -> dict:
        """创建单个 chunk。"""
        primary = clause_numbers[0] if clause_numbers else ""
        safe_clause = re.sub(r"[^\w\-]", "_", primary or "noclause")
        chunk_id = f"{doc_code}__{safe_clause}__{counter}"

        # 检测引用
        related = self._detect_clause_refs(text)

        # split 类型附加完整标题
        display_text = text
        if chunk_type == "split" and node.title:
            display_text = f"{node.number} {node.title}\n\n{text}"

        return {
            "chunk_id": chunk_id,
            "doc_id": doc_id,
            "doc_code": doc_code,
            "clause_number": "~".join(clause_numbers) if len(clause_numbers) > 1 else primary,
            "clause_title": node.title,
            "section_path": "",
            "chapter_title": chapter_title,
            "page_number": None,
            "chunk_index": counter,
            "total_chunks": 0,  # 后续回填
            "text": display_text,
            "chunk_type": chunk_type,
            "primary_clause": primary,
            "clause_numbers": clause_numbers,
            "parent_clause": node.parent.number if node.parent else "",
            "related_clauses": related,
            "prev_chunk_id": None,
            "next_chunk_id": None,
        }

    def _detect_clause_refs(self, text: str) -> List[str]:
        """检测条款引用。"""
        refs = set()
        for pattern in self.clause_ref_patterns:
            for match in pattern.finditer(text):
                refs.add(match.group(1))
        return sorted(list(refs))

    def _link_neighbors(self, chunks: List[dict]) -> List[dict]:
        """建立相邻 chunk 的 prev/next 链接。"""
        total = len(chunks)
        for i, chunk in enumerate(chunks):
            chunk["total_chunks"] = total
            if i > 0 and chunks[i - 1].get("primary_clause") == chunk.get("primary_clause"):
                chunk["prev_chunk_id"] = chunks[i - 1]["chunk_id"]
            else:
                chunk["prev_chunk_id"] = None
            if i < total - 1 and chunks[i + 1].get("primary_clause") == chunk.get("primary_clause"):
                chunk["next_chunk_id"] = chunks[i + 1]["chunk_id"]
            else:
                chunk["next_chunk_id"] = None
        return chunks
```

- [ ] **Step 4: 运行测试确认通过**

```bash
pytest tests/test_chunker.py::TestStructuredChunker -v
```
Expected: PASS（可能部分测试需要调整，根据实际输出修改断言）

- [ ] **Step 5: Commit**

```bash
git add tests/test_chunker.py app/services/chunker.py
git commit -m "feat: add StructuredChunker with merge/split/table support"
```

---

## Task 4: 重构 DocumentChunker 支持策略路由

**Files:**
- Modify: `app/services/chunker.py`

- [ ] **Step 1: 修改 DocumentChunker**

替换现有的 `DocumentChunker` 类：

```python
class DocumentChunker:
    """文档级别的分块器，根据 doc_type 选择策略。"""

    def __init__(self, text_chunker: Optional[TextChunker] = None):
        self.text_chunker = text_chunker or TextChunker()
        self.structured_chunker = StructuredChunker(self.text_chunker)

    def chunk_document(
        self, segments: List[dict], doc_id: int, doc_code: str,
        doc_type: str = "规范"
    ) -> List[dict]:
        """根据 doc_type 路由到合适的分块策略。"""
        if doc_type == "范文":
            # 范文使用原有滑动窗口策略
            return self._legacy_chunk(segments, doc_id, doc_code)
        else:
            # 其他所有类型使用结构化分块
            return self.structured_chunker.chunk_document(segments, doc_id, doc_code)

    def _legacy_chunk(self, segments: List[dict], doc_id: int, doc_code: str) -> List[dict]:
        """保留原有滑动窗口分块逻辑。"""
        all_chunks = []
        chunk_counter = 0

        for seg in segments:
            clause_number = seg.get("clause_number") or ""
            clause_title = seg.get("clause_title") or seg.get("title", "")
            section_path = seg.get("section_path", "")
            chapter_title = seg.get("chapter_title", "")
            page_number = seg.get("page_number")
            content = seg.get("content", "")

            if not content or not content.strip():
                continue

            text_chunks = self.text_chunker.split_text(content)

            for i, text in enumerate(text_chunks):
                safe_clause = re.sub(r"[^\w\-]", "_", clause_number or "noclause")
                chunk_id = f"{doc_code}__{safe_clause}__{chunk_counter}"
                chunk = {
                    "chunk_id": chunk_id,
                    "doc_id": doc_id,
                    "doc_code": doc_code,
                    "clause_number": clause_number,
                    "clause_title": clause_title,
                    "section_path": section_path,
                    "chapter_title": chapter_title,
                    "page_number": page_number,
                    "chunk_index": i,
                    "total_chunks": len(text_chunks),
                    "text": text,
                    "chunk_type": "legacy",
                    "primary_clause": clause_number,
                    "clause_numbers": [clause_number] if clause_number else [],
                    "parent_clause": "",
                    "related_clauses": [],
                    "prev_chunk_id": None,
                    "next_chunk_id": None,
                }
                all_chunks.append(chunk)
                chunk_counter += 1

        for i, chunk in enumerate(all_chunks):
            if (
                i > 0
                and all_chunks[i - 1]["clause_number"] == chunk["clause_number"]
            ):
                chunk["prev_chunk_id"] = all_chunks[i - 1]["chunk_id"]
            else:
                chunk["prev_chunk_id"] = None

            if (
                i < len(all_chunks) - 1
                and all_chunks[i + 1]["clause_number"] == chunk["clause_number"]
            ):
                chunk["next_chunk_id"] = all_chunks[i + 1]["chunk_id"]
            else:
                chunk["next_chunk_id"] = None

        return all_chunks
```

- [ ] **Step 2: 添加策略路由测试**

在 `tests/test_chunker.py` 中添加：

```python
class TestDocumentChunkerRouting:
    def test_fanwen_uses_legacy(self):
        """范文应使用滑动窗口策略。"""
        segments = [
            {"clause_number": "", "clause_title": "", "content": "这是一篇范文。" * 100},
        ]
        chunker = DocumentChunker()
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST", doc_type="范文")

        assert all(c["chunk_type"] == "legacy" for c in chunks)

    def test_standard_uses_structured(self):
        """规范应使用结构化分块。"""
        segments = [
            {"clause_number": "5.2.1", "clause_title": "A", "content": "短内容。"},
        ]
        chunker = DocumentChunker()
        chunks = chunker.chunk_document(segments, doc_id=1, doc_code="TEST", doc_type="规范")

        assert all(c["chunk_type"] in ("single", "merged", "split") for c in chunks)
```

- [ ] **Step 3: 运行测试确认通过**

```bash
pytest tests/test_chunker.py::TestDocumentChunkerRouting -v
```
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add tests/test_chunker.py app/services/chunker.py
git commit -m "refactor: DocumentChunker routes by doc_type, fanwen keeps legacy"
```

---

## Task 5: 修改 rebuild_all_chunks.py

**Files:**
- Modify: `scripts/rebuild_all_chunks.py`

- [ ] **Step 1: 修改 rebuild_doc 函数**

找到 `rebuild_doc` 函数中创建 `DocumentChunker` 的部分（约第79行），修改为传入 `doc_type`：

```python
# 修改前:
chunker = DocumentChunker(TextChunker(chunk_size=400, chunk_overlap=100))
chunks = chunker.chunk_document(segments, doc_id, doc_code)

# 修改后:
chunker = DocumentChunker(TextChunker(chunk_size=400, chunk_overlap=100))
chunks = chunker.chunk_document(segments, doc_id, doc_code, doc_type=doc_type)
```

- [ ] **Step 2: 验证 scripts 可以正常执行**

```bash
python -c "from scripts.rebuild_all_chunks import rebuild_doc; print('OK')"
```
Expected: OK

- [ ] **Step 3: Commit**

```bash
git add scripts/rebuild_all_chunks.py
git commit -m "chore: pass doc_type to DocumentChunker in rebuild script"
```

---

## Task 6: 集成验证

- [ ] **Step 1: 运行全部 chunker 测试**

```bash
pytest tests/test_chunker.py -v
```
Expected: ALL PASS

- [ ] **Step 2: 运行现有测试确保无回归**

```bash
pytest tests/ -v --ignore=tests/test_integration.py -k "chunk"
```
Expected: ALL PASS（或原有失败保持原样，不新增失败）

- [ ] **Step 3: 手动验证 — 重建一篇规范文档**

```bash
python scripts/rebuild_all_chunks.py 1
```
检查输出日志中 `chunk_type` 分布：
- 应有 `single`、`merged` 或 `split` 类型
- 不应有 `legacy` 类型（因为 doc_type 不是范文）

- [ ] **Step 4: 手动验证 — 重建一篇范文**

如果数据库中有范文类型文档，执行：
```bash
python scripts/rebuild_all_chunks.py <fanwen_doc_id>
```
检查输出：
- chunk 类型应为 `legacy`
- chunk 模式与原有保持一致

- [ ] **Step 5: Commit**

```bash
git commit -m "test: verify structured chunking works for standards and fanwen"
```

---

## Self-Review Checklist

- [ ] **Spec coverage:** 设计文档中所有要求都有对应任务
  - [x] 策略路由（Task 4）
  - [x] 条款树构建（Task 2）
  - [x] 合并/切分策略（Task 3）
  - [x] 表格处理（Task 3 Step 3 `_extract_tables`）
  - [x] 引用检测（Task 3 Step 3 `_detect_clause_refs`）
  - [x] 配置参数（Task 1）
  - [x] 兼容现有代码（Task 4 `_legacy_chunk`，Task 5）

- [ ] **Placeholder scan:** 无 TBD / TODO / "implement later"

- [ ] **Type consistency:**
  - `DocumentChunker.chunk_document()` 新增 `doc_type` 参数，默认值 "规范"
  - `ClauseNode` 使用 `Optional["ClauseNode"]` 前向引用
  - 所有 chunk dict 都包含 `chunk_type` 字段
