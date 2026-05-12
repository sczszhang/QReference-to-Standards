# 测绘地理信息规范法规知识库 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个可供30人并发使用的测绘规范法规知识库系统，支持 PDF 上传 OCR、语义搜索、AI总结功能。

**Architecture:** FastAPI 后端 + MySQL/SQLAlchemy 数据库 + PaddleOCR 识别 + Sentence-Transformer 向量搜索（Python 余弦相似度）+ 原生前端（HTML/CSS/JS）。

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy 2.0 + PyMySQL, PaddleOCR(PP-OCRv5), sentence-transformers, DeepSeek API(可选)

---

## 文件结构

```
D:\QReference to Standards\
├── app/
│   ├── __init__.py
│   ├── main.py               # FastAPI 应用入口 + 静态文件托管
│   ├── config.py              # 配置管理（MySQL 连接、密钥等）
│   ├── database.py            # SQLAlchemy 引擎 + MetaData 表定义
│   ├── models.py              # 数据模型定义（dataclass）
│   ├── routers/
│   │   ├── auth.py            # 认证（登录/注册/鉴权）
│   │   ├── documents.py       # 文档管理（上传/列表/删除/状态）
│   │   ├── search.py          # 语义搜索
│   │   └── ask.py             # AI 总结（SSE 流式输出）
│   ├── services/
│   │   ├── ocr_service.py     # PaddleOCR 流水线（PDF→图片→文字）
│   │   ├── text_processor.py  # 文本后处理（排序/合并/条款切分）
│   │   ├── vector_service.py  # 向量化 + Python 余弦相似度搜索
│   │   └── llm_service.py     # DeepSeek API 调用 + 流式输出
│   ├── schemas/
│   │   └── schemas.py         # Pydantic 请求/响应模型
│   └── static/
│       ├── index.html         # 搜索页面（主界面）
│       ├── login.html         # 登录页面
│       ├── admin.html         # 管理页面
│       ├── css/
│       │   └── style.css      # 全局样式
│       └── js/
│           └── app.js         # 前端交互逻辑
├── data/
│   └── uploads/               # PDF 源文件
├── tests/
│   ├── conftest.py            # 测试夹具（SQLite 自动切换）
│   └── test_integration.py    # 集成测试
├── requirements.txt           # 依赖清单
└── README.md
```

---

### Task 1: 项目骨架 + 配置文件

**Files:**
- Create: `D:\QReference to Standards\requirements.txt`
- Create: `D:\QReference to Standards\app\__init__.py`
- Create: `D:\QReference to Standards\app\config.py`
- Create: `D:\QReference to Standards\app\__init__.py`

- [ ] **Step 1: 创建 requirements.txt**

```text
fastapi==0.115.0
uvicorn[standard]==0.30.0
Pillow>=10.0.0
python-multipart>=0.0.12
pyjwt>=2.8.0
bcrypt>=4.0.0
httpx>=0.27.0
aiofiles>=24.0.0
sqlalchemy>=2.0.0
pymysql>=1.1.0
paddlepaddle>=3.0.0
paddleocr>=2.9.0
PyMuPDF>=1.24.0
# sentence-transformers>=3.1.0
```

- [ ] **Step 2: 创建 config.py**

```python
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"

# 确保目录存在
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ── MySQL 数据库配置 ──
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "3306")
DB_NAME = os.getenv("DB_NAME", "knowledge_base")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"
)

# JWT 配置
SECRET_KEY = os.getenv("SECRET_KEY", "change-this-to-a-random-secret-key")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

# 向量搜索配置
EMBEDDING_DIM = 768
TOP_K = 10

# OCR 配置
OCR_LANG = "ch"
OCR_DPI = 300

# DeepSeek API (可选)
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_MODEL = "deepseek-chat"
```

- [ ] **Step 3: 创建 app/__init__.py**

```python
# 空文件
```

- [ ] **Step 4: 创建 data/ 目录结构**

Run: `mkdir -p "D:\QReference to Standards\data\uploads"`

---

### Task 2: 数据库初始化 + 模型定义

**Files:**
- Create: `D:\QReference to Standards\app\database.py`
- Create: `D:\QReference to Standards\app\models.py`

- [ ] **Step 1: 创建 database.py**

