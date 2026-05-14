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
os.environ.setdefault("DB_PASSWORD", "")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "3306")
os.environ.setdefault("DB_NAME", "knowledge_base")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("reprocess")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.ocr_service import crop_figure, extract_caption, _remove_interference
from app.services.ocr_service import pdf_to_images
from app.services.paddle_worker import _init_paddle, _init_pipeline, process_page as paddle_process_page
from app.database import get_connection
from app.config import PAGE_IMAGES_DIR
from sqlalchemy import text

import shutil
import json
import fitz
from PIL import Image

# 全局 Paddle 模型实例（延迟初始化，所有文档复用）
_paddle_pipeline = None


def _get_paddle_models():
    global _paddle_pipeline
    if _paddle_pipeline is None:
        _init_paddle(0.3)
        _paddle_pipeline = _init_pipeline()
    return _paddle_pipeline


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
        img_dpi = 300
        for page_idx in range(len(pdf_doc_lazy)):
            pix = pdf_doc_lazy[page_idx].get_pixmap(dpi=img_dpi)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.save(str(page_img_dir / f"{page_idx + 1}.jpg"), "JPEG", quality=90)
    finally:
        pdf_doc_lazy.close()
    logger.info("所有预览图已保存到 %s", page_img_dir)

    # ── Phase 2+3: 逐页 OCR + 布局分析（直接调用 PPStructureV3 统一产线） ──
    paddle_pipeline = _get_paddle_models()

    # ── Phase 3: 逐页 OCR + 文本处理 ──
    conn = get_connection()
    try:
        page_markdowns = []

        import gc

        for page_idx in range(total_pages):
            page_num = page_idx + 1
            logger.info("  处理第 %d/%d 页...", page_num, total_pages)

            # 每 10 页清理一次 GPU 缓存
            if page_num > 1 and page_num % 10 == 1:
                gc.collect()
                try:
                    import paddle
                    paddle.device.cuda.empty_cache()
                except Exception:
                    pass

            # 直接调用 Paddle 模型（OCR + 布局分析）
            img_path = str(page_img_dir / f"{page_num}.jpg")
            try:
                paddle_result = paddle_process_page(img_path, paddle_pipeline)
                img = Image.open(img_path)
                if paddle_result.get("layout_regions"):
                    paddle_result["layout_regions"] = _remove_interference(
                        paddle_result["layout_regions"], img.width, img.height
                    )
            except Exception as e:
                logger.error("    第 %d 页处理异常: %s", page_num, e)
                paddle_result = {"error": str(e)}

            if paddle_result.get("error"):
                logger.error("    第 %d 页处理失败: %s", page_num, paddle_result["error"])
                conn.execute(
                    text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                    {"processed": page_num, "id": doc_id}
                )
                conn.commit()
                continue

            text_blocks = paddle_result.get("text_blocks", [])
            layout_regions = paddle_result.get("layout_regions", [])

            if layout_regions:
                logger.info("    布局分析: %d 个区域", len(layout_regions))

            figure_regions = [
                r for r in layout_regions
                if r["type"] in ("figure", "table", "equation", "image")
            ]

            # ── 保存检测到的图形/表格 ──
            page_img_pil = Image.open(img_path)
            page_figure_ids = {}
            for fig_idx, fig in enumerate(figure_regions):
                try:
                    caption = extract_caption(fig["type"], layout_regions, fig["bbox"])
                    fig["caption"] = caption
                    fig_img = crop_figure(page_img_pil, fig["bbox"])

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

            # ── 收集 page_markdown ──
            page_md = paddle_result.get("page_markdown", "")
            if not page_md:
                parts = [tb.get("text", "") for tb in text_blocks if tb.get("text")]
                page_md = "\n\n".join(parts)

            page_markdowns.append(f"<!-- page={page_num} -->\n\n{page_md}")

            conn.execute(
                text("UPDATE documents SET pages_processed = :processed WHERE id = :id"),
                {"processed": page_num, "id": doc_id}
            )
            conn.commit()

        full_md = "\n\n---\n\n".join(page_markdowns)
        conn.execute(
            text("UPDATE documents SET content_md = :md, md_status = 'pending', page_count = :count WHERE id = :id"),
            {"md": full_md, "count": total_pages, "id": doc_id}
        )
        conn.commit()
    finally:
        conn.close()


    conn = get_connection()
    conn.execute(
        text("UPDATE documents SET status = 'done', pages_processed = :total WHERE id = :id"),
        {"total": total_pages, "id": doc_id}
    )
    conn.commit()
    conn.close()

    logger.info("=== 文档 %d 处理完成 (%d 页) ===", doc_id, total_pages)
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
