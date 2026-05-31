import asyncio
import json
import logging
import re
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


def _renumber_outline_tree(nodes: list, prefix: str = "") -> list:
    """Recursively renumber outline nodes."""
    result = []
    for i, node in enumerate(nodes, 1):
        node_id = f"{prefix}{i}" if prefix else str(i)
        children = node.get("children", [])
        renumbered = {
            "id": node_id,
            "title": node.get("title", ""),
            "description": node.get("description", ""),
            "source_requirement_id": node.get("source_requirement_id", ""),
            "children": _renumber_outline_tree(children, f"{node_id}.") if children else [],
        }
        result.append(renumbered)
    return result


def _flatten_leaf_nodes(nodes: list, parent_title: str = "") -> list:
    """Extract all leaf nodes from a tree into a flat list with full path titles.

    Each leaf gets: id, title, full_title (e.g. "章标题 > 节标题 > 条标题"),
    description, source_requirement_id, depth.
    """
    leaves = []
    for node in nodes:
        title = node.get("title", "")
        full_title = f"{parent_title} > {title}" if parent_title else title
        children = node.get("children", [])
        if not children:
            leaves.append({
                "id": node.get("id", ""),
                "title": title,
                "full_title": full_title,
                "description": node.get("description", ""),
                "source_requirement_id": node.get("source_requirement_id", ""),
                "depth": full_title.count(" > ") + 1,
            })
        else:
            leaves.extend(_flatten_leaf_nodes(children, full_title))
    return leaves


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
    """Analyze tender document and extract structured information.

    Message order optimized for Prompt Cache:
    1. system (stable role/format)
    2. user: tender text (stable large block)
    3. user: reference (semi-stable)
    4. user: task instruction (diff — varies per call)
    """
    if not DEEPSEEK_API_KEY:
        return _fallback_analysis(tender_text)

    messages = [
        {"role": "system", "content": BID_ANALYSIS_SYSTEM},
        {"role": "user", "content": f"【招标文件原文】\n{tender_text[:80000]}"},
    ]
    if reference_text:
        messages.append({"role": "user", "content": f"【参考标书】\n{reference_text[:6000]}"})
    messages.append({
        "role": "user",
        "content": f"【任务】请分析上述招标文件，提取结构化信息并按 JSON 格式返回。包含以下字段：\n"
        f'{{"project_name": "", "budget": "", "duration": "", '
        f'"qualification_requirements": [], "scoring_criteria": [], '
        f'"technical_requirements": [], "submission_requirements": [], '
        f'"reference_summary": ""}}'
    })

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
                    "messages": messages,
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
    """Generate bid outline as 3-level tree with validation and self-repair.

    Message order optimized for Prompt Cache:
    1. system (stable role/format)
    2. user: tender analysis (stable large block)
    3. user: company info (stable large block)
    4. user: task instruction (diff — varies per call)

    Uses max 3 attempts with validation feedback for self-correction.
    """
    if not DEEPSEEK_API_KEY:
        return {"outline": _fallback_outline_tree()}

    company_info_dict = get_company_info()
    company_text = _format_company_info_for_prompt(company_info_dict)

    analysis_json = json.dumps(analysis, ensure_ascii=False, indent=2)

    base_messages = [
        {"role": "system", "content": BID_OUTLINE_SYSTEM},
        {"role": "user", "content": f"【招标分析】\n{analysis_json}"},
        {"role": "user", "content": f"【企业信息】\n{company_text}"},
    ]

    max_attempts = 3
    last_error = ""

    for attempt in range(max_attempts):
        task_msg = "【任务】请根据上述信息生成三级标书提纲，每个节点需包含 title、description 和 source_requirement_id。返回 JSON 格式。"
        if attempt > 0:
            task_msg += f"\n\n【前次输出的问题】\n{last_error}\n请修正后重新输出，确保每个节点都有 title 字段且结构正确。"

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
                        "messages": base_messages + [{"role": "user", "content": task_msg}],
                        "temperature": 0.3,
                        "response_format": {"type": "json_object"},
                    },
                )

                if response.status_code != 200:
                    if attempt < max_attempts - 1:
                        last_error = f"API returned {response.status_code}"
                        continue
                    return {"outline": _fallback_outline_tree()}

                data = response.json()
                raw_content = data["choices"][0]["message"]["content"] or ""

                # Repair and parse
                repaired = _repair_outline_json(raw_content)
                result = json.loads(repaired)
                raw_outline = result.get("outline", [])

                if not raw_outline:
                    last_error = "empty outline"
                    if attempt < max_attempts - 1:
                        continue
                    return {"outline": _fallback_outline_tree()}

                # Validate
                validation = _validate_outline_tree(raw_outline)
                if validation["valid"]:
                    outline = _renumber_outline_tree(raw_outline)
                    return {"outline": outline}

                last_error = "; ".join(validation["errors"][:3])
                logger.warning("Outline validation failed (attempt %d/%d): %s",
                               attempt + 1, max_attempts, last_error)

        except (json.JSONDecodeError, KeyError) as e:
            last_error = str(e)
            logger.warning("Outline parse error (attempt %d/%d): %s",
                           attempt + 1, max_attempts, last_error)
            continue
        except httpx.HTTPError as e:
            logger.exception("Outline generation HTTP error (attempt %d/%d): %s",
                             attempt + 1, max_attempts, e)
            last_error = str(e)
            continue

    logger.warning("Outline generation failed after %d attempts: %s", max_attempts, last_error)
    return {"outline": _fallback_outline_tree()}


