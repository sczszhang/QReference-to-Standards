import asyncio
import json
import logging
import re
from typing import AsyncGenerator, List, Optional

import httpx

from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
from app.database import get_connection, company_info
from app.services.prompts import strip_meta_commentary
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


def _serialize_outline_for_prompt(nodes: list, level: int = 0) -> str:
    """将 outline 树序列化为缩进文本，用于 LLM prompt。"""
    lines = []
    for node in nodes:
        prefix = "  " * level
        lines.append(f"{prefix}{node.get('id', '')}. {node.get('title', '')}")
        children = node.get("children", [])
        if children:
            lines.append(_serialize_outline_for_prompt(children, level + 1))
    return "\n".join(lines)


def _check_requirement_coverage(outline: list, analysis: dict) -> list[str]:
    """验证每个评分标准和技术要求至少被一个叶子节点引用。

    返回未被覆盖的 requirement id 列表。
    """
    covered_ids = set()
    for leaf in _flatten_leaf_nodes(outline):
        req_ids = leaf.get("source_requirement_id", "")
        if req_ids:
            for rid in req_ids.split(","):
                covered_ids.add(rid.strip())

    all_reqs = (
        analysis.get("scoring_criteria", []) +
        analysis.get("technical_requirements", [])
    )
    missing = []
    for req in all_reqs:
        req_id = req.get("id", "")
        if req_id and req_id not in covered_ids:
            missing.append(req_id)
    return missing


CATEGORY_LABELS = {
    "basic_info": "单位概况",
    "personnel": "人员信息",
    "qualification": "资质证书",
    "award": "获奖情况",
    "performance": "过往业绩",
    "other": "其他",
}


def get_company_info(company_id: int = None) -> dict:
    """Fetch all company info from the database, grouped by category.
    Optionally filter by company_id.
    """
    conn = get_connection()
    try:
        query = company_info.select()
        if company_id:
            query = query.where(company_info.c.company_id == company_id)
        rows = conn.execute(query.order_by(company_info.c.category, company_info.c.sort_order)).fetchall()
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
            "content": row.content or "{}",
            "file_paths": json.loads(row.file_paths) if row.file_paths else {},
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
            content = item.get("content", "{}")
            file_paths = item.get("file_paths", {})

            # Parse structured JSON content
            try:
                fields = json.loads(content) if isinstance(content, str) else content
            except json.JSONDecodeError:
                fields = {"内容": content}

            if title:
                parts.append(f"- {title}")
            for k, v in fields.items():
                if v:
                    parts.append(f"  - {k}: {v}")
            if file_paths:
                parts.append(f"  - 附件: {', '.join(file_paths.keys())}")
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
            error_parts = []
            if last_error:
                error_parts.append(f"结构问题: {last_error}")
            # Coverage check is now done inline above, but we can also reflect on it
            task_msg += (
                f"\n\n【前次输出的问题】\n{last_error}\n"
                "请反思：1) 为什么这些评分项被遗漏？"
                "2) 应该在哪个章节下补充？"
                "3) 确保每个遗漏的评分项至少对应一个叶子节点。"
                "修正后重新输出，确保每个节点都有 title 字段且结构正确。"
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

                # Validate structure
                validation = _validate_outline_tree(raw_outline)
                if validation["valid"]:
                    # Check requirement coverage
                    coverage_gaps = _check_requirement_coverage(raw_outline, analysis)
                    if not coverage_gaps:
                        outline = _renumber_outline_tree(raw_outline)
                        return {"outline": outline}
                    last_error = f"以下评分项未被目录覆盖: {', '.join(coverage_gaps)}"
                    logger.warning("Outline coverage failed (attempt %d/%d): %s",
                                   attempt + 1, max_attempts, last_error)
                    if attempt < max_attempts - 1:
                        continue
                    # Last attempt: return anyway with gaps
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


async def _api_stream_chunks(messages: list) -> AsyncGenerator[str, None]:
    """Shared helper: stream chat-completion chunks from DeepSeek API.

    Yields raw content deltas (not SSE-formatted). Returns silently on error.
    """
    if not DEEPSEEK_API_KEY:
        return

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
                yield f"data: {json.dumps({'error': f'API returned {response.status_code}'})}\n\n"
                return

            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        return
                    try:
                        parsed = json.loads(data)
                        chunk = parsed["choices"][0]["delta"].get("content", "")
                        if chunk:
                            yield chunk
                    except (json.JSONDecodeError, KeyError):
                        continue


async def generate_chapter_stream(
    chapter_title: str,
    chapter_index: int,
    total_chapters: int,
    analysis: dict,
    company_info_dict: dict,
    outline: List[dict],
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
    outline_str = _serialize_outline_for_prompt(outline)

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

    async for chunk in _api_stream_chunks(messages):
        yield f"data: {json.dumps({'chunk': chunk, 'done': False})}\n\n"
    yield f"data: {json.dumps({'chunk': '', 'done': True})}\n\n"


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
    outline_list = json.loads(outline_json) if isinstance(outline_json, str) else outline_json
    existing_ids = list(content_map.keys())
    existing_titles_lines = []
    for lf in _flatten_leaf_nodes(outline_list):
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

    messages = [
        {"role": "system", "content": BID_CHAPTER_SYSTEM},
        {"role": "user", "content": f"【招标分析】\n{analysis_json}"},
        {"role": "user", "content": f"【企业信息】\n{company_text}"},
        {"role": "user", "content": user_prompt},
    ]
    async for chunk in _api_stream_chunks(messages):
        yield chunk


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
    semaphore = asyncio.Semaphore(max_concurrent)

    # Process groups sequentially
    for group_key in sorted(groups.keys(), key=lambda k: [int(x) for x in k.split(".")]):
        group_leaves = groups[group_key]
        queue: asyncio.Queue = asyncio.Queue()

        async def produce(leaf: dict):
            """Generate one leaf and push chunks/progress into the queue."""
            async with semaphore:
                chapter_content = ""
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
                        await queue.put(("chunk", leaf["id"], chunk))
                except Exception as e:
                    logger.exception("Failed to generate %s", leaf["full_title"])
                    chapter_content = f"【生成失败: {e}】"

                content_map[leaf["id"]] = chapter_content
                nonlocal completed
                completed += 1
                await queue.put(("done", leaf["id"], completed))

        # Start concurrent producers for this group
        tasks = [asyncio.create_task(produce(leaf)) for leaf in group_leaves]
        remaining = len(tasks)

        # Consume queue: yield chunks as they arrive, track completion
        while remaining > 0:
            msg = await queue.get()
            if msg[0] == "chunk":
                _, node_id, chunk = msg
                yield f"data: {json.dumps({'chunk': chunk, 'node_id': node_id, 'done': False})}\n\n"
            elif msg[0] == "done":
                _, node_id, comp = msg
                remaining -= 1
                yield f"data: {json.dumps({'progress': comp / total, 'completed': comp, 'total': total, 'node_id': node_id, 'done': True})}\n\n"

        # Ensure all tasks in this group have finished
        await asyncio.gather(*tasks, return_exceptions=True)

    # All done
    yield f"data: {json.dumps({'progress': 1.0, 'completed': total, 'total': total, 'all_done': True})}\n\n"