```python
import logging
from sqlalchemy import (
    MetaData, Table, Column, Integer, String, Text, DateTime,
    create_engine, ForeignKey, text as sa_text
)
from sqlalchemy.sql import func

from app import config

logger = logging.getLogger(__name__)

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        url = config.DATABASE_URL
        if url.startswith("sqlite"):
            _engine = create_engine(url, connect_args={"check_same_thread": False})
        else:
            _engine = create_engine(
                url,
                pool_size=10,
                max_overflow=20,
                pool_pre_ping=True,
                pool_recycle=3600,
            )
    return _engine


def get_connection():
    return get_engine().connect()


# ── 表定义 ──

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(255), unique=True, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("role", String(50), nullable=False, server_default="user"),
    Column("created_at", DateTime, server_default=func.now()),
)

documents = Table(
    "documents", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("title", String(255), nullable=False),
    Column("code", String(255)),
    Column("description", Text),
    Column("filename", String(255)),
    Column("file_path", Text),
    Column("page_count", Integer, server_default=sa_text("0")),
    Column("status", String(50), server_default=sa_text("'pending'")),
    Column("created_at", DateTime, server_default=func.now()),
)

clauses = Table(
    "clauses", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    Column("clause_number", String(100)),
    Column("title", String(255)),
    Column("content", Text, nullable=False),
    Column("page_number", Integer),
    Column("section_path", String(255)),
    Column("created_at", DateTime, server_default=func.now()),
)

vss_clauses = Table(
    "vss_clauses", metadata,
    Column("rowid", Integer, primary_key=True),
    Column("embedding", Text, nullable=False),
)


def init_db():
    metadata.create_all(get_engine())
    _ensure_indexes()


def _ensure_indexes():
    """Ensure indexes exist."""
    from sqlalchemy import inspect
    conn = get_connection()
    try:
        inspector = inspect(get_engine())
        existing = inspector.get_indexes("clauses")
        if not any(idx["name"] == "idx_clauses_doc_id" for idx in existing):
            conn.execute(sa_text("CREATE INDEX idx_clauses_doc_id ON clauses (doc_id)"))
            conn.commit()
    finally:
        conn.close()
```

- [ ] **Step 2: 创建 models.py**

```python
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class User:
    id: int
    username: str
    password_hash: str
    role: str  # 'admin' | 'user'
    created_at: datetime


@dataclass
class Document:
    id: int
    title: str
    code: Optional[str]
    description: Optional[str]
    filename: Optional[str]
    file_path: Optional[str]
    page_count: int
    status: str  # 'pending' | 'processing' | 'done' | 'failed'
    created_at: datetime


@dataclass
class Clause:
    id: int
    doc_id: int
    clause_number: Optional[str]
    title: Optional[str]
    content: str
    page_number: Optional[int]
    section_path: Optional[str]
    created_at: datetime


@dataclass
class SearchResult:
    clause_id: int
    clause_number: Optional[str]
    content: str
    page_number: Optional[int]
    document_title: str
    document_code: Optional[str]
    score: float
```

---

### Task 3: Pydantic Schemas（请求/响应模型）

**Files:**
- Create: `D:\QReference to Standards\app\schemas\__init__.py`
- Create: `D:\QReference to Standards\app\schemas\schemas.py`

- [ ] **Step 1: 创建 schemas/__init__.py**

```python
# 空文件
```

- [ ] **Step 2: 创建 schemas/schemas.py**

```python
from pydantic import BaseModel
from typing import Optional, List


# ── 认证 ──

class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


# ── 搜索 ──

class SearchRequest(BaseModel):
    query: str
    top_k: int = 10
    doc_id: Optional[int] = None


class DocumentInfo(BaseModel):
    title: str
    code: Optional[str] = None


class SearchResultItem(BaseModel):
    clause_id: int
    clause_number: Optional[str] = None
    content: str
    page_number: Optional[int] = None
    document: DocumentInfo
    score: float


class SearchResponse(BaseModel):
    query: str
    results: List[SearchResultItem]
    total: int


# ── AI 总结 ──

class AskRequest(BaseModel):
    query: str
    clause_ids: List[int]


# ── 文档管理 ──

class DocumentResponse(BaseModel):
    id: int
    title: str
    code: Optional[str] = None
    description: Optional[str] = None
    filename: Optional[str] = None
    page_count: int
    status: str
    created_at: str


class DocumentListResponse(BaseModel):
    documents: List[DocumentResponse]
    total: int
```