def _validate_outline_tree(nodes: list, max_nodes: int = 100) -> dict:
    """Validate an outline tree structure. Returns {valid: bool, errors: [str]}."""
    errors = []

    if not isinstance(nodes, list):
        return {"valid": False, "errors": ["outline must be a list"]}

    if len(nodes) > max_nodes:
        return {"valid": False, "errors": [f"too many nodes: {len(nodes)} > {max_nodes}"]}

    def _check_node(node, depth=1, path=""):
        errs = []
        if not isinstance(node, dict):
            errs.append(f"{path}: node must be a dict")
            return errs
        if not node.get("title"):
            errs.append(f"{path}: missing title")
        children = node.get("children", [])
        if children and not isinstance(children, list):
            errs.append(f"{path}: children must be a list")
        elif children:
            for i, child in enumerate(children):
                child_path = f"{path}.{i+1}"
                errs.extend(_check_node(child, depth + 1, child_path))
        return errs

    for i, node in enumerate(nodes):
        path = str(i + 1)
        errors.extend(_check_node(node, 1, path))

    return {"valid": len(errors) == 0, "errors": errors}


def _repair_outline_json(raw_content: str) -> str:
    """Try to repair common JSON issues from LLM output."""
    content = raw_content.strip()

    # Remove markdown code fences
    content = re.sub(r'^```(?:json)?\s*', '', content)
    content = re.sub(r'\s*```$', '', content)

    # Try to find JSON object/array boundaries
    first_brace = content.find('{')
    first_bracket = content.find('[')
    if first_brace >= 0 and first_bracket >= 0:
        start = min(first_brace, first_bracket)
    elif first_brace >= 0:
        start = first_brace
    elif first_bracket >= 0:
        start = first_bracket
    else:
        return raw_content

    return content[start:]


