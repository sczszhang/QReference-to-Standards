import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
DATA_DIR = BASE_DIR / "data"

UPLOAD_DIR = DATA_DIR / "uploads"

PAGE_IMAGES_DIR = DATA_DIR / "page_images"

# 确保目录存在
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
PAGE_IMAGES_DIR.mkdir(parents=True, exist_ok=True)

# ── Database config ──
# Set DATABASE_URL to override all DB_* parts (used by tests with a test MySQL DB).
# Otherwise the URL is built from DB_USER/DB_PASSWORD/DB_HOST/DB_PORT/DB_NAME.
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "3306")
DB_NAME = os.getenv("DB_NAME", "knowledge_base")
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    pw_part = f":{DB_PASSWORD}" if DB_PASSWORD else ""
    DATABASE_URL = f"mysql+pymysql://{DB_USER}{pw_part}@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"

# JWT config — SECRET_KEY is required (validated at startup)
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

# Cookie settings (HttpOnly, SameSite=Strict)
COOKIE_NAME = "access_token"
COOKIE_PATH = "/"
COOKIE_SAMESITE = "strict"
COOKIE_HTTPONLY = True
COOKIE_MAX_AGE = ACCESS_TOKEN_EXPIRE_HOURS * 3600

# Vector search config
# Qwen3-Embedding-0.6B produces 1024-dim vectors
EMBEDDING_DIM = 1024
TOP_K = 10

# ── Hybrid search tuning ──
# Combined score = ALPHA * vec_sim + (1 - ALPHA) * keyword_overlap
# Higher ALPHA favours semantic similarity; lower favours exact term match.
# For domain-specific queries ("精度指标" vs "1:500 地形图") term match
# should dominate → keep ALPHA ≤ 0.4.
ALPHA = 0.35

# Results with combined score below this threshold are discarded entirely.
MIN_SCORE = 0.25

# How many extra candidates to fetch from the vector index for reranking.
# More candidates give the keyword scorer better material to work with.
VECTOR_TOP_K_MULTIPLIER = 3


# OCR config
OCR_LANG = "ch"
OCR_DPI = 200

# ── PaddlePaddle GPU config ──
PADDLE_GPU_MEMORY_FRACTION = float(os.getenv("PADDLE_GPU_MEMORY_FRACTION", "0.5"))

# DeepSeek API (optional — AI summary will be unavailable without it)
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-v4-flash"

# GLM-OCR (local — default PDF→Markdown OCR engine)
GLM_OCR_MODEL = os.getenv("GLM_OCR_MODEL", "zai-org/GLM-OCR")
GLM_OCR_PORT = int(os.getenv("GLM_OCR_PORT", "8080"))

# Term library path (for OCR correction)
TERM_LIBRARY_PATH = DATA_DIR / "term_library" / "term_library.json"

# QMD config
QMD_INDEX_PATH = DATA_DIR / "search.index"
QMD_MODEL_EMBED = os.getenv("QMD_MODEL_EMBED", "Qwen3-Embedding-0.6B")
QMD_MODEL_RERANK = os.getenv("QMD_MODEL_RERANK", "Qwen3-Reranker-0.6B")

# OCR pipeline config
OCR_MAX_RETRIES = int(os.getenv("OCR_MAX_RETRIES", "3"))
OCR_RETRY_DELAY_BASE = float(os.getenv("OCR_RETRY_DELAY_BASE", "2"))

# Review config
REVIEW_LOCK_TIMEOUT_MINUTES = int(os.getenv("REVIEW_LOCK_TIMEOUT_MINUTES", "15"))
REVIEW_HEARTBEAT_INTERVAL_SECONDS = int(os.getenv("REVIEW_HEARTBEAT_INTERVAL_SECONDS", "300"))

# Standards archive dir
STANDARDS_DIR = DATA_DIR / "standards"
STANDARDS_DIR.mkdir(parents=True, exist_ok=True)


# ── Structured chunking config ──
STRUCTURED_CHUNK_MERGE_THRESHOLD = int(os.getenv("STRUCTURED_CHUNK_MERGE_THRESHOLD", "150"))
STRUCTURED_CHUNK_MERGE_TARGET = int(os.getenv("STRUCTURED_CHUNK_MERGE_TARGET", "300"))
STRUCTURED_CHUNK_SPLIT_THRESHOLD = int(os.getenv("STRUCTURED_CHUNK_SPLIT_THRESHOLD", "600"))
STRUCTURED_CHUNK_MAX_SIZE = int(os.getenv("STRUCTURED_CHUNK_MAX_SIZE", "800"))


def validate_config():
    """Raise RuntimeError if required config is missing at startup."""
    missing = []
    if not SECRET_KEY:
        missing.append("SECRET_KEY environment variable is required for JWT signing")
    if missing:
        raise RuntimeError(
            "Configuration errors:\n" + "\n".join(f"  - {e}" for e in missing)
        )
