"""重新处理所有已完成文档（修复布局分析、表格检测等）。

用法: python scripts/reprocess_docs.py [doc_id ...]
  不传参数则重新处理所有状态为 done/failed 的文档。
"""
import os
import sys
import logging

os.environ["DNNL_DEFAULT_DLL"] = "OFF"
os.environ["FLAGS_use_mkldnn"] = "0"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

os.environ.setdefault("DB_USER", "root")
os.environ.setdefault("DB_PASSWORD", "qwer1234")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "3306")
os.environ.setdefault("DB_NAME", "knowledge_base")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("reprocess")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.ocr_service import ocr_page, crop_figure, extract_caption
from app.services.text_processor import process_page_blocks_markdown, process_page_blocks
from app.services.vector_service import embed_texts, batch_insert_vectors
from app.database import get_connection
from app.config import PAGE_IMAGES_DIR
from sqlalchemy import text

import shutil
import json
import fitz
import subprocess
from PIL import Image

# ── 布局分析使用独立子进程（避免 Paddle + PyTorch DLL 冲突） ──

def _run_layout_analysis(pages_dir, doc_id):
    """Run PPStructureV3 in a subprocess to avoid DLL conflicts."""
    output_path = pages_dir.parent / f"layout_{doc_id}.json"
    worker_script = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "app", "services", "layout_worker.py"
    )
    python_exe = sys.executable

    result = subprocess.run(
        [python_exe, worker_script, str(pages_dir), str(output_path)],
        capture_output=True, text=True, timeout=600
    )

    if result.returncode != 0 and not output_path.exists():
        logger.error("布局分析子进程失败 (rc=%d): %s", result.returncode, result.stderr[:200])
        return {}

    if output_path.exists():
        with open(output_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        output_path.unlink(missing_ok=True)
        return data
    return {}


def reprocess(doc_id: int):
    logger.info("=== 开始重新处理文档 %d ===", doc_id)

    # 查询文档信息
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, title, file_path, status FROM documents WHERE id = :id"),
        {"id": doc_id}
    ).fetchone()
    conn.close()

    if not row:
        logger.error("文档 %d 不存在", doc_id)
        return False
    if not row.file_path or not os.path.exists(row.file_path):
        logger.error("文档 %d 文件不存在: %s", doc_id, row.file_path)
        return False

    logger.info("文档: %s", row.title)
    logger.info("文件: %s", row.file_path)

    # 设置状态为 processing
    conn = get_connection()
    conn.execute(
        text("UPDATE documents SET status = 'processing' WHERE id = :id"),
        {"id": doc_id}
    )
    conn.commit()
    conn.close()

    # 删除旧数据
    conn = get_connection()
    try:
        clause_ids = [r.id for r in conn.execute(
            text("SELECT id FROM clauses WHERE doc_id = :id"), {"id": doc_id}
        ).fetchall()]
        if clause_ids:
            placeholders = ", ".join(f":id_{i}" for i in range(len(clause_ids)))
            conn.execute(
                text(f"DELETE FROM vss_clauses WHERE clause_id IN ({placeholders})"),
                {f"id_{i}": cid for i, cid in enumerate(clause_ids)}
            )
        conn.execute(text("DELETE FROM clauses WHERE doc_id = :id"), {"id": doc_id})
        conn.execute(text("DELETE FROM figures WHERE doc_id = :id"), {"id": doc_id})
        conn.commit()
    finally:
        conn.close()

    # 删除旧 figure 图片目录
    fig_cleanup_dir = PAGE_IMAGES_DIR / str(doc_id) / "figures"
    if fig_cleanup_dir.exists():
        shutil.rmtree(fig_cleanup_dir, ignore_errors=True)

    # 获取总页数
    try:
        pdf_doc = fitz.open(row.file_path)
        total_pages = len(pdf_doc)
        pdf_doc.close()
    except Exception:
        total_pages = 0

    conn = get_connection()
    conn.execute(
        text("UPDATE documents SET pages_total = :total WHERE id = :id"),
        {"total": total_pages, "id": doc_id}
    )
    conn.commit()
    conn.close()

    # ── Phase 1: 保存所有页面预览图 ──
    page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
    page_img_dir.mkdir(parents=True, exist_ok=True)
    fig_save_dir = page_img_dir / "figures"
    fig_save_dir.mkdir(parents=True, exist_ok=True)

    pdf_doc_lazy = fitz.open(row.file_path)
    try:
        img_dpi = 200
        for page_idx in range(len(pdf_doc_lazy)):
            pix = pdf_doc_lazy[page_idx].get_pixmap(dpi=img_dpi)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.save(str(page_img_dir / f"{page_idx + 1}.jpg"), "JPEG", quality=85)
    finally:
        pdf_doc_lazy.close()
    logger.info("所有预览图已保存到 %s", page_img_dir)

    # ── Phase 2: 布局分析（子进程，避免 Paddle + PyTorch 冲突） ──
    layout_data = {}
    if not os.environ.get("SKIP_LAYOUT"):
        layout_data = _run_layout_analysis(page_img_dir, doc_id)
        logger.info("布局分析完成: %d 页", len(layout_data))

    # ── Phase 3: 逐页 OCR + 文本处理 ──
    conn = get_connection()
    try:
        all_clause_ids = []
        all_contents = []

        for page_idx in range(total_pages):
            page_num = page_idx + 1
            logger.info("  处理第 %d/%d 页...", page_num, total_pages)

            # 从磁盘加载页面图片
            img = Image.open(str(page_img_dir / f"{page_num}.jpg")).convert("RGB")

            # 获取该页的布局分析结果
            page_layout = layout_data.get(str(page_num), {}) if layout_data else {}
            layout_regions = page_layout if isinstance(page_layout, list) else []
            if isinstance(page_layout, dict) and "_error" in page_layout:
                logger.warning("    第 %d 页布局分析失败: %s", page_num, page_layout["_error"])
                layout_regions = []

            figure_regions = [
                r for r in layout_regions
                if r["type"] in ("figure", "table", "equation")
            ]
            if layout_regions:
                logger.info("    布局分析: %d 个区域, %d 个图形/表格", len(layout_regions), len(figure_regions))

            # ── 保存检测到的图形/表格 ──
            page_figure_ids = {}
            for fig_idx, fig in enumerate(figure_regions):
                try:
                    caption = extract_caption(fig["type"], layout_regions, fig["bbox"])
                    fig["caption"] = caption
                    fig_img = crop_figure(img, fig["bbox"])

                    result = conn.execute(
                        text("INSERT INTO figures (doc_id, page_number, bbox_json, caption, figure_type, image_path) VALUES (:doc_id, :page_number, :bbox_json, :caption, :figure_type, :image_path)"),
                        {
                            "doc_id": doc_id,
                            "page_number": page_num,
                            "bbox_json": json.dumps(fig["bbox"]),
                            "caption": caption,
                            "figure_type": fig["type"],
                            "image_path": "",
                        }
                    )
                    fig_db_id = result.lastrowid
                    page_figure_ids[fig_idx] = fig_db_id

                    fig_image_path = fig_save_dir / f"{fig_db_id}.jpg"
                    fig_img.save(str(fig_image_path), "JPEG", quality=85)

                    conn.execute(
                        text("UPDATE figures SET image_path = :path WHERE id = :id"),
                        {"path": str(fig_image_path), "id": fig_db_id}
                    )
                    conn.commit()
                    logger.info("    保存 %s #%d: %s", fig["type"], fig_db_id, caption or "(无标题)")
                except Exception as e:
                    logger.error("    保存图形/表格失败: %s", e)

            # ── OCR ──
            try:
                blocks = ocr_page(img)
            except Exception as e:
                logger.error("    OCR 失败: %s", e)
                conn.execute(
                    text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                    {"processed": page_num, "id": doc_id}
                )
                conn.commit()
                continue

            if not blocks:
                conn.execute(
                    text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                    {"processed": page_num, "id": doc_id}
                )
                conn.commit()
                continue

            # ── 文本拼接（优先 Markdown） ──
            try:
                if figure_regions:
                    clauses = process_page_blocks_markdown(blocks, figure_regions, page_figure_ids, page_num)
                else:
                    clauses = process_page_blocks(blocks, page_num)
            except Exception as e:
                logger.warning("    Markdown 拼接失败，使用纯文本: %s", e)
                clauses = process_page_blocks(blocks, page_num)

            for clause in clauses:
                result = conn.execute(
                    text("INSERT INTO clauses (doc_id, clause_number, title, section_path, content, page_number) VALUES (:doc_id, :number, :title, :section_path, :content, :page)"),
                    {
                        "doc_id": doc_id,
                        "number": clause.get("number", ""),
                        "title": clause.get("title", ""),
                        "section_path": clause.get("section_path", ""),
                        "content": clause["content"],
                        "page": clause.get("page_number"),
                    }
                )
                all_clause_ids.append(result.lastrowid)
                all_contents.append(clause["content"])

            conn.execute(
                text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                {"processed": page_num, "id": doc_id}
            )
            conn.commit()

        conn.execute(
            text("UPDATE documents SET page_count = :count WHERE id = :id"),
            {"count": total_pages, "id": doc_id}
        )
        conn.commit()
    finally:
        conn.close()

    # ── 跨页表格合并 ──
    if all_clause_ids:
        try:
            logger.info("  合并跨页表格...")
            conn = get_connection()
            rows = conn.execute(
                text("SELECT id, clause_number, content, page_number FROM clauses WHERE doc_id = :doc_id ORDER BY page_number, id"),
                {"doc_id": doc_id}
            ).fetchall()

            to_delete = set()
            merged = []
            i = 0
            while i < len(rows):
                if rows[i].id in to_delete:
                    i += 1
                    continue
                curr = {"id": rows[i].id, "content": rows[i].content,
                        "page_number": rows[i].page_number}

                j = i + 1
                while j < len(rows):
                    nr = rows[j]
                    if nr.id in to_delete:
                        j += 1
                        continue
                    if (nr.page_number == curr["page_number"] + 1 and
                        (not nr.clause_number or nr.clause_number.strip() == '') and
                        nr.content.lstrip().startswith('|') and
                        curr["content"].rstrip().endswith('|')):
                        curr["content"] += "\n" + nr.content
                        curr["page_number"] = nr.page_number
                        to_delete.add(nr.id)
                        j += 1
                    else:
                        break
                merged.append(curr)
                i += 1

            if to_delete:
                # Update merged clause contents
                for m in merged:
                    conn.execute(
                        text("UPDATE clauses SET content = :content WHERE id = :id"),
                        {"content": m["content"], "id": m["id"]}
                    )

                # Delete merged-away clauses and their vectors
                id_list = list(to_delete)
                placeholders = ", ".join(f":id_{k}" for k in range(len(id_list)))
                params = {f"id_{k}": cid for k, cid in enumerate(id_list)}
                conn.execute(text(f"DELETE FROM vss_clauses WHERE clause_id IN ({placeholders})"), params)
                conn.execute(text(f"DELETE FROM clauses WHERE id IN ({placeholders})"), params)
                conn.commit()
                logger.info("    合并 %d 条跨页表格", len(to_delete))

            conn.close()

            # Rebuild clause lists for vectorization
            all_clause_ids = [m["id"] for m in merged]
            all_contents = [m["content"] for m in merged]
        except Exception as e:
            logger.error("  跨页表格合并失败: %s", e)

    # ── 向量化 ──
    if all_contents:
        try:
            logger.info("  向量化 %d 条文本...", len(all_contents))
            vectors = embed_texts(all_contents)
            batch_insert_vectors(all_clause_ids, vectors)
        except Exception as e:
            logger.error("  向量化失败: %s", e)

    conn = get_connection()
    conn.execute(
        text("UPDATE documents SET status = 'done', pages_processed = :total WHERE id = :id"),
        {"total": total_pages, "id": doc_id}
    )
    conn.commit()
    conn.close()

    logger.info("=== 文档 %d 处理完成 (%d 页, %d 条) ===", doc_id, total_pages, len(all_contents))
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1:
        doc_ids = [int(x) for x in sys.argv[1:]]
    else:
        conn = get_connection()
        rows = conn.execute(
            text("SELECT id FROM documents WHERE status IN ('done', 'failed') ORDER BY id")
        ).fetchall()
        conn.close()
        doc_ids = [r.id for r in rows]

    logger.info("待处理文档: %s", doc_ids)

    for doc_id in doc_ids:
        try:
            reprocess(doc_id)
        except Exception as e:
            logger.exception("文档 %d 处理失败: %s", doc_id, e)