---

### Task 4: 认证系统

**Files:**
- Create: `D:\QReference to Standards\app\routers\__init__.py`
- Create: `D:\QReference to Standards\app\routers\auth.py`
- Create: `D:\QReference to Standards\app\routers\dependencies.py`（通用依赖）

- [ ] **Step 1: 创建 routers/__init__.py**

```python
# 空文件
```

- [ ] **Step 2: 创建 dependencies.py**

```python
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from app.config import SECRET_KEY, ALGORITHM

security = HTTPBearer()


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        role = payload.get("role")
        if username is None or role is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return {"username": username, "role": role}
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


def require_admin(user: dict = Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
```

- [ ] **Step 3: 创建 auth.py**

```python
from fastapi import APIRouter, Depends, HTTPException, status
import bcrypt
import jwt
from datetime import datetime, timedelta, timezone
from sqlalchemy import text
from app.config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_HOURS
from app.database import get_connection
from app.schemas.schemas import LoginRequest, RegisterRequest, TokenResponse
from app.routers.dependencies import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


def create_access_token(username: str, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {"sub": username, "role": role, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


@router.post("/register", response_model=TokenResponse)
def register(req: RegisterRequest):
    conn = get_connection()
    try:
        existing = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": req.username}
        ).fetchone()
        if existing:
            raise HTTPException(status_code=400, detail="Username already exists")
        pw_hash = bcrypt.hashpw(req.password.encode(), bcrypt.gensalt()).decode()
        role = "user"
        conn.execute(
            text("INSERT INTO users (username, password_hash, role) VALUES (:username, :pw_hash, :role)"),
            {"username": req.username, "pw_hash": pw_hash, "role": role}
        )
        conn.commit()
    finally:
        conn.close()
    token = create_access_token(req.username, role)
    return TokenResponse(access_token=token, username=req.username, role=role)


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest):
    conn = get_connection()
    row = conn.execute(
        text("SELECT username, password_hash, role FROM users WHERE username = :username"),
        {"username": req.username}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not bcrypt.checkpw(req.password.encode(), row.password_hash.encode()):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token(row.username, row.role)
    return TokenResponse(access_token=token, username=row.username, role=row.role)


@router.get("/me")
def get_me(user: dict = Depends(get_current_user)):
    return user
```

---

### Task 5: OCR 服务（PaddleOCR 流水线）

**Files:**
- Create: `D:\QReference to Standards\app\services\__init__.py`
- Create: `D:\QReference to Standards\app\services\ocr_service.py`

- [ ] **Step 1: 创建 services/__init__.py**

```python
# 空文件
```

- [ ] **Step 2: 创建 ocr_service.py**

```python
import logging
from typing import List, Dict, Any

import fitz
from PIL import Image

from paddleocr import PaddleOCR
from app.config import OCR_DPI

logger = logging.getLogger(__name__)

# 全局初始化 PaddleOCR（单例，避免重复加载模型）
_ocr = None


def get_ocr():
    global _ocr
    if _ocr is None:
        _ocr = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    return _ocr


def pdf_to_images(pdf_path: str, dpi: int = OCR_DPI) -> List[Any]:
    """将 PDF 每页转为 PIL Image 列表"""
    doc = fitz.open(pdf_path)
    images = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            images.append(img)
        return images
    finally:
        doc.close()


def ocr_page(image) -> List[Dict[str, Any]]:
    """识别单页图片，返回文字块列表，每块包含 text + bbox"""
    ocr = get_ocr()
    result = ocr.ocr(image, cls=True)
    blocks = []
    if result and result[0]:
        for line in result[0]:
            bbox, (text, confidence) = line
            blocks.append({
                "text": text,
                "bbox": bbox,  # [[x1,y1],[x2,y1],[x2,y2],[x1,y2]]
                "confidence": confidence
            })
    return blocks


def ocr_pdf(pdf_path: str) -> List[Dict[str, Any]]:
    """完整 PDF OCR 流水线，返回每页的文字块列表"""
    images = pdf_to_images(pdf_path)
    pages = []
    for page_idx, img in enumerate(images):
        blocks = ocr_page(img)
        pages.append({
            "page_number": page_idx + 1,
            "blocks": blocks
        })
    return pages
```

