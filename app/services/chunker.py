import logging
import re
from typing import List, Dict, Optional

from app import config

logger = logging.getLogger(__name__)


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

        # 1b. 检测中文括号格式（一）（二）→ 项级别
        if level is None and re.match(r'^[（(][一二三四五六七八九十零百千万亿]+[）)]$', raw):
            level = 4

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


class TextChunker:
    """基于滑动窗口的文本分块器，优先在段落/句子边界切分。"""

    def __init__(self, chunk_size: int = 400, chunk_overlap: int = 100):
        """
        chunk_size: 目标 chunk 大小（按中文字符估算，≈token 数）
        chunk_overlap: 相邻 chunk 重叠字符数
        """
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.min_chunk_size = 30

    def _estimate_tokens(self, text: str) -> int:
        """粗略估算 token 数：中文 1 字≈1 token，英文按空格分词。"""
        cn_chars = sum(1 for c in text if "一" <= c <= "鿿")
        en_tokens = len(re.findall(r"[a-zA-Z]+", text))
        return cn_chars + en_tokens

    def _split_into_units(self, text: str) -> List[str]:
        """将文本拆分为不可再分的原子单元（优先段落，其次句子）。"""
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        units = []
        for para in paragraphs:
            if self._estimate_tokens(para) <= self.chunk_size // 2:
                units.append(para)
            else:
                sentences = re.split(r"([。！？；.!?;]\s*)", para)
                merged = []
                i = 0
                while i < len(sentences):
                    if i + 1 < len(sentences) and re.match(r"[。！？；.!?;]\s*$", sentences[i + 1]):
                        merged.append(sentences[i] + sentences[i + 1])
                        i += 2
                    else:
                        merged.append(sentences[i])
                        i += 1
                units.extend([s.strip() for s in merged if s.strip()])
        return units

    def split_text(self, text: str) -> List[str]:
        """滑动窗口分块，保持单元完整性。"""
        if not text or not text.strip():
            return []

        units = self._split_into_units(text)
        if not units:
            return []

        chunks = []
        current_chunk = []
        current_size = 0

        for unit in units:
            unit_size = self._estimate_tokens(unit)

            if unit_size > self.chunk_size:
                if current_chunk:
                    chunk_text = "\n\n".join(current_chunk)
                    if self._estimate_tokens(chunk_text) >= self.min_chunk_size:
                        chunks.append(chunk_text)
                    current_chunk = []
                    current_size = 0

                for i in range(0, len(unit), self.chunk_size):
                    piece = unit[i : i + self.chunk_size]
                    if self._estimate_tokens(piece) >= self.min_chunk_size:
                        chunks.append(piece)
                continue

            if current_size + unit_size > self.chunk_size and current_chunk:
                chunk_text = "\n\n".join(current_chunk)
                chunks.append(chunk_text)

                overlap_units = []
                overlap_size = 0
                for u in reversed(current_chunk):
                    u_size = self._estimate_tokens(u)
                    if overlap_size + u_size > self.chunk_overlap and overlap_units:
                        break
                    overlap_units.insert(0, u)
                    overlap_size += u_size

                current_chunk = overlap_units + [unit]
                current_size = overlap_size + unit_size
            else:
                current_chunk.append(unit)
                current_size += unit_size

        if current_chunk:
            chunk_text = "\n\n".join(current_chunk)
            if self._estimate_tokens(chunk_text) >= self.min_chunk_size:
                chunks.append(chunk_text)

        return chunks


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

        # 3. 合并相邻短 chunk
        all_chunks = self._merge_short_chunks(all_chunks)

        # 4. 建立邻居链接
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

        # 当前节点有内容则先处理（即使它不是叶子节点）
        if node.content and node.content.strip():
            leaf_chunks, counter = self._process_leaf(
                node, doc_id, doc_code, counter,
                chapter_title=chapter_title or node.title
            )
            chunks.extend(leaf_chunks)

        # 递归处理子节点
        for child in node.children:
            child_chunks, counter = self._process_node(
                child, doc_id, doc_code, counter,
                chapter_title=chapter_title or node.title
            )
            chunks.extend(child_chunks)

        return chunks, counter

    def _process_leaf(self, node: ClauseNode, doc_id: int, doc_code: str,
                      counter: int, chapter_title: str) -> tuple:
        """处理叶子节点（实际条款），返回 (chunks, new_counter)。"""
        content = node.content or ""
        if not content.strip():
            return [], counter

        tokens = self.text_chunker._estimate_tokens(content)

        if tokens < self.merge_threshold:
            # 短条款：标记为 short，后续合并
            chunk = self._create_chunk(
                node, [node.number], content, doc_id, doc_code, counter,
                chunk_type="short", chapter_title=chapter_title
            )
            return [chunk], counter + 1

        elif tokens <= self.split_threshold:
            # 中等条款：独立成块
            chunk = self._create_chunk(
                node, [node.number], content, doc_id, doc_code, counter,
                chunk_type="single", chapter_title=chapter_title
            )
            return [chunk], counter + 1

        else:
            # 长条款：内部切分并合并 units 使 chunk 接近 max_size
            units = self._split_content(content)
            chunks = []
            current_units = []
            current_tokens = 0
            split_index = 0

            for unit in units:
                unit_tokens = self.text_chunker._estimate_tokens(unit)
                if current_tokens + unit_tokens > self.max_size and current_units:
                    chunk_text = "\n\n".join(current_units)
                    chunk = self._create_chunk(
                        node, [node.number], chunk_text, doc_id, doc_code, counter,
                        chunk_type="split", chapter_title=chapter_title,
                        split_index=split_index, total_splits=0
                    )
                    chunks.append(chunk)
                    counter += 1
                    split_index += 1
                    current_units = [unit]
                    current_tokens = unit_tokens
                else:
                    current_units.append(unit)
                    current_tokens += unit_tokens

            if current_units:
                chunk_text = "\n\n".join(current_units)
                chunk = self._create_chunk(
                    node, [node.number], chunk_text, doc_id, doc_code, counter,
                    chunk_type="split", chapter_title=chapter_title,
                    split_index=split_index, total_splits=0
                )
                chunks.append(chunk)
                counter += 1

            # 回填 total_splits
            total = len(chunks)
            for c in chunks:
                c["total_splits"] = total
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
            "split_index": split_index,
            "total_splits": total_splits,
        }

    def _merge_short_chunks(self, chunks: List[dict]) -> List[dict]:
        """合并相邻的 short chunk。"""
        if not chunks:
            return chunks

        result = []
        i = 0
        while i < len(chunks):
            if chunks[i].get("chunk_type") != "short":
                result.append(chunks[i])
                i += 1
                continue

            # 开始合并 short chunks
            merge_group = [chunks[i]]
            merge_texts = [chunks[i]["text"]]
            merge_numbers = list(chunks[i]["clause_numbers"])
            merge_tokens = self.text_chunker._estimate_tokens(chunks[i]["text"])
            merge_related = set(chunks[i]["related_clauses"])
            i += 1

            while i < len(chunks) and chunks[i].get("chunk_type") == "short":
                next_tokens = self.text_chunker._estimate_tokens(chunks[i]["text"])
                if merge_tokens + next_tokens > self.max_size:
                    break
                merge_group.append(chunks[i])
                merge_texts.append(chunks[i]["text"])
                merge_numbers.extend(chunks[i]["clause_numbers"])
                merge_tokens += next_tokens
                merge_related.update(chunks[i]["related_clauses"])
                i += 1

            if len(merge_group) == 1:
                # 只有一个 short chunk，升级为 single
                chunk = merge_group[0]
                chunk["chunk_type"] = "single"
                result.append(chunk)
            else:
                # 创建 merged chunk
                primary = merge_numbers[0] if merge_numbers else ""
                safe_clause = re.sub(r"[^\w\-]", "_", primary or "noclause")
                chunk_id = f"{merge_group[0]['doc_code']}__{safe_clause}__{merge_group[0]['chunk_index']}"

                merged_text = "\n\n".join(merge_texts)

                merged = {
                    "chunk_id": chunk_id,
                    "doc_id": merge_group[0]["doc_id"],
                    "doc_code": merge_group[0]["doc_code"],
                    "clause_number": "~".join(merge_numbers),
                    "clause_title": merge_group[0]["clause_title"],
                    "section_path": "",
                    "chapter_title": merge_group[0]["chapter_title"],
                    "page_number": None,
                    "chunk_index": merge_group[0]["chunk_index"],
                    "total_chunks": 0,
                    "text": merged_text,
                    "chunk_type": "merged",
                    "primary_clause": primary,
                    "clause_numbers": merge_numbers,
                    "parent_clause": merge_group[0]["parent_clause"],
                    "related_clauses": sorted(list(merge_related)),
                    "prev_chunk_id": None,
                    "next_chunk_id": None,
                }
                result.append(merged)

        return result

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
