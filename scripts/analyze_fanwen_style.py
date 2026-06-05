"""分析范文写作技巧并注入到 data/writing-notes/范文写作技巧.json。

工作流程：
1. 查询 style_analyzed_at IS NULL 的范文
2. 按标题关键词分组
3. 每组选 3 篇代表性样本
4. 调 LLM 提取写作技巧
5. 合并到 JSON 对应 section
6. 标记已分析

Usage:
    python scripts/analyze_fanwen_style.py              # 增量
    python scripts/analyze_fanwen_style.py --force       # 全量重跑
    python scripts/analyze_fanwen_style.py --dry-run     # 预览
"""
import asyncio
import json
import logging
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
from sqlalchemy import text

from app.database import get_connection
from app import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("analyze_fanwen_style")

NOTE_FILE = config.DATA_DIR / "writing-notes" / "范文写作技巧.json"
MAX_CONTENT_CHARS = 3000

# ── Category patterns: ordered list of (regex, category_name) ──
CATEGORY_PATTERNS: List[Tuple[str, str]] = [
    (r"^在.*上(的)?讲话", "讲话稿"),
    (r"^《求是》社论", "社论"),
    (r"社论$", "社论"),
    (r"^深度调研", "调研报告"),
    (r"调查$", "调研报告"),
    (r"^体系化学理化研究阐释", "理论文章"),
    (r"^学习问答", "学习问答"),
    (r"^学习好贯彻好", "学习体会"),
    (r"^文化中国", "文化中国"),
    (r"^本期导读", "卷首语"),
    (r"最美|时代楷模|英雄", "人物特写"),
]

# ── LLM prompts ──
SYSTEM_PROMPT = """你是一个专业的公文写作风格分析专家。你的任务是从范文样本中提取出可复用的写作技巧和风格特征。

对于每一类文体，你需要分析以下维度：
1. **开头方式**：常用的开头模式和切入点，给出具体句式模板
2. **论证方法**：如何组织论据、展开论证，段落间的逻辑关系
3. **语言风格**：典型句式、高频词汇、修辞手法（排比、对仗等）
4. **结构特点**：段落组织方式、过渡衔接、层次安排
5. **结尾技巧**：常见的收束方式和结尾句式
6. **写作公式**：总结成可直接套用的句式结构模板

输出格式要求：
- 使用中文 Markdown
- 每个分析维度用四级标题（####）标记
- 内容要具体、有实例支撑，避免空泛套话
- 每个要点都要结合范文实例说明
- "写作公式"部分给出可直接替换关键词的句式模板
- 不要输出二级标题（##），直接从四级标题开始"""


def get_unanalyzed_docs(force: bool = False) -> List[dict]:
    """Fetch 范文 documents that haven't been style-analyzed."""
    conn = get_connection()
    try:
        if force:
            rows = conn.execute(text("""
                SELECT id, title, content_md FROM documents
                WHERE doc_type = '范文' AND content_md IS NOT NULL
                ORDER BY id
            """)).fetchall()
        else:
            rows = conn.execute(text("""
                SELECT id, title, content_md FROM documents
                WHERE doc_type = '范文'
                  AND content_md IS NOT NULL
                  AND style_analyzed_at IS NULL
                ORDER BY id
            """)).fetchall()
        return [{"id": r.id, "title": r.title, "content_md": r.content_md or ""} for r in rows]
    finally:
        conn.close()


def categorize_docs(docs: List[dict]) -> Dict[str, List[dict]]:
    """Group documents by content type based on title keyword matching."""
    grouped: Dict[str, List[dict]] = defaultdict(list)
    for doc in docs:
        title = doc["title"]
        matched = False
        for pattern, category in CATEGORY_PATTERNS:
            if re.search(pattern, title):
                grouped[category].append(doc)
                matched = True
                break
        if not matched:
            grouped["通用理论文章"].append(doc)
    return dict(grouped)


def select_samples(category: str, cat_docs: List[dict], max_samples: int = 3) -> List[dict]:
    """Select representative samples evenly spread across the category."""
    if not cat_docs:
        return []
    sorted_docs = sorted(cat_docs, key=lambda d: d["id"])
    if len(sorted_docs) <= max_samples:
        return sorted_docs[:]
    step = len(sorted_docs) / (max_samples + 1)
    indices = [int(step * (i + 1)) for i in range(max_samples)]
    return [sorted_docs[i] for i in indices]


async def analyze_batch(category: str, samples: List[dict], total_count: int) -> str:
    """Send category samples to LLM for writing technique extraction."""
    if not config.DEEPSEEK_API_KEY:
        logger.error("DEEPSEEK_API_KEY not configured, cannot analyze")
        return ""

    sample_texts = []
    for i, s in enumerate(samples, 1):
        truncated = s.get("truncated_text", "")[:MAX_CONTENT_CHARS]
        sample_texts.append(f"## 样本{i}：《{s['title']}》\n{truncated}")

    user_prompt = f"""请分析以下{category}类范文的写作技巧。

此类共有{total_count}篇范文。以下是{len(samples)}篇代表性样本：

---
{' '.join(sample_texts)}
---

请提取此类文体的写作技巧和风格特征。要求：
1. 从以上样本中归纳共性和规律
2. 每个技巧要点必须有原文实例支撑
3. 提炼出"写作公式"（即可以直接套用的句式结构）
4. 指出此类文体的注意事项和常见误区
5. 从四级标题（####）开始，不要输出二级标题"""

    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.post(
                f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 4096,
                },
            )
        if response.status_code != 200:
            logger.error("API returned %s: %s", response.status_code, response.text[:300])
            return ""
        data = response.json()
        content = data["choices"][0]["message"]["content"] or ""
        return content
    except Exception as e:
        logger.exception("LLM call failed for category '%s': %s", category, e)
        return ""


