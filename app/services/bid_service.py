import json
import logging
from typing import AsyncGenerator, List, Optional

import httpx

from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
from app.database import get_connection, company_info
from app.services.prompts.bid_prompts import (
    BID_ANALYSIS_SYSTEM,
    BID_OUTLINE_SYSTEM,
    BID_CHAPTER_SYSTEM,
)

logger = logging.getLogger(__name__)


def _normalize_requirements(items: list, prefix: str) -> list:
    """Ensure each requirement has an id. Accepts both [str] and [{id, text}]."""
    result = []
    for i, item in enumerate(items):
        if isinstance(item, str):
            result.append({"id": f"{prefix}{i+1}", "text": item})
        elif isinstance(item, dict):
            result.append({
                "id": item.get("id", f"{prefix}{i+1}"),
                "text": item.get("text") or "",
            })
    return result


CATEGORY_LABELS = {
    "basic_info": "单位概况",
    "personnel": "人员信息",
    "qualification": "资质证书",
    "award": "获奖情况",
    "other": "其他",
}


def get_company_info() -> dict:
    """Fetch all company info from the database, grouped by category."""
    conn = get_connection()
    try:
        rows = conn.execute(
            company_info.select().order_by(company_info.c.category, company_info.c.sort_order)
        ).fetchall()
    finally:
        conn.close()

    grouped = {}
    for row in rows:
        cat = row.category
        if cat not in grouped:
            grouped[cat] = []
        grouped[cat].append({
            "id": row.id,
            "title": row.title,
            "content": row.content or "",
            "file_paths": json.loads(row.file_paths) if row.file_paths else [],
        })
    return grouped


def _format_company_info_for_prompt(company_info_dict: dict) -> str:
    """Format company info into a readable text block for LLM prompts."""
    if not company_info_dict:
        return "（未设置企业信息）"

    parts = []
    for cat_key, cat_label in CATEGORY_LABELS.items():
        items = company_info_dict.get(cat_key, [])
        if not items:
            continue
        parts.append(f"【{cat_label}】")
        for item in items:
            title = item.get("title", "")
            content = item.get("content", "")
            if title and content:
                parts.append(f"- {title}: {content}")
            elif title:
                parts.append(f"- {title}")
            elif content:
                parts.append(f"- {content}")
        parts.append("")

    return "\n".join(parts).strip()


async def analyze_bid_document(tender_text: str, reference_text: str = "") -> dict:
    """Analyze tender document and extract structured information."""
    if not DEEPSEEK_API_KEY:
        return _fallback_analysis(tender_text)

    # Build prompt with reference text if available
    ref_section = ""
    if reference_text:
        ref_section = f"\n\n【参考标书摘要】\n以下为历史中标标书内容，请分析其风格特征：\n{reference_text[:6000]}"

    user_prompt = (
        f"请分析以下招标文件内容，提取关键结构化信息。\n\n"
        f"【招标文件】\n{tender_text[:80000]}{ref_section}\n\n"
        f"请严格按照 JSON 格式返回，包含以下字段：\n"
        f'{{"project_name": "", "budget": "", "duration": "", '
        f'"qualification_requirements": [], "scoring_criteria": [], '
        f'"technical_requirements": [], "submission_requirements": [], '
        f'"reference_summary": ""}}'
    )

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.post(
                f"{DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": BID_ANALYSIS_SYSTEM},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                },
            )

            if response.status_code != 200:
                logger.warning("Bid analysis API returned %s", response.status_code)
                return _fallback_analysis(tender_text)

            data = response.json()
            content = data["choices"][0]["message"]["content"] or ""
            result = json.loads(content)
            if isinstance(result.get("scoring_criteria"), list):
                result["scoring_criteria"] = _normalize_requirements(result["scoring_criteria"], "SC")
            if isinstance(result.get("technical_requirements"), list):
                result["technical_requirements"] = _normalize_requirements(result["technical_requirements"], "TR")
            return result

    except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
        logger.exception("Bid analysis failed: %s", e)
        return _fallback_analysis(tender_text)


def _fallback_analysis(text: str) -> dict:
    """Return a minimal analysis when the API is unavailable."""
    return {
        "project_name": "",
        "budget": "",
        "duration": "",
        "qualification_requirements": [],
        "scoring_criteria": [],
        "technical_requirements": [],
        "submission_requirements": [],
        "reference_summary": "",
    }