---

### Task 6: 文本后处理（排序/合并/条款切分）

**Files:**
- Create: `D:\QReference to Standards\app\services\text_processor.py`

- [ ] **Step 1: 创建 text_processor.py**

```python
import re
from typing import List, Dict, Any


def sort_blocks(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 y 坐标从上到下、x 坐标从左到右排序"""
    def sort_key(b):
        y_center = (b["bbox"][0][1] + b["bbox"][2][1]) / 2
        x_center = (b["bbox"][0][0] + b["bbox"][1][0]) / 2
        row = round(y_center / 30)
        return (row, x_center)
    return sorted(blocks, key=sort_key)


def merge_paragraphs(blocks: List[Dict[str, Any]], y_threshold: int = 40) -> List[str]:
    """将同段的文字块合并为段落文本列表"""
    if not blocks:
        return []
    sorted_blocks = sort_blocks(blocks)
    paragraphs = []
    current_para = sorted_blocks[0]["text"]
    prev_y = (sorted_blocks[0]["bbox"][0][1] + sorted_blocks[0]["bbox"][2][1]) / 2

    for block in sorted_blocks[1:]:
        cur_y = (block["bbox"][0][1] + block["bbox"][2][1]) / 2
        if abs(cur_y - prev_y) < y_threshold:
            current_para += block["text"]
        else:
            paragraphs.append(current_para)
            current_para = block["text"]
        prev_y = cur_y

    if current_para:
        paragraphs.append(current_para)
    return paragraphs


# 条款编号模式
CLAUSE_PATTERNS = [
    re.compile(r"^第[一二三四五六七八九十百千\d]+条"),       # "第一条" "第12条"
    re.compile(r"^\d+\.\d+\.\d+"),                       # "4.2.3"
    re.compile(r"^\d+\.\d+"),                             # "4.2"
    re.compile(r"^[A-Z]\.\d+"),                           # "A.1"
]


def is_clause_start(line: str) -> bool:
    """判断一行是否为新条款的开始"""
    line = line.strip()
    for pattern in CLAUSE_PATTERNS:
        if pattern.match(line):
            return True
    return False


def split_clauses(paragraphs: List[str]) -> List[Dict[str, Any]]:
    """将段落列表按条款切分"""
    clauses = []
    current_clause = {"number": "", "content": ""}

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        if is_clause_start(para):
            if current_clause["content"]:
                clauses.append(current_clause)
            number = ""
            for pattern in CLAUSE_PATTERNS:
                m = pattern.match(para)
                if m:
                    number = m.group(0)
                    break
            current_clause = {"number": number, "content": para}
        else:
            if current_clause["content"]:
                current_clause["content"] += "\n" + para
            else:
                current_clause = {"number": "", "content": para}

    if current_clause["content"]:
        clauses.append(current_clause)

    return clauses


def process_page_blocks(blocks: List[Dict[str, Any]], page_number: int) -> List[Dict[str, Any]]:
    """处理一页 OCR 结果，返回条款列表"""
    paragraphs = merge_paragraphs(blocks)
    clauses = split_clauses(paragraphs)
    for c in clauses:
        c["page_number"] = page_number
    return clauses
```

---

### Task 7: 向量服务（text2vec + Python 余弦相似度搜索）

**Files:**
- Create: `D:\QReference to Standards\app\services\vector_service.py`

- [ ] **Step 1: 创建 vector_service.py**

