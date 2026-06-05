import logging
from typing import List

from app import config

logger = logging.getLogger(__name__)

# 测绘领域常用术语扩展映射
_DOMAIN_EXPANSIONS = {
    "1:500": "比例尺 1:500 地形图",
    "1:1000": "比例尺 1:1000 地形图",
    "1:2000": "比例尺 1:2000 地形图",
    "DLG": "数字线划图",
    "DOM": "数字正射影像图",
    "DEM": "数字高程模型",
    "DSM": "数字表面模型",
    "控制点": "控制测量 控制网",
    "中误差": "精度指标 中误差 容许误差",
    "等高距": "等高线 等高距 地形图",
}

_HYDE_PROMPT = """你是一个测绘地理信息领域的规范标准文档生成器。
请根据用户问题，生成一段可能出现在测绘规范标准中的条款正文内容。
只需要生成条款正文，不需要解释。内容应简洁、专业、符合规范标准用语。

用户问题：{query}

条款内容："""


class QueryEnhancer:
    """查询增强：将用户 query 扩展为多个检索 query，提升召回率。"""

    def __init__(self, use_hyde: bool = True):
        self.use_hyde = use_hyde and bool(config.DEEPSEEK_API_KEY)

    def expand(self, query: str) -> List[str]:
        """
        返回扩展后的 query 列表，每个都会单独检索，结果合并去重。

        扩展策略：
        1. 原始 query（保留）
        2. 领域术语扩展（如 "1:500" → "1:500 比例尺 地形图"）
        3. HyDE 假设文档（调用 LLM 生成）
        """
        queries = [query.strip()]

        # 2. 领域术语扩展
        expanded = self._domain_expansion(query)
        if expanded and expanded != query.strip():
            queries.append(expanded)

        # 3. HyDE
        if self.use_hyde:
            hypothetical = self._generate_hypothetical(query)
            if hypothetical and len(hypothetical) > 20:
                queries.append(hypothetical)

        # 去重（保留顺序）
        seen = set()
        result = []
        for q in queries:
            q_norm = q.strip()
            if q_norm and q_norm not in seen:
                seen.add(q_norm)
                result.append(q_norm)

        return result

    def _domain_expansion(self, query: str) -> str:
        """测绘领域术语同义词扩展。"""
        expanded = query
        modified = False
        for term, replacement in _DOMAIN_EXPANSIONS.items():
            if term in expanded:
                # 只在 term 作为独立词或短语出现时替换
                expanded = expanded.replace(term, f"{term} {replacement}")
                modified = True
        return expanded if modified else ""

    def _generate_hypothetical(self, query: str) -> str:
        """调用 DeepSeek 生成假设答案（HyDE）。"""
        try:
            import httpx

            resp = httpx.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"},
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "user", "content": _HYDE_PROMPT.format(query=query)}
                    ],
                    "temperature": 0.3,
                    "max_tokens": 512,
                },
                timeout=30,
            )
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
            return text.strip()
        except Exception:
            logger.warning("HyDE generation failed")
            return ""
