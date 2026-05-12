from typing import List, AsyncGenerator
import httpx
import json
from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL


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
