# 知识库检索效果提升计划

> 目标：分析当前系统与 Karpathy 式知识库的差距，制定可落地的改进方案。
>
> 日期：2026-05-26
> 作者：Claude

---

## 一、环境约束（前置条件）

在制定方案前，先确认当前环境的硬性约束：

| 约束项 | 状态 | 影响 |
|-------|------|------|
| 操作系统 | Windows 10 | 无特别限制 |
| QMD (sqlite-vss) | 已安装 (0.1.2)，可导入 | ANN 索引可用 |
| HuggingFace 网络 | **无法访问** (WinError 10060) | 无法在线下载新模型 |
| text2vec-base-chinese | **已本地缓存** | 可用，但需 `local_files_only=True` |
| Qwen3-Embedding-0.6B | 未缓存 | **QMD 默认配置无法工作** |
| DeepSeek API | 已配置 | HyDE、结构化等 LLM 功能可用 |

**结论**：方案必须基于已缓存的 `text2vec-base-chinese`，或提前离线下载模型。QMD 的默认模型配置需要调整。

---

## 二、当前系统问题诊断

### 2.1 分块策略（最严重）

**现状**：`clause_splitter.py` 按 Markdown 标题分块，一个条款 = 一个 chunk。

**问题**：
- 条款可能几百到几千字，远超 embedding 有效语义窗口
- chunk 之间零 overlap，跨条款语义断裂
- 长条款只有一个向量，中间/尾部内容检索不到

### 2.2 检索架构（性能瓶颈）

**现状**：`search.py` 和 `rag_engine.py` 每次查询做全表扫描：

```python
rows = conn.execute(text("SELECT ... FROM vss_clauses ...")).fetchall()
for r in rows:
    emb = np.array(json.loads(r.embedding))
    sim = float(np.dot(query_arr, emb))  # O(N) 逐行计算
```

**问题**：
- 时间复杂度 O(N)，无法扩展到万级以上
- 没有 ANN（近似最近邻）索引
- QMD（已封装 hybrid_search + rerank）**未被搜索端点使用**

### 2.3 Embedding 模型

**现状**：`vector_service.py` 使用 `text2vec-base-chinese`（2022 年模型）。

**问题**：
- MTEB 中文榜单排名靠后
- 长文本表征能力弱
- 当前代码未传 `local_files_only=True`，离线环境可能加载失败

### 2.4 上下文构建

**现状**：检索到条款后直接拼接，无扩展。

**问题**：
- 缺少前后 chunk 补充
- 缺少父章节总述
- LLM 看到的上下文不连续

### 2.5 查询扩展

**现状**：用户 query 直接向量化检索，无改写。

**问题**：
- 用户 query 与文档表述可能有语义 gap
- 无领域术语自动扩展
- 无 HyDE（假设文档嵌入）增强

---

## 三、方案总览

基于环境约束（无法联网下载模型），方案需要调整。提供两条路径：

| 路径 | 核心思路 | 优点 | 缺点 |
|-----|---------|------|------|
| **路径 A** | 自建 faiss/hnswlib 内存索引 + text2vec | 完全可控，离线可用 | 需自己实现混合检索 |
| **路径 B** | 修改 QMD 使用 text2vec + 继续使用 QMD | 获得 QMD 的 hybrid_search/rerank | 需 patch QMD embedding 配置 |

**推荐路径 B**：QMD 已经安装好，只需要修改其模型配置即可使用。hybrid_search + rerank 的能力比自己实现更可靠。

---

## 四、详细实施方案

### Phase 1：修复 Embedding 离线加载 + 让 QMD 使用 text2vec

#### 4.1.1 修复 vector_service.py 离线加载

```python
# vector_service.py
_model = None

def get_model():
    global _model
    if SentenceTransformer is None:
        raise RuntimeError("sentence-transformers 未安装")
    if _model is None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        # FIX: 添加 local_files_only=True，确保纯离线环境可用
        _model = SentenceTransformer(
            "shibing624/text2vec-base-chinese",
            local_files_only=True,
        )
    return _model
```

#### 4.1.2 Patch QMD 使用 text2vec（运行时 monkey-patch）

新建 `app/services/qmd_patch.py`：