```python
import json
import logging
from typing import List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    logger.warning("sentence-transformers 未安装，向量嵌入功能不可用")
    SentenceTransformer = None

from app.database import get_connection
from app.models import SearchResult
from app.config import TOP_K

_model = None


def get_model():
    global _model
    if SentenceTransformer is None:
        raise RuntimeError("sentence-transformers 未安装，请执行 pip install sentence-transformers")
    if _model is None:
        _model = SentenceTransformer("shibing624/text2vec-base-chinese")
    return _model


def embed_text(text: str) -> List[float]:
    model = get_model()
    vec = model.encode(text, normalize_embeddings=True)
    return vec.tolist()


def embed_texts(texts: List[str]) -> List[List[float]]:
    model = get_model()
    vecs = model.encode(texts, normalize_embeddings=True)
    return [v.tolist() for v in vecs]


def batch_insert_vectors(clause_ids: List[int], embeddings: List[List[float]]):
    conn = get_connection()
    conn.execute(
        text("INSERT INTO vss_clauses (rowid, embedding) VALUES (:rowid, :embedding)"),
        [{"rowid": cid, "embedding": json.dumps(emb)} for cid, emb in zip(clause_ids, embeddings)]
    )
    conn.commit()
    conn.close()


def delete_document_vectors(doc_id: int):
    conn = get_connection()
    rows = conn.execute(
        text("SELECT id FROM clauses WHERE doc_id = :doc_id"),
        {"doc_id": doc_id}
    ).fetchall()
    ids = [row.id for row in rows]
    if ids:
        placeholders = ", ".join(f":id_{i}" for i in range(len(ids)))
        params = {f"id_{i}": rid for i, rid in enumerate(ids)}
        conn.execute(
            text(f"DELETE FROM vss_clauses WHERE rowid IN ({placeholders})"),
            params
        )
        conn.commit()
    conn.close()


def search_similar(query: str, top_k: int = TOP_K, doc_id: Optional[int] = None) -> List[SearchResult]:
    """语义搜索，使用纯 Python 向量余弦相似度"""
    conn = get_connection()
    query_vec = embed_text(query)

    if doc_id:
        rows = conn.execute(
            text("SELECT id FROM clauses WHERE doc_id = :doc_id"),
            {"doc_id": doc_id}
        ).fetchall()
        ids = [r.id for r in rows]
        if not ids:
            conn.close()
            return []
        placeholders = ", ".join(f":id_{i}" for i in range(len(ids)))
        params = {f"id_{i}": rid for i, rid in enumerate(ids)}
        vss_rows = conn.execute(
            text(f"SELECT rowid, embedding FROM vss_clauses WHERE rowid IN ({placeholders})"),
            params
        ).fetchall()
    else:
        vss_rows = conn.execute(
            text("SELECT rowid, embedding FROM vss_clauses")
        ).fetchall()

    scored = []
    for row in vss_rows:
        vec = json.loads(row.embedding)
        sim = _cosine_similarity(query_vec, vec)
        scored.append((row.rowid, sim))

    scored.sort(key=lambda x: x[1], reverse=True)
    top = scored[:top_k]

    if not top:
        conn.close()
        return []

    clause_ids = [rowid for rowid, _ in top]
    sim_map = {rowid: sim for rowid, sim in top}
    placeholders = ", ".join(f":id_{i}" for i in range(len(clause_ids)))
    params = {f"id_{i}": cid for i, cid in enumerate(clause_ids)}
    rows = conn.execute(
        text(f"""SELECT c.id, c.clause_number, c.content, c.page_number,
                   d.title as doc_title, d.code as doc_code
            FROM clauses c
            JOIN documents d ON c.doc_id = d.id
            WHERE c.id IN ({placeholders})"""),
        params
    ).fetchall()
    conn.close()

    row_map = {row.id: row for row in rows}

    return [
        SearchResult(
            clause_id=cid,
            clause_number=row_map[cid].clause_number,
            content=row_map[cid].content,
            page_number=row_map[cid].page_number,
            document_title=row_map[cid].doc_title,
            document_code=row_map[cid].doc_code,
            score=round(sim_map.get(cid, 0.0), 4)
        )
        for cid in clause_ids if cid in row_map
    ]


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0
```

---

### Task 8: 文档管理路由（上传/列表/删除）

**Files:**
- Create: `D:\QReference to Standards\app\routers\documents.py`

- [ ] **Step 1: 创建 documents.py**

