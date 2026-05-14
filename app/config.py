import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# PaddlePaddle oneDNN compatibility — set before any paddle/paddleocr import
os.environ.setdefault("DNNL_DEFAULT_DLL", "OFF")
os.environ.setdefault("FLAGS_use_mkldnn", "0")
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
EMBEDDING_DIM = 768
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

# Typesense config
TYPESENSE_HOST = os.getenv("TYPESENSE_HOST", "localhost")
TYPESENSE_PORT = int(os.getenv("TYPESENSE_PORT", "8108"))
TYPESENSE_PROTOCOL = os.getenv("TYPESENSE_PROTOCOL", "http")
TYPESENSE_API_KEY = os.getenv("TYPESENSE_API_KEY", "xyz")
TYPESENSE_COLLECTION = os.getenv("TYPESENSE_COLLECTION", "clauses")

# OCR config
OCR_LANG = "ch"
OCR_DPI = 200

# ── PaddlePaddle GPU config ──
PADDLE_GPU_MEMORY_FRACTION = float(os.getenv("PADDLE_GPU_MEMORY_FRACTION", "0.5"))

# DeepSeek API (optional — AI summary will be unavailable without it)
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-v4-flash"

# Term library path (for OCR correction)
TERM_LIBRARY_PATH = DATA_DIR / "term_library" / "term_library.json"


def validate_config():
    """Raise RuntimeError if required config is missing at startup."""
    missing = []
    if not SECRET_KEY:
        missing.append("SECRET_KEY environment variable is required for JWT signing")
    if missing:
        raise RuntimeError(
            "Configuration errors:\n" + "\n".join(f"  - {e}" for e in missing)
        )
