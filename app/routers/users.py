import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from app.database import get_connection
from app.routers.dependencies import get_current_user, require_admin
from app.schemas.schemas import UserResponse, UserListResponse, UserRoleUpdate

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/users", tags=["users"])


def _user_from_row(row):
    return UserResponse(
        id=row.id,
        username=row.username,
        role=row.role,
        created_at=str(row.created_at) if row.created_at else ""
    )


@router.get("", response_model=UserListResponse)
def list_users(user: dict = Depends(require_admin)):
    conn = get_connection()
    rows = conn.execute(
        text("SELECT id, username, role, created_at FROM users ORDER BY created_at DESC")
    ).fetchall()
    conn.close()
    return UserListResponse(
        users=[_user_from_row(row) for row in rows],
        total=len(rows)
    )


@router.put("/{user_id}/role")
def update_user_role(user_id: int, body: UserRoleUpdate, user: dict = Depends(require_admin)):
    if user_id == user.get("id"):
        raise HTTPException(status_code=400, detail="不能修改自己的角色")
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, username, role FROM users WHERE id = :id"),
        {"id": user_id}
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="用户不存在")
    conn.execute(
        text("UPDATE users SET role = :role WHERE id = :id"),
        {"role": body.role, "id": user_id}
    )
    conn.commit()
    conn.close()
    return {"message": f"用户 {row.username} 角色已更新为 {body.role}"}


@router.delete("/{user_id}")
def delete_user(user_id: int, user: dict = Depends(require_admin)):
    if user_id == user.get("id"):
        raise HTTPException(status_code=400, detail="不能删除自己的账号")
    conn = get_connection()
    row = conn.execute(
        text("SELECT id, username FROM users WHERE id = :id"),
        {"id": user_id}
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="用户不存在")
    conn.execute(
        text("DELETE FROM users WHERE id = :id"),
        {"id": user_id}
    )
    conn.commit()
    conn.close()
    return {"message": f"用户 {row.username} 已删除"}