async def generate_outline(analysis: dict) -> dict:
    """Generate bid outline based on analysis and company info."""
    if not DEEPSEEK_API_KEY:
        return {"outline": _fallback_outline()}

    company_info_dict = get_company_info()
    company_text = _format_company_info_for_prompt(company_info_dict)

    analysis_json = json.dumps(analysis, ensure_ascii=False, indent=2)

    user_prompt = (
        f"【招标分析】\n{analysis_json}\n\n"
        f"【企业信息】\n{company_text}\n\n"
        f"请根据上述信息生成标书提纲，返回 JSON 格式：\n"
        f'{{"outline": ["章标题1", "章标题2 > 节标题", ...]}}'
    )

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": BID_OUTLINE_SYSTEM},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.3,
                    "response_format": {"type": "json_object"},
                },
            )

            if response.status_code != 200:
                return {"outline": _fallback_outline()}

            data = response.json()
            content = data["choices"][0]["message"]["content"] or ""
            result = json.loads(content)
            if "outline" not in result or not result["outline"]:
                return {"outline": _fallback_outline()}
            return result

    except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
        logger.exception("Outline generation failed: %s", e)
        return {"outline": _fallback_outline()}


def _fallback_outline() -> List[str]:
    return [
        "公司概况与技术实力",
        "项目理解与总体方案",
        "详细技术方案",
        "项目组织与人员配置",
        "项目进度计划",
        "质量保证措施",
        "服务承诺与后续保障",
    ]


async def generate_chapter_stream(
    chapter_title: str,
    chapter_index: int,
    total_chapters: int,
    analysis: dict,
    company_info_dict: dict,
    outline: List[str],
    previous_chapters: List[dict],
    reference_text: str = "",
) -> AsyncGenerator[str, None]:
    """Stream-generate a single bid chapter."""
    if not DEEPSEEK_API_KEY:
        yield f"data: {json.dumps({'error': 'DeepSeek API 未配置'})}\n\n"
        return

    company_text = _format_company_info_for_prompt(company_info_dict)
    analysis_json = json.dumps(analysis, ensure_ascii=False, indent=2)

    # Build context
    prev_titles = [pc["title"] for pc in previous_chapters]
    prev_titles_str = "\n".join(f"- {t}" for t in prev_titles) if prev_titles else "（尚无已生成章节）"

    outline_str = "\n".join(f"- {item}" for item in outline)

    ref_section = ""
    if reference_text:
        ref_section = f"\n\n【参考标书风格参考（以下为历史中标标书节选，供参考其表达风格）】\n{reference_text[:4000]}"

    user_prompt = (
        f"【项目概述与招标要求】\n{analysis_json}\n\n"
        f"【企业信息】\n{company_text}\n\n"
        f"【标书提纲】\n{outline_str}\n\n"
        f"【已生成的上一章节标题】\n{prev_titles_str}\n\n"
        f"【当前章节】\n第 {chapter_index}/{total_chapters} 章：{chapter_title}\n"
        f"{ref_section}\n\n"
        f"请撰写该章节的正文内容。"
    )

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
                "messages": [
                    {"role": "system", "content": BID_CHAPTER_SYSTEM},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
                "stream": True,
            },
        ) as response:
            if response.status_code != 200:
                error_body = await response.aread()
                yield f"data: {json.dumps({'error': f'API returned {response.status_code}'})}\n\n"
                return

            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        yield f"data: {json.dumps({'chunk': '', 'done': True})}\n\n"
                        break
                    try:
                        parsed = json.loads(data)
                        chunk = parsed["choices"][0]["delta"].get("content", "")
                        if chunk:
                            yield f"data: {json.dumps({'chunk': chunk, 'done': False})}\n\n"
                    except (json.JSONDecodeError, KeyError):
                        continue


def strip_meta_commentary(text: str) -> str:
    """Remove AI meta-commentary from the beginning of generated text."""
    lines = text.strip().split("\n")
    skip_patterns = [
        "好的", "好的，", "下面", "我来", "让我", "根据", "为您",
        "尊敬的", "首先", "现在", "开始", "为您撰写", "为你",
    ]
    while lines:
        first = lines[0].strip()
        if any(first.startswith(p) for p in skip_patterns):
            if len(first) < 30 and not first.startswith("#"):
                lines.pop(0)
                continue
        break
    return "\n".join(lines).strip()
