from __future__ import annotations

import os
from datetime import datetime

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from data.models.user import User, UserRole
from system.auth.jwt import create_access_token
from system.auth.rbac import normalize_role
from system.services.radius_auth import RadiusAuthError, authenticate_staff

def auth_provider() -> str:
    raw = (os.getenv("AUTH_PROVIDER") or "local").strip().lower()
    return "radius" if raw == "radius" else "local"


class AuthService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def verify_password(self, plain: str, hashed: str) -> bool:
        try:
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
        except ValueError:
            return False

    def hash_password(self, plain: str) -> str:
        return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    def _role_code(self, user: User) -> str | None:
        if not user.role_id:
            return None
        role = self.db.get(UserRole, user.role_id)
        return normalize_role(role.role_code) if role else None

    def _find_user(self, identity: str) -> User | None:
        identity = (identity or "").strip()
        if not identity:
            return None
        user = self.db.scalars(select(User).where(User.username == identity)).first()
        if user:
            return user
        lowered = identity.lower()
        user = self.db.scalars(select(User).where(User.username == lowered)).first()
        if user:
            return user
        return self.db.scalars(select(User).where(func.lower(User.email) == lowered)).first()

    def _mapped_user(self, username: str) -> User:
        user = self._find_user(username)
        if not user or not user.is_active:
            raise ValueError("Bu kullanıcı için aktif CRM kaydı yok.")
        return user

    def login(self, username: str, password: str) -> dict:
        username = (username or "").strip()
        if not username or not password:
            raise ValueError("Geçersiz kullanıcı veya şifre")
        if auth_provider() == "radius":
            try:
                authenticate_staff(username, password)
            except RadiusAuthError as exc:
                raise ValueError(str(exc)) from exc
            user = self._mapped_user(username)
        else:
            user = self._find_user(username)
            if not user or not user.is_active:
                raise ValueError("Geçersiz kullanıcı veya şifre")
            if not self.verify_password(password, user.password_hash):
                raise ValueError("Geçersiz kullanıcı veya şifre")

        role_code = self._role_code(user)
        user.last_login = datetime.now()
        self.db.commit()

        token = create_access_token(
            {
                "id": user.id,
                "username": user.username,
                "role_id": user.role_id,
                "role_code": role_code,
                "partner_id": user.partner_id,
                "account_manager_id": user.account_manager_id,
                "musteri_id": user.musteri_id,
            }
        )
        return {
            "token": token,
            "user": {
                "id": user.id,
                "username": user.username,
                "full_name": user.full_name,
                "role_code": role_code,
                "partner_id": user.partner_id,
                "account_manager_id": user.account_manager_id,
                "musteri_id": user.musteri_id,
            },
        }