```python
import os
import uuid
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks
from sqlalchemy import text
from app.config import UPLOAD_DIR
from app.database import get_connection
from app.routers.dependencies import get_current_user, require_admin
from app.schemas.schemas import DocumentResponse, DocumentListResponse
from app.services.ocr_service import ocr_pdf
from app.services.text_processor import process_page_blocks
from app.services.vector_service import embed_texts, batch_insert_vectors, delete_document_vectors

router = APIRouter(prefix="/api/documents", tags=["documents"])


def process_document(doc_id: int, file_path: str):
    conn = get_connection()
    conn.execute(text("UPDATE documents SET status = 'processing' WHERE id = :id"), {"id": doc_id})
    conn.commit()
    conn.close()

    try:
        pages = ocr_pdf(file_path)
        conn = get_connection()
        try:
            all_clause_ids = []
            all_embeddings = []

            for page in pages:
                page_num = page["page_number"]
                blocks = page["blocks"]
                if not blocks:
                    continue
                clauses = process_page_blocks(blocks, page_num)
                for clause in clauses:
                    result = conn.execute(
                        text("INSERT INTO clauses (doc_id, clause_number, content, page_number) "
                             "VALUES (:doc_id, :number, :content, :page)"),
                        {"doc_id": doc_id, "number": clause.get("number", ""),
                         "content": clause["content"], "page": clause.get("page_number")}
                    )
                    all_clause_ids.append(result.lastrowid)
                    all_embeddings.append(clause["content"])

            conn.execute(
                text("UPDATE documents SET page_count = :count, status = 'done' WHERE id = :id"),
                {"count": len(pages), "id": doc_id}
            )
            conn.commit()
        finally:
            conn.close()

        if all_embeddings:
            vectors = embed_texts(all_embeddings)
            batch_insert_vectors(all_clause_ids, vectors)

    except Exception as e:
        conn = get_connection()
        conn.execute(text("UPDATE documents SET status = 'failed' WHERE id = :id"), {"id": doc_id})
        conn.commit()
        conn.close()
        raise e


@router.post("/upload", response_model=DocumentResponse)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(...),
    code: str = Form(""),
    description: str = Form(""),
    user: dict = Depends(require_admin)
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    filename = f"{uuid.uuid4().hex}_{file.filename}"
    file_path = os.path.join(str(UPLOAD_DIR), filename)
    with open(file_path, "wb") as f:
        content = await file.read()
        f.write(content)

    conn = get_connection()
    result = conn.execute(
        text("INSERT INTO documents (title, code, description, filename, file_path) "
             "VALUES (:title, :code, :description, :filename, :file_path)"),
        {"title": title, "code": code, "description": description,
         "filename": filename, "file_path": file_path}
    )
    doc_id = result.lastrowid
    conn.commit()
    conn.close()

    background_tasks.add_task(process_document, doc_id, file_path)

    return DocumentResponse(
        id=doc_id, title=title, code=code, description=description,
        filename=filename, page_count=0, status="pending", created_at=""
    )


@router.get("", response_model=DocumentListResponse)
def list_documents(user: dict = Depends(get_current_user)):
    conn = get_connection()
    rows = conn.execute(text("SELECT * FROM documents ORDER BY created_at DESC")).fetchall()
    conn.close()
    documents = []
    for row in rows:
        documents.append(DocumentResponse(
            id=row.id, title=row.title, code=row.code,
            description=row.description, filename=row.filename,
            page_count=row.page_count, status=row.status,
            created_at=str(row.created_at) if row.created_at else ""
        ))
    return DocumentListResponse(documents=documents, total=len(documents))


@router.get("/{doc_id}", response_model=DocumentResponse)
def get_document(doc_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    row = conn.execute(
        text("SELECT * FROM documents WHERE id = :id"), {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentResponse(
        id=row.id, title=row.title, code=row.code,
        description=row.description, filename=row.filename,
        page_count=row.page_count, status=row.status,
        created_at=str(row.created_at) if row.created_at else ""
    )


@router.get("/{doc_id}/status")
def get_document_status(doc_id: int, user: dict = Depends(get_current_user)):
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, status, page_count FROM documents WHERE id = :id"), {"id": doc_id}
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"id": row.id, "status": row.status, "page_count": row.page_count}


@router.delete("/{doc_id}")
def delete_document(doc_id: int, user: dict = Depends(require_admin)):
    conn = get_connection()
    row = conn.execute(
        text("SELECT file_path FROM documents WHERE id = :id"), {"id": doc_id}
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Document not found")

    delete_document_vectors(doc_id)
    conn.execute(text("DELETE FROM clauses WHERE doc_id = :doc_id"), {"doc_id": doc_id})
    conn.execute(text("DELETE FROM documents WHERE id = :id"), {"id": doc_id})
    conn.commit()
    conn.close()

    if row.file_path and os.path.exists(row.file_path):
        os.remove(row.file_path)

    return {"message": "Document deleted"}
```

---

### Task 9: 搜索路由

**Files:**
- Create: `D:\QReference to Standards\app\routers\search.py`

