from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from data.config.db import get_db
from data.models.user import User, UserRole
from system.auth.jwt import decode_token
from system.auth.rbac import normalize_role

security = HTTPBearer(auto_error=False)
COOKIE_NAME = "auth_token"


def user_from_token(db: Session, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = decode_token(token)
    except Exception:  # noqa: BLE001
        return None
    user = db.get(User, payload.get("id"))
    if not user or not user.is_active:
        return None
    role_code = None
    if user.role_id:
        role = db.get(UserRole, user.role_id)
        role_code = normalize_role(role.role_code) if role else None
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role_id": user.role_id,
        "role_code": role_code,
        "partner_id": user.partner_id,
        "account_manager_id": user.account_manager_id,
        "musteri_id": user.musteri_id,
    }


def get_current_user(
    request: Request,
    creds: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: Session = Depends(get_db),
) -> dict[str, Any] | None:
    state_user = getattr(request.state, "user", None)
    if state_user:
        return state_user
    token = creds.credentials if creds else None
    if not token:
        token = request.cookies.get(COOKIE_NAME)
    if not token:
        token = request.headers.get("x-auth-token")
    return user_from_token(db, token)


def require_auth(user: dict | None = Depends(get_current_user)) -> dict:
    if not user:
        raise HTTPException(status_code=401, detail="Oturum gerekli")
    return user