def _fallback_outline_tree() -> list:
    """Return a fallback 3-level outline tree."""
    return [
        {
            "id": "1", "title": "公司概况与技术实力", "description": "介绍公司基本情况和技术能力",
            "source_requirement_id": "", "children": [
                {"id": "1.1", "title": "公司简介", "description": "注册资金、经营范围、资质等级",
                 "source_requirement_id": "", "children": []},
                {"id": "1.2", "title": "技术团队", "description": "核心技术人员及职称",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "2", "title": "项目理解与总体方案", "description": "对招标需求的理解和总体思路",
            "source_requirement_id": "", "children": [
                {"id": "2.1", "title": "项目背景分析", "description": "对项目需求的理解",
                 "source_requirement_id": "", "children": []},
                {"id": "2.2", "title": "总体技术路线", "description": "技术方案框架",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "3", "title": "详细技术方案", "description": "核心技术方案详细描述",
            "source_requirement_id": "", "children": [
                {"id": "3.1", "title": "技术方案设计", "description": "方案详细设计",
                 "source_requirement_id": "", "children": []},
                {"id": "3.2", "title": "关键技术指标", "description": "技术参数和指标",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "4", "title": "项目组织与人员配置", "description": "项目团队和人员安排",
            "source_requirement_id": "", "children": [
                {"id": "4.1", "title": "项目组织结构", "description": "组织架构图和管理体系",
                 "source_requirement_id": "", "children": []},
                {"id": "4.2", "title": "项目团队人员", "description": "项目经理及核心成员",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "5", "title": "项目进度计划", "description": "项目时间安排和里程碑",
            "source_requirement_id": "", "children": [
                {"id": "5.1", "title": "进度安排", "description": "各阶段时间节点",
                 "source_requirement_id": "", "children": []},
                {"id": "5.2", "title": "里程碑计划", "description": "关键里程碑",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "6", "title": "质量保证措施", "description": "质量管理体系和保证措施",
            "source_requirement_id": "", "children": [
                {"id": "6.1", "title": "质量管理体系", "description": "质量标准和流程",
                 "source_requirement_id": "", "children": []},
                {"id": "6.2", "title": "质量保证措施", "description": "具体保证措施",
                 "source_requirement_id": "", "children": []},
            ]
        },
        {
            "id": "7", "title": "服务承诺与后续保障", "description": "售后服务和技术支持",
            "source_requirement_id": "", "children": [
                {"id": "7.1", "title": "服务承诺", "description": "服务内容和标准",
                 "source_requirement_id": "", "children": []},
                {"id": "7.2", "title": "后续保障", "description": "长期技术支持",
                 "source_requirement_id": "", "children": []},
            ]
        },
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
    """Stream-generate a single bid chapter.

    Message order optimized for Prompt Cache:
    1. system (stable role/format)
    2. user: analysis (stable large block)
    3. user: company info (stable large block)
    4. user: outline + instruction (diff — task changes per chapter)
    """
    if not DEEPSEEK_API_KEY:
        yield f"data: {json.dumps({'error': 'DeepSeek API 未配置'})}\n\n"
        return

    company_text = _format_company_info_for_prompt(company_info_dict)
    analysis_json = json.dumps(analysis, ensure_ascii=False, indent=2)

    prev_titles = [pc["title"] for pc in previous_chapters]
    prev_titles_str = "\n".join(f"- {t}" for t in prev_titles) if prev_titles else "（尚无已生成章节）"
    outline_str = "\n".join(f"- {item}" for item in outline)

    ref_section = ""
    if reference_text:
        ref_section = f"\n\n【参考标书风格参考】\n{reference_text[:4000]}"

    messages = [
        {"role": "system", "content": BID_CHAPTER_SYSTEM},
        {"role": "user", "content": f"【项目概述与招标要求】\n{analysis_json}"},
        {"role": "user", "content": f"【企业信息】\n{company_text}"},
        {"role": "user", "content": (
            f"【完整提纲】\n{outline_str}\n"
            f"{ref_section}\n\n"
            f"【已生成的上一章节标题】\n{prev_titles_str}\n\n"
            f"---\n\n"
            f"【任务】\n"
            f"请撰写第 {chapter_index}/{total_chapters} 章的正文内容。\n"
            f"章节：{chapter_title}"
        )},
    ]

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


async def _generate_single_chapter_stream(
    leaf: dict,
    analysis_json: str,
    company_text: str,
    outline_json: str,
    content_map: dict,
    reference_text: str = "",
) -> AsyncGenerator[str, None]:
    """Generate a single leaf chapter with streaming from the DeepSeek API.

    Yields raw content chunks (not SSE formatted).
    """
    existing_ids = list(content_map.keys())
    existing_titles_lines = []
    for lf in _flatten_leaf_nodes(json.loads(outline_json) if isinstance(outline_json, str) else outline_json):
        if lf['id'] in existing_ids and content_map.get(lf['id']):
            existing_titles_lines.append(f"- {lf['full_title']}")
    existing_str = "\n".join(existing_titles_lines) if existing_titles_lines else "（尚无已生成章节）"

    ref_section = ""
    if reference_text:
        ref_section = f"\n\n【参考标书风格参考】\n{reference_text[:4000]}"

    user_prompt = (
        f"【完整提纲】\n{outline_json}\n\n"
        f"【已生成的相关章节】\n{existing_str}\n"
        f"{ref_section}\n\n"
        f"---\n\n"
        f"【任务】\n"
        f"请撰写以下章节的正文内容（不含章节标题）：\n"
        f"章节：{leaf['full_title']}\n"
        f"写作要点：{leaf.get('description', '')}\n"
        f"对应招标要求：{leaf.get('source_requirement_id', '无')}"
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
                    {"role": "user", "content": f"【招标分析】\n{analysis_json}"},
                    {"role": "user", "content": f"【企业信息】\n{company_text}"},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
                "stream": True,
            },
        ) as response:
            if response.status_code != 200:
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


async def generate_all_chapters(
    outline: list,
    analysis: dict,
    company_info_dict: dict,
    reference_text: str = "",
    max_concurrent: int = 4,
) -> AsyncGenerator[str, None]:
    """Generate all chapters concurrently. Yields SSE events.

    Strategy: group leaves by parent, process groups sequentially,
    leaves within each group concurrently.
    """
    if not DEEPSEEK_API_KEY:
        yield f"data: {json.dumps({'error': 'DeepSeek API 未配置'})}\n\n"
        return

    company_text = _format_company_info_for_prompt(company_info_dict)
    analysis_json = json.dumps(analysis, ensure_ascii=False, indent=2, default=str)
    outline_json = json.dumps(outline, ensure_ascii=False, indent=2, default=str)

    leaves = _flatten_leaf_nodes(outline)
    total = len(leaves)
    if total == 0:
        yield f"data: {json.dumps({'error': '没有可生成的章节'})}\n\n"
        return

    # Group leaves by parent id (first segment of id before last dot)
    groups = {}
    for leaf in leaves:
        parent_key = leaf["id"].rpartition(".")[0] if "." in leaf["id"] else leaf["id"]
        groups.setdefault(parent_key, []).append(leaf)

    completed = 0
    content_map = {}

    # Process groups sequentially
    for group_key in sorted(groups.keys(), key=lambda k: [int(x) for x in k.split(".")]):
        group_leaves = groups[group_key]
        semaphore = asyncio.Semaphore(max_concurrent)

        async def generate_one(leaf: dict) -> dict:
            nonlocal completed
            chapter_content = ""
            async with semaphore:
                try:
                    async for chunk in _generate_single_chapter_stream(
                        leaf=leaf,
                        analysis_json=analysis_json,
                        company_text=company_text,
                        outline_json=outline_json,
                        content_map=content_map,
                        reference_text=reference_text,
                    ):
                        chapter_content += chunk
                        yield f"data: {json.dumps({'chunk': chunk, 'node_id': leaf['id'], 'done': False})}\n\n"
                except Exception as e:
                    logger.exception(f"Failed to generate {leaf['full_title']}")
                    chapter_content = f"【生成失败: {e}】"

                content_map[leaf["id"]] = chapter_content
                completed += 1
                yield f"data: {json.dumps({'progress': completed / total, 'completed': completed, 'total': total, 'node_id': leaf['id'], 'done': True})}\n\n"

        # Launch all leaves in this group concurrently
        tasks = []
        for leaf in group_leaves:
            tasks.append(generate_one(leaf))

        # Collect results as they complete
        for coro in asyncio.as_completed(tasks):
            async for item in await coro:
                yield item

    # All done
    yield f"data: {json.dumps({'progress': 1.0, 'completed': total, 'total': total, 'all_done': True})}\n\n"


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
