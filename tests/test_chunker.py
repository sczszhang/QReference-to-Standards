import pytest
from app.services.chunker import ClauseTreeBuilder, ClauseNode, StructuredChunker, TextChunker, DocumentChunker
from app import config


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