```python
"""Patch QMD to use locally cached text2vec model instead of Qwen3."""

import os
from pathlib import Path


def patch_qmd_embedder():
    """Must be called BEFORE any QMD import."""
    try:
        from qmd.core.embedding import Embedder

        # 查找本地缓存的 text2vec 模型路径
        hf_cache = Path.home() / ".cache" / "huggingface" / "hub"
        model_dir = hf_cache / "models--shibing624--text2vec-base-chinese"

        if model_dir.exists():
            ref_file = model_dir / "refs" / "main"
            if ref_file.exists():
                ref = ref_file.read_text().strip()
                snap_dir = model_dir / "snapshots" / ref
                if snap_dir.exists():
                    Embedder.MODEL_NAME = str(snap_dir)
                    Embedder.DIM = 768
                    return True

        # Fallback: 直接传模型名，让 sentence-transformers 自己找缓存
        Embedder.MODEL_NAME = "shibing624/text2vec-base-chinese"
        Embedder.DIM = 768
        return True
    except ImportError:
        return False
```

在 `document_indexer.py` 的顶部调用 patch：

```python
from app.services.qmd_patch import patch_qmd_embedder
patch_qmd_embedder()

from qmd import connect  # noqa: E402
```

**验证**：运行 `test_qmd_search.py`，确认 QMD 使用 text2vec 而不是去下载 Qwen3。

---

### Phase 2：分块策略重构

#### 4.2.1 新建 `app/services/chunker.py`

实现滑动窗口分块器：

- `chunk_size = 400`（中文字符，约等于 token 数）
- `chunk_overlap = 100`
- 优先在段落边界切分，其次在句子边界
- 超大单元（单段落超过 chunk_size）强制字符切分

核心类：

```python
class TextChunker:
    def __init__(self, chunk_size: int = 400, chunk_overlap: int = 100): ...
    def split_text(self, text: str) -> List[str]: ...

class DocumentChunker:
    def __init__(self, text_chunker: Optional[TextChunker] = None): ...
    def chunk_document(self, segments: List[dict], doc_id: int, doc_code: str) -> List[dict]: ...
```

每个 chunk 携带：

```python
{
    "chunk_id": "{doc_code}_{clause_number}_{index}",  # 全局唯一
    "doc_id": int,
    "doc_code": str,
    "clause_number": str,
    "clause_title": str,
    "section_path": str,       # 如 "5/5.3/5.3.2"
    "chapter_title": str,
    "page_number": int,
    "chunk_index": int,        # 该条款内第几个 chunk
    "total_chunks": int,
    "text": str,
    "prev_chunk_id": str,      # 同条款上一个 chunk（用于上下文扩展）
    "next_chunk_id": str,      # 同条款下一个 chunk
}
```

#### 4.2.2 数据库变更

`database.py` 新增 `chunks` 表：

```sql
CREATE TABLE chunks (
    id INT PRIMARY KEY AUTO_INCREMENT,
    chunk_id VARCHAR(100) UNIQUE NOT NULL,
    clause_id INT,
    doc_id INT NOT NULL,
    chunk_index INT NOT NULL,
    total_chunks INT NOT NULL,
    text TEXT NOT NULL,
    metadata_json TEXT,
    created_at DATETIME DEFAULT NOW(),
    INDEX idx_chunks_doc_id (doc_id),
    INDEX idx_chunks_clause_id (clause_id)
);
```

#### 4.2.3 修改入库流程

修改 `documents.py` 中的 `upload-reviewed-md` 和 `split-local`：

1. 条款拆分（`split_by_headings`）保持不变，结果存入 `clauses` 表（展示用）
2. 新增：对拆分结果调用 `DocumentChunker.chunk_document()`
3. chunks 存入 `chunks` 表
4. chunks 加入 QMD 索引（每个 chunk 作为独立 document）

---

### Phase 3：切换检索到 QMD

#### 4.3.1 扩展 `DocumentIndexer`

新增接口：

```python
def index_chunks(self, chunks: List[dict], doc_code: str):
    """将 chunk 列表批量加入 QMD。每个 chunk 作为独立 QMD document。"""

def search_chunks(self, query: str, top_k: int = 10) -> List[dict]:
    """调用 QMD hybrid_search，返回 chunk 级别的结果（含元信息）。"""

def remove_document_chunks(self, doc_code: str):
    """按前缀删除某文档的所有 chunk 索引。"""
```

#### 4.3.2 重写 `search.py`

