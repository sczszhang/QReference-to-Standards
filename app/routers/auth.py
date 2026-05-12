from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
import bcrypt
import jwt
from datetime import datetime, timedelta, timezone
from sqlalchemy import text
from app.config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_HOURS, COOKIE_NAME, COOKIE_PATH, COOKIE_SAMESITE, COOKIE_HTTPONLY, COOKIE_MAX_AGE
from app.database import get_connection
from app.schemas.schemas import LoginRequest, RegisterRequest, TokenResponse
from app.routers.dependencies import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


def create_access_token(username: str, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {"sub": username, "role": role, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def _set_token_cookie(response: JSONResponse, token: str):
    """Set HttpOnly SameSite=Strict cookie with the JWT."""
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE,
        path=COOKIE_PATH,
        httponly=COOKIE_HTTPONLY,
        samesite=COOKIE_SAMESITE,
    )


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
    body = TokenResponse(access_token=token, username=req.username, role=role)
    response = JSONResponse(content=body.model_dump())
    _set_token_cookie(response, token)
    return response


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
    body = TokenResponse(access_token=token, username=row.username, role=row.role)
    response = JSONResponse(content=body.model_dump())
    _set_token_cookie(response, token)
    return response


@router.post("/logout")
def logout():
    response = JSONResponse(content={"message": "Logged out"})
    response.delete_cookie(
        key=COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=COOKIE_HTTPONLY,
        samesite=COOKIE_SAMESITE,
    )
    return response


@router.get("/me")
def get_me(user: dict = Depends(get_current_user)):
    return user
