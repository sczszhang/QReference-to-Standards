"""Backfill page images for existing documents."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

from app.config import validate_config, PAGE_IMAGES_DIR
validate_config()

import pymysql
from app.config import DB_HOST, DB_USER, DB_PASSWORD, DB_NAME

conn = pymysql.connect(host=DB_HOST, user=DB_USER, password=DB_PASSWORD, database=DB_NAME)
cur = conn.cursor()
cur.execute("SELECT id, file_path, page_count FROM documents WHERE status = 'done'")
docs = cur.fetchall()
cur.close()
conn.close()

if not docs:
    logger.info("No completed documents found.")
    sys.exit(0)

for doc_id, file_path, page_count in docs:
    img_dir = PAGE_IMAGES_DIR / str(doc_id)
    if img_dir.exists() and len(list(img_dir.glob("*.jpg"))) >= (page_count or 0):
        logger.info("Doc %d: images already exist, skipping", doc_id)
        continue

    logger.info("Doc %d: generating images...", doc_id)
    img_dir.mkdir(parents=True, exist_ok=True)

    try:
        import fitz
        pdf = fitz.open(file_path)
        total = len(pdf)
        for i in range(total):
            page = pdf[i]
            pix = page.get_pixmap(dpi=200)
            from PIL import Image
            import io
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            img.save(str(img_dir / f"{i+1}.jpg"), "JPEG", quality=85)
            if (i + 1) % 20 == 0:
                logger.info("Doc %d: %d/%d pages", doc_id, i + 1, total)
        pdf.close()
        logger.info("Doc %d: complete (%d pages)", doc_id, total)
    except Exception as e:
        logger.error("Doc %d: failed: %s", doc_id, e)