def update_json_file(category_results: List[Tuple[str, str]], force: bool = False):
    """Merge LLM analysis results into the JSON file."""
    if not category_results:
        logger.info("No new results to update")
        return

    data = {}
    if NOTE_FILE.exists():
        data = json.loads(NOTE_FILE.read_text(encoding="utf-8"))

    for category, content in category_results:
        content = content.strip()
        # Safety-strip any ## category header the LLM might have added
        content = re.sub(rf"^##\s*{re.escape(category)}\s*\n", "", content)
        content = content.strip()
        if not content:
            continue

        existing = data.get(category, "")
        if existing and not force:
            # 增量追加
            data[category] = existing.rstrip() + "\n\n---\n\n" + content
        else:
            data[category] = content

    NOTE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Updated %s with %d categories", NOTE_FILE, len(category_results))


def json_to_md():
    """将 范文写作技巧.json 同步生成 范文写作技巧.md。"""
    md_path = NOTE_FILE.with_suffix(".md")
    if not NOTE_FILE.exists():
        logger.warning("%s not found, cannot generate MD", NOTE_FILE)
        return
    data = json.loads(NOTE_FILE.read_text(encoding="utf-8"))
    from datetime import datetime
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# 范文写作技巧\n",
        "> 由 AI 自动分析生成，按文体分类整理。",
        f"> 生成时间：{now_str}",
        "",
        "---",
        "",
    ]
    # Ordered keys: manual sections first, then LLM categories, then the doc-type lookup
    manual_keys = ["格式规范笔记", "公文用语速查笔记", "常见错误笔记"]
    for key in manual_keys:
        val = data.get(key)
        if val and val.strip():
            val = val.strip()
            lines.append(f"## {key}")
            lines.append("")
            lines.append(val)
            lines.append("")

    # LLM-generated category sections (everything except manual keys and special keys)
    special_keys = set(manual_keys) | {"常用文种写作要求速查"}
    for key, val in data.items():
        if key in special_keys:
            continue
        if isinstance(val, str) and val.strip():
            lines.append(f"## {key}")
            lines.append("")
            lines.append(val.strip())
            lines.append("")

    # 常用文种写作要求速查 (nested dict)
    doc_type_data = data.get("常用文种写作要求速查", {})
    if doc_type_data and isinstance(doc_type_data, dict):
        lines.append("## 常用文种写作要求速查")
        lines.append("")
        for sub_key, sub_val in doc_type_data.items():
            if sub_val and sub_val.strip():
                lines.append(f"### {sub_key}")
                lines.append("")
                lines.append(sub_val.strip())
                lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Regenerated %s from JSON", md_path)


def mark_as_analyzed(doc_ids: List[int]):
    """Update style_analyzed_at for the given document IDs."""
    if not doc_ids:
        return
    conn = get_connection()
    try:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for did in doc_ids:
            conn.execute(
                text("UPDATE documents SET style_analyzed_at = :ts WHERE id = :id"),
                {"ts": now_str, "id": did},
            )
        conn.commit()
        logger.info("Marked %d docs as style_analyzed", len(doc_ids))
    finally:
        conn.close()


async def main():
    force = "--force" in sys.argv
    dry_run = "--dry-run" in sys.argv

    logger.info("Starting 范文 style analysis (force=%s, dry_run=%s)", force, dry_run)

    docs = get_unanalyzed_docs(force=force)
    if not docs:
        logger.info("No unanalyzed 范文 documents found")
        return

    logger.info("Found %d 范文 documents", len(docs))

    # Phase 1: Group by content type
    grouped = categorize_docs(docs)
    logger.info("Grouped into %d categories:", len(grouped))
    for cat, items in sorted(grouped.items(), key=lambda x: -len(x[1])):
        logger.info("  %s: %d docs", cat, len(items))

    if dry_run:
        print(f"\nWould analyze {len(docs)} docs in {len(grouped)} groups:")
        for cat, items in sorted(grouped.items(), key=lambda x: -len(x[1])):
            print(f"  {cat}: {len(items)} docs")
        return

    # Phase 2+3: Select samples and run LLM analysis per category
    category_results = []
    all_analyzed_ids = set()

    for category, cat_docs in sorted(grouped.items()):
        samples = select_samples(category, cat_docs, max_samples=3)
        if not samples:
            continue

        logger.info("Analyzing '%s' (%d docs, %d samples)", category, len(cat_docs), len(samples))

        # Truncate content for LLM
        for s in samples:
            s["truncated_text"] = s["content_md"][:MAX_CONTENT_CHARS]

        result = await analyze_batch(category, samples, len(cat_docs))
        if result:
            category_results.append((category, result))
        else:
            logger.warning("Failed to analyze category '%s', will retry next time", category)
            continue

        # Mark ALL docs in this category as analyzed
        all_analyzed_ids.update(d["id"] for d in cat_docs)

    # Phase 4: Update JSON
    update_json_file(category_results, force=force)

    # Phase 4b: Sync JSON → MD for human reading
    json_to_md()

    # Phase 5: Mark analyzed
    mark_as_analyzed(list(all_analyzed_ids))

    logger.info("Analysis complete: %d categories analyzed, %d docs marked",
                len(category_results), len(all_analyzed_ids))


if __name__ == "__main__":
    asyncio.run(main())
