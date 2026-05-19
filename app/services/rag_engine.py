import logging
import re
from typing import List

from app.services.document_indexer import DocumentIndexer
from app import config

logger = logging.getLogger(__name__)


class RagEngine:
    """检索增强生成引擎。"""

    def __init__(self):
        self.indexer = DocumentIndexer()

    def ask(self, query: str, context_chunks: int = 5) -> dict:
        """RAG 问答流程。"""
        # 1. 检索
        results = self.indexer.search(query, top_k=context_chunks, rerank=True)
        if not results:
            return {
                "question": query,
                "answer": "未找到相关规范条款，请尝试使用更具体的关键词。",
                "sources": [],
                "referenced_assets": [],
            }

        # 2. 构建上下文
        context_parts = []
        sources = []
        for r in results:
            source = {
                "doc_code": r.metadata.get("code", r.document_id),
                "clause_number": self._extract_clause_number(r.text),
                "content": r.text[:1000],
                "score": round(r.score, 4),
            }
            sources.append(source)
            context_parts.append(
                f"[来源: {source['doc_code']} 第 {source['clause_number']} 条]\n{r.text}\n"
            )

        context = "\n---\n".join(context_parts)

        # 3. 调用 LLM
        answer = self._call_llm(query, context)

        return {
            "question": query,
            "answer": answer,
            "sources": sources,
            "referenced_assets": [],  # 后续从 MySQL 查关联图表
        }

    def _extract_clause_number(self, text: str) -> str:
        match = re.search(r"^(?:#+\s+)?([\d.]+)", text.strip())
        return match.group(1) if match else ""

    def _call_llm(self, question: str, context: str) -> str:
        if not config.DEEPSEEK_API_KEY:
            return "[AI 总结功能未配置，仅展示检索结果]"

        try:
            import requests
            prompt = f"""你是一个测绘地理信息领域的专业助手。请根据以下规范条款回答用户问题。
如果条款中包含表格数据，请完整引用表格内容。

相关规范条款：
---
{context}
---

用户问题：{question}

请给出准确、专业的回答，并标注来源规范编号和条款号。"""

            response = requests.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                },
                timeout=60,
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]
        except Exception:
            logger.exception("LLM call failed")
            return "[AI 回答生成失败，请参考下方来源条款]"
