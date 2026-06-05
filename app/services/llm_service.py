import json
import logging
import re
from typing import List, AsyncGenerator, Optional

import httpx

from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL

logger = logging.getLogger(__name__)


async def stream_summary(query: str, clause_texts: List[str]) -> AsyncGenerator[str, None]:
    """调用 DeepSeek API 流式生成总结"""
    if not DEEPSEEK_API_KEY:
        yield "data: " + json.dumps({"error": "DeepSeek API 未配置，请在环境变量中设置 DEEPSEEK_API_KEY"}) + "\n\n"
        return

    context = "\n\n".join([
        f"【条款 {i+1}】\n{text}"
        for i, text in enumerate(clause_texts)
    ])

    system_prompt = """你是一个测绘地理信息规范法规的知识助手。请根据用户的问题和检索到的规范条款，总结出核心要求。
要求：
1. 分条列举硬性要求（如必须、不得、应等）
2. 每条要求必须标注来源条款编号
3. 语言简洁准确，不添加条款中没有的内容
4. 如果条款中没有明确答案，如实说明"""

    user_prompt = f"""用户问题：{query}

检索到的相关条款：
{context}

请总结核心要求："""

    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream(
            "POST",
            f"{DEEPSEEK_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": DEEPSEEK_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                "stream": True,
                "temperature": 0.1
            }
        ) as response:
            if response.status_code != 200:
                error_body = await response.aread()
                yield f"data: {json.dumps({'error': f'API returned {response.status_code}: {error_body.decode()}'})}\n\n"
                return
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        break
                    yield f"data: {data}\n\n"


_STRUCTURE_SYSTEM_PROMPT = """你是一个中文文档的结构化专家。你的任务是将给定的 Markdown 格式文档解析为条款列表。

文档可能是以下类型之一：规范标准、收费标准、规章制度、法律法规等。不同类型文档的结构特点：
- 规范标准：按章节条款编号（如 5.3.2），正文、表格、公式混合
- 收费标准：包含大量费率表格、计费项目列表，条款编号可能按项目/条目编排，表格中的每一行都是重要信息

对于每个条款，你需要提取：
1. clause_number: 条款编号，如 "5.3.2" 或 "3.1"
2. title: 条款标题
3. content: 条款正文（保留 Markdown 格式，包括表格 HTML 和 LaTeX 公式）
4. type: 条款类型 — "normal"（正文）、"meta"（前言/范围/引用文件等元数据）、"appendix"（附录）
5. page: 页码（根据 Markdown 中的注释推断）
6. keywords: 3-5 个关键词

注意事项：
- 条款内容应包含该条款下的所有文本、表格和公式，不得截断或省略
- 对于收费标准文档，必须完整保留所有费率表格、计费项目及其价格/费率信息，表格中的每一行都是独立条款的一部分
- 目录、前言、引言等标记为 type=meta
- 附录标记为 type=appendix
- 不要遗漏任何条款
- 输出必须是合法的 JSON 数组，不要包含 Markdown 代码块标记

输出格式：
[
  {
    "clause_number": "5.3.2",
    "title": "平面控制",
    "content": "平面控制测量应包括下列内容：...",
    "type": "normal",
    "page": 10,
    "keywords": ["平面控制", "测量", "精度"]
  }
]"""


async def structure_document(markdown: str, max_retries: int = 2) -> List[dict]:
    """调用 DeepSeek API 将完整文档 Markdown 解析为结构化条款列表。"""
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DeepSeek API 未配置")

    # Truncate if markdown is too long (DeepSeek V4 Flash supports 128K context)
    max_md_chars = 120000
    truncated = markdown[:max_md_chars]
    if len(markdown) > max_md_chars:
        logger.warning("Markdown truncated from %d to %d chars", len(markdown), max_md_chars)

    user_prompt = f"请解析以下规范文档 Markdown 为条款 JSON：\n\n{truncated}"

    last_error = None
    for attempt in range(max_retries + 1):
        if attempt > 0:
            logger.info("Retrying structure_document (attempt %d/%d)", attempt + 1, max_retries + 1)

        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                response = await client.post(
                    f"{DEEPSEEK_BASE_URL}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": DEEPSEEK_MODEL,
                        "messages": [
                            {"role": "system", "content": _STRUCTURE_SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.05,
                        "max_tokens": 32768,
                    }
                )

                if response.status_code != 200:
                    error_body = response.text
                    raise RuntimeError(f"DeepSeek API returned {response.status_code}: {error_body[:500]}")

                data = response.json()
                content = data["choices"][0]["message"]["content"] or ""

                # Parse JSON from response — handle code-block-wrapped responses
                json_str = content.strip()
                if json_str.startswith("```"):
                    json_str = re.sub(r'^```(?:json)?\s*', '', json_str)
                    json_str = re.sub(r'\s*```$', '', json_str)

                clauses = json.loads(json_str)
                if not isinstance(clauses, list):
                    raise ValueError(f"Expected JSON array, got {type(clauses).__name__}")

                logger.info("DeepSeek structured %d clauses from document", len(clauses))
                return clauses

        except (json.JSONDecodeError, KeyError, RuntimeError) as e:
            last_error = e
            logger.warning("structure_document attempt %d failed: %s", attempt + 1, e)
            continue

    raise RuntimeError(f"Structure document failed after {max_retries + 1} attempts: {last_error}")


async def generate_stream(prompt: str, system_prompt: str = None) -> AsyncGenerator[str, None]:
    """Generate text with streaming, yielding content chunks.

    Each yielded value is a string chunk of content.
    """
    if not DEEPSEEK_API_KEY:
        return

    messages = [{"role": "user", "content": prompt}]
    if system_prompt:
        messages.insert(0, {"role": "system", "content": system_prompt})

    async with httpx.AsyncClient(timeout=300.0) as client:
        async with client.stream(
            "POST",
            f"{DEEPSEEK_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": DEEPSEEK_MODEL,
                "messages": messages,
                "temperature": 0.3,
                "stream": True,
            },
        ) as response:
            if response.status_code != 200:
                logger.warning("Stream API returned %s", response.status_code)
                return

            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        break
                    try:
                        parsed = json.loads(data)
                        chunk = parsed["choices"][0]["delta"].get("content", "")
                        if chunk:
                            yield chunk
                    except (json.JSONDecodeError, KeyError):
                        continue


def compute_md_offsets(clauses: List[dict], content_md: str) -> List[dict]:
    """Compute md_offset and md_length for each clause by locating its content
    in the full document markdown. Returns a new list with offsets populated."""
    result = []
    for clause in clauses:
        content = clause.get("content", "")
        if not content:
            clause["md_offset"] = 0
            clause["md_length"] = 0
            result.append(clause)
            continue

        # Use first 80 chars as fingerprint
        fingerprint = content[:80]
        offset = content_md.find(fingerprint)
        if offset >= 0:
            clause["md_offset"] = offset
            clause["md_length"] = len(content)
        else:
            # Fallback: try clause title
            title = clause.get("title", "")
            if title:
                offset = content_md.find(title)
            if offset >= 0:
                clause["md_offset"] = offset
                clause["md_length"] = len(content)
            else:
                clause["md_offset"] = 0
                clause["md_length"] = 0

        result.append(clause)
    return result