废弃 `_search_clauses` 的全表扫描逻辑，改用：

```python
def _search_chunks(query: str, top_k: int = 20) -> list[dict]:
    indexer = DocumentIndexer()
    chunks = indexer.search_chunks(query, top_k=top_k)

    # 从 MySQL chunks 表补充完整元信息（前后 chunk 引用、图表等）
    conn = get_connection()
    try:
        # ... 查询 chunks 表 + documents 表 + figures 表
        # 返回结构与现有 search 接口兼容
    finally:
        conn.close()
```

#### 4.3.3 重写 `rag_engine.py`

```python
class RagEngine:
    def __init__(self):
        self.indexer = DocumentIndexer()

    def ask(self, query: str, context_chunks: int = 5) -> dict:
        chunks = self.indexer.search_chunks(query, top_k=context_chunks)
        # 上下文扩展（Phase 4）
        expanded = self._expand_context(chunks)
        # 构建 prompt -> LLM
```

---

### Phase 4：上下文扩展

#### 4.4.1 新建 `app/services/context_builder.py`

```python
class ContextBuilder:
    def __init__(self,
                 max_prev_chunks: int = 1,
                 max_next_chunks: int = 1,
                 include_parent_summary: bool = True): ...

    def expand(self, chunks: List[dict]) -> List[dict]:
        """
        对检索到的每个 chunk：
        1. 向前/向后扩展相邻 chunk（同条款内）
        2. 查找父章节总述并附加
        3. 返回拼接后的完整上下文
        """
```

#### 4.4.2 在 RAG 流程中接入

`rag_engine.py` 在获取 chunks 后调用 `ContextBuilder.expand()`，将扩展后的文本送入 LLM。

---

### Phase 5：查询扩展（HyDE）

#### 4.5.1 新建 `app/services/query_enhancer.py`

```python
class QueryEnhancer:
    def __init__(self, use_hyde: bool = True): ...

    def expand(self, query: str) -> List[str]:
        """返回扩展后的 query 列表：
        1. 原始 query
        2. 领域术语扩展（如 "1:500" -> "1:500 比例尺 地形图"）
        3. HyDE 假设文档（调用 DeepSeek 生成）
        """
```

#### 4.5.2 在搜索中接入

每个扩展 query 独立检索，结果合并去重，按 score 排序后取 top_k。

---

## 五、实施顺序

| 阶段 | 内容 | 预计工期 | 前置依赖 |
|-----|------|---------|---------|
| **Week 1** | Phase 1：修复离线加载 + QMD patch | 1 天 | 无 |
| **Week 1** | Phase 2：分块策略重构 + chunks 表 | 2-3 天 | Phase 1 |
| **Week 2** | Phase 3：切换检索到 QMD | 2 天 | Phase 2 |
| **Week 2** | Phase 4：上下文扩展 | 1-2 天 | Phase 3 |
| **Week 3** | Phase 5：查询扩展（HyDE） | 2 天 | Phase 3 |

**建议**：Phase 1 和 Phase 2 可以并行启动。Phase 1 的验证测试通过后再大规模改分块逻辑。

---

## 六、风险与备选

| 风险 | 影响 | 备选方案 |
|-----|------|---------|
| QMD patch 后仍无法工作 | 无法使用 hybrid_search | 改用 `faiss-cpu` 自建内存索引 |
| text2vec 效果仍不理想 | 检索质量提升有限 | 找可联网机器下载 Qwen3 模型，拷贝到缓存目录 |
| chunks 表数据量过大 | MySQL 性能下降 | chunks 表只存元信息，文本存在文件/QMD |
| 分块后 clause 展示受影响 | 前端显示碎片化 | clauses 表保留独立，chunks 仅用于检索 |

---

## 七、验证标准

每个 Phase 完成后需要验证：

1. **Phase 1**：`pytest tests/test_qmd_search.py -v` 通过，确认使用的是 text2vec
2. **Phase 2**：上传一篇文档，检查 `chunks` 表记录数 > `clauses` 表记录数（证明长条款被切分了）
3. **Phase 3**：搜索响应时间 < 1s（之前全表扫描可能几秒），结果包含 score
4. **Phase 4**：搜索一个长条款中间的内容，确认能召回（之前可能召回不到）
5. **Phase 5**：对比相同 query 扩展前后的召回率（用已知答案的测试 case）