- [ ] **Step 1: 创建 search.py**

```python
from fastapi import APIRouter, Depends
from app.routers.dependencies import get_current_user
from app.schemas.schemas import SearchRequest, SearchResponse, SearchResultItem, DocumentInfo
from app.services.vector_service import search_similar

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("", response_model=SearchResponse)
def search(req: SearchRequest, user: dict = Depends(get_current_user)):
    results = search_similar(req.query, top_k=req.top_k, doc_id=req.doc_id)
    items = [
        SearchResultItem(
            clause_id=r.clause_id, clause_number=r.clause_number,
            content=r.content, page_number=r.page_number,
            document=DocumentInfo(title=r.document_title, code=r.document_code),
            score=r.score
        )
        for r in results
    ]
    return SearchResponse(query=req.query, results=items, total=len(items))
```

---

### Task 10: AI 总结路由（SSE 流式）

**Files:**
- Create: `D:\QReference to Standards\app\routers\ask.py`
- Create: `D:\QReference to Standards\app\services\llm_service.py`

- [ ] **Step 1: 创建 llm_service.py**

```python
from typing import List, AsyncGenerator
import httpx
import json
from app.config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL


async def stream_summary(query: str, clause_texts: List[str]) -> AsyncGenerator[str, None]:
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
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        break
                    yield f"data: {data}\n\n"
```

- [ ] **Step 2: 创建 ask.py**

```python
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from app.routers.dependencies import get_current_user
from app.schemas.schemas import AskRequest
from app.database import get_connection
from app.services.llm_service import stream_summary

router = APIRouter(prefix="/api/ask", tags=["ask"])


@router.post("")
async def ask(req: AskRequest, user: dict = Depends(get_current_user)):
    conn = get_connection()
    placeholders = ", ".join(f":cid_{i}" for i in range(len(req.clause_ids)))
    params = {f"cid_{i}": cid for i, cid in enumerate(req.clause_ids)}
    rows = conn.execute(
        text(f"""SELECT c.clause_number, c.content, d.title as doc_title, d.code as doc_code
            FROM clauses c
            JOIN documents d ON c.doc_id = d.id
            WHERE c.id IN ({placeholders})"""),
        params
    ).fetchall()
    conn.close()

    clause_texts = []
    for row in rows:
        source = f"{row.doc_title}"
        if row.doc_code:
            source += f" ({row.doc_code})"
        if row.clause_number:
            source += f" 第{row.clause_number}条"
        clause_texts.append(f"{source}\n{row.content}")

    return StreamingResponse(
        stream_summary(req.query, clause_texts),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )
```

---

### Task 11: FastAPI 应用入口（main.py）

**Files:**
- Create: `D:\QReference to Standards\app\main.py`

- [ ] **Step 1: 创建 main.py**

```python
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.database import init_db
from app.routers import auth, documents, search, ask

app = FastAPI(title="测绘规范知识库", version="1.0.0")


@app.on_event("startup")
def startup():
    init_db()


# 挂载静态文件服务
app.mount("/static", StaticFiles(directory="app/static"), name="static")

# 注册路由
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(search.router)
app.include_router(ask.router)


@app.get("/")
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/static/index.html")
```

---

### Task 12: 前端 — 样式文件（内容同当前实现，略）

*此部分无技术栈变更*

---

### Task 13: 前端 — JavaScript 交互逻辑（内容同当前实现，略）

*此部分无技术栈变更*

---

### Task 14: 前端 — HTML 页面（内容同当前实现，略）

*此部分无技术栈变更*

---

### Task 15: README 和最终验证

**Files:**
- Create: `D:\QReference to Standards\README.md`

- [ ] **Step 1: 创建 README.md**

```markdown
# 测绘地理信息规范法规知识库

基于语义搜索的测绘规范法规知识库系统，支持 PDF 上传、OCR 识别、语义检索和 AI 辅助总结。

## 功能

- 📄 **PDF 规范上传**：上传扫描件 PDF，自动 OCR 识别和索引
- 🔍 **语义搜索**：用自然语言搜索规范条款，支持模糊匹配
- 📋 **原文展示**：直接展示条款原文，标注来源规范名称、编号、页码
- ✨ **AI 总结**（可选）：一键生成搜索结果的核心要求总结

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置 MySQL 数据库

创建数据库：
```bash
mysql -u root -p -e "CREATE DATABASE knowledge_base CHARACTER SET utf8mb4"
```

设置环境变量（或修改 `app/config.py` 默认值）：
```bash
export DB_PASSWORD="your_password"
# Windows: `set DB_PASSWORD=your_password` (CMD) 或 `$env:DB_PASSWORD="your_password"` (PowerShell)
```

### 3. 初始化并启动

```bash
python -c "from app.database import init_db; init_db()"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 配置

| 环境变量 | 说明 |
|---------|------|
| `DATABASE_URL` | MySQL 连接 URL（优先级高于下面四项） |
| `DB_USER` | 数据库用户名，默认 `root` |
| `DB_PASSWORD` | 数据库密码 |
| `DB_HOST` | 数据库主机，默认 `localhost` |
| `DB_PORT` | 数据库端口，默认 `3306` |
| `DB_NAME` | 数据库名，默认 `knowledge_base` |
| `SECRET_KEY` | JWT 签名密钥（生产环境必须修改） |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（AI 总结功能需要） |

## 技术栈

- **后端**：FastAPI + SQLAlchemy + MySQL
- **OCR**：PaddleOCR (PP-OCRv5)
- **向量模型**：shibing624/text2vec-base-chinese
- **前端**：原生 HTML + CSS + JavaScript
```

- [ ] **Step 2: 验证项目结构完整性**

Run:
```bash
dir /s /b D:\QReference to Standards\app\*.py D:\QReference to Standards\app\static\*.* D:\QReference to Standards\tests\*.py D:\QReference to Standards\requirements.txt D:\QReference to Standards\README.md
```

Expected: 列出所有关键文件，确保没有遗漏。

- [ ] **Step 3: 验证 MySQL 连接**

Run:
```bash
cd D:\QReference to Standards
python -c "from app.database import init_db; init_db(); print('DB initialized OK')"
```

Expected: 控制台输出 "DB initialized OK"。测试时使用 SQLite 自动切换。

- [ ] **Step 4: 验证测试通过**

Run:
```bash
cd D:\QReference to Standards
pip install pytest pytest-asyncio
python -m pytest tests/ -v
```

Expected: 40 个测试全部通过。

- [ ] **Step 5: 全部提交**

```bash
cd D:\QReference to Standards
git add -A
git commit -m "feat: 测绘规范知识库系统
- FastAPI 项目骨架
- MySQL + SQLAlchemy 数据库（测试用 SQLite 自动切换）
- PaddleOCR 文本识别流水线
- 文本后处理（段落合并、条款切分）
- 语义搜索（text2vec + Python 余弦相似度）
- AI 总结（DeepSeek API 流式输出）
- JWT 用户认证
- 三个前端页面（登录/搜索/管理）

Co-Authored-By: Claude Opus 4.7 <noreply@anthropic.com>"
```

---

## 自检覆盖检查

对照设计文档逐项核对该计划：

| 设计文档章节 | 对应任务 | 状态 |
|-------------|---------|------|
| 2. 技术选型 | Task 1 (requirements.txt) | ✅ |
| 3. 系统架构 | Task 11 (main.py) | ✅ |
| 4.1 PDF 解析 | Task 5 (ocr_service.py) | ✅ |
| 4.2 PaddleOCR | Task 5 (ocr_service.py) | ✅ |
| 4.3 文本后处理 | Task 6 (text_processor.py) | ✅ |
| 4.4 向量化 | Task 7 (vector_service.py) | ✅ |
| 4.5 增量入库 | Task 8 (documents.py) | ✅ |
| 5. 数据库设计 | Task 2 (database.py) | ✅ |
| 6.1 认证 API | Task 4 (auth.py) | ✅ |
| 6.2 文档管理 API | Task 8 (documents.py) | ✅ |
| 6.3 搜索 API | Task 9 (search.py) | ✅ |
| 6.4 AI 总结 API | Task 10 (ask.py) | ✅ |
| 7. 前端界面 | Task 12-14 (HTML/CSS/JS) | ✅ |
| 8. AI 总结设计 | Task 10 (llm_service.py) | ✅ |
| 9. 部署方案 | README.md（参考） | ✅ |
| 10. 安全设计 | Task 4 (JWT/bcrypt) | ✅ |
| 11. 项目结构 | 全部任务 | ✅ |
