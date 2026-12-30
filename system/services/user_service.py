"""CRM staff users, roles, and bootstrap."""

from __future__ import annotations

import os

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from data.models.master_data import AccountManager, Partner
from data.models.service_sale import ServiceSale
from data.models.user import User, UserRole
from system.auth.rbac import ACC_MNGER, ADMIN, PARTNER, ROLE_LABELS, TEKNIK, normalize_role
from system.services.auth_service import AuthService

STAFF_ROLES = (
    (ADMIN, "Yönetici", 1),
    (PARTNER, "Partner", 40),
    (ACC_MNGER, "Hesap yöneticisi", 50),
    (TEKNIK, "Teknik ekip", 60),
)


class UserService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.auth = AuthService(db)

    def ensure_schema(self) -> None:
        bind = self.db.get_bind()
        UserRole.__table__.create(bind=bind, checkfirst=True)
        User.__table__.create(bind=bind, checkfirst=True)
        statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS partner_id INTEGER",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
            "ALTER TABLE customers ADD COLUMN IF NOT EXISTS partner_id INTEGER",
            "ALTER TABLE customers ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
            "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS partner_id INTEGER",
            "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
            "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS teknik_user_id INTEGER",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_user_id INTEGER",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_name VARCHAR(160)",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(50)",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_id INTEGER",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_name VARCHAR(160)",
            "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS action_kind VARCHAR(40)",
        ]
        for sql in statements:
            self.db.execute(text(sql))
        for code, name, level in STAFF_ROLES:
            role = self.db.scalars(select(UserRole).where(UserRole.role_code == code)).first()
            if role is None:
                self.db.add(UserRole(role_code=code, role_name=name, level=level))
        self.db.commit()
        self._backfill_ownership()
        self._bootstrap_admin()

    def _backfill_ownership(self) -> None:
        managers = {
            (row.full_name or "").strip(): row.id
            for row in self.db.scalars(select(AccountManager)).all()
            if row.full_name
        }
        partners = {
            (row.name or "").strip(): row.id
            for row in self.db.scalars(select(Partner)).all()
            if row.name
        }
        for sale in self.db.scalars(select(ServiceSale)).all():
            if sale.account_manager_id is None and sale.acc_mnger:
                sale.account_manager_id = managers.get(sale.acc_mnger.strip())
            if sale.partner_id is None and sale.sales_channel:
                sale.partner_id = partners.get(sale.sales_channel.strip())
            customer = sale.customer
            if customer is None:
                continue
            if customer.account_manager_id is None and sale.account_manager_id:
                customer.account_manager_id = sale.account_manager_id
            if customer.partner_id is None and sale.partner_id:
                customer.partner_id = sale.partner_id
        self.db.commit()

    def _bootstrap_admin(self) -> None:
        count = self.db.scalar(select(func.count()).select_from(User)) or 0
        if count:
            return
        username = (os.getenv("ADMIN_BOOTSTRAP_USERNAME") or "admin").strip() or "admin"
        password = os.getenv("ADMIN_BOOTSTRAP_PASSWORD") or ""
        if not password:
            print("[auth] users table empty and ADMIN_BOOTSTRAP_PASSWORD is unset; login is blocked")
            return
        role = self.db.scalars(select(UserRole).where(UserRole.role_code == ADMIN)).first()
        self.db.add(
            User(
                username=username,
                password_hash=self.auth.hash_password(password),
                full_name="Yönetici",
                role_id=role.id if role else None,
                is_active=True,
            )
        )
        self.db.commit()
        print(f"[auth] bootstrap admin created: {username}")

    def list_users(self) -> list[dict]:
        roles = {row.id: row for row in self.db.scalars(select(UserRole)).all()}
        rows = []
        for user in self.db.scalars(select(User).order_by(User.id)).all():
            role = roles.get(user.role_id) if user.role_id else None
            rows.append(
                {
                    "id": user.id,
                    "username": user.username,
                    "full_name": user.full_name or "",
                    "email": user.email or "",
                    "role_id": user.role_id,
                    "role_code": role.role_code if role else "",
                    "role_name": ROLE_LABELS.get(role.role_code, role.role_name) if role else "—",
                    "partner_id": user.partner_id,
                    "account_manager_id": user.account_manager_id,
                    "is_active": bool(user.is_active),
                }
            )
        return rows

    def save_user(
        self,
        *,
        actor: dict,
        record_id: int | None,
        username: str,
        full_name: str,
        email: str,
        role_code: str,
        partner_id: int | None,
        account_manager_id: int | None,
        password: str,
        is_active: bool,
        teknik_service_ids: list[int] | None = None,
        role_id: int | None = None,
    ) -> User:
        if role_id:
            role_row = self.db.get(UserRole, int(role_id))
            if role_row is None:
                raise ValueError("Rol kaydı yok.")
            role_code = role_row.role_code
        role_code = normalize_role(role_code)
        if role_code not in {ADMIN, PARTNER, ACC_MNGER, TEKNIK}:
            raise ValueError("Geçersiz rol.")
        if actor.get("id") and record_id and int(actor["id"]) == int(record_id):
            current = normalize_role(actor.get("role_code"))
            if current != role_code:
                raise ValueError("Kendi rolünüzü değiştiremezsiniz.")
            if role_code == ADMIN and current != ADMIN:
                raise ValueError("Kendi hesabınızı yönetici yapamazsınız.")
        if role_code == ADMIN and normalize_role(actor.get("role_code")) != ADMIN and not (
            actor.get("role_id") and int(actor.get("role_id") or 0) == 1
        ):
            raise ValueError("Yönetici rolü atanamaz.")
        if role_code == PARTNER:
            if not partner_id:
                raise ValueError("Partner kullanıcısı bir partner kaydına bağlanmalıdır.")
            if self.db.get(Partner, int(partner_id)) is None:
                raise ValueError("Seçilen partner kaydı bulunamadı.")
        if role_code == ACC_MNGER:
            if not account_manager_id:
                raise ValueError("Hesap yöneticisi bir account manager kaydına bağlanmalıdır.")
            if self.db.get(AccountManager, int(account_manager_id)) is None:
                raise ValueError("Seçilen hesap yöneticisi kaydı bulunamadı.")
        if password and len(password) < 6:
            raise ValueError("Şifre en az 6 karakter olmalıdır.")
        username = username.strip()
        if not username:
            raise ValueError("Kullanıcı adı zorunludur.")
        role = self.db.scalars(select(UserRole).where(UserRole.role_code == role_code)).first()
        if role is None:
            raise ValueError("Rol kaydı yok.")
        if record_id:
            user = self.db.get(User, record_id)
            if user is None:
                raise ValueError("Kullanıcı bulunamadı.")
        else:
            existing = self.db.scalars(select(User).where(User.username == username)).first()
            if existing:
                raise ValueError("Bu kullanıcı adı kullanılıyor.")
            if not password:
                raise ValueError("Yeni kullanıcı için şifre zorunludur.")
            user = User(username=username, password_hash=self.auth.hash_password(password))
            self.db.add(user)
        clash = self.db.scalars(
            select(User).where(User.username == username, User.id != (user.id or 0))
        ).first()
        if clash:
            raise ValueError("Bu kullanıcı adı kullanılıyor.")
        email_clean = email.strip().lower()
        if email_clean:
            email_clash = self.db.scalars(
                select(User).where(func.lower(User.email) == email_clean, User.id != (user.id or 0))
            ).first()
            if email_clash:
                raise ValueError("Bu e-posta kullanılıyor.")
        if user.role_id:
            current_role = self.db.get(UserRole, user.role_id)
            if (
                current_role
                and current_role.role_code == ADMIN
                and (role_code != ADMIN or not is_active)
            ):
                admin_count = self.db.scalar(
                    select(func.count())
                    .select_from(User)
                    .join(UserRole, User.role_id == UserRole.id)
                    .where(UserRole.role_code == ADMIN, User.is_active.is_(True))
                ) or 0
                if admin_count <= 1:
                    raise ValueError("Son aktif yönetici pasife alınamaz.")
        previous_email = (user.email or "").strip().lower()
        user.username = username
        user.full_name = full_name.strip() or None
        user.email = email_clean or None
        if email_clean and previous_email and user.username.strip().lower() == previous_email:
            username_clash = self.db.scalars(
                select(User).where(User.username == email_clean, User.id != (user.id or 0))
            ).first()
            if username_clash:
                raise ValueError("Bu e-posta kullanıcı adı olarak kullanılıyor.")
            user.username = email_clean
        user.role_id = role.id
        user.partner_id = partner_id if role_code == PARTNER else None
        user.account_manager_id = account_manager_id if role_code == ACC_MNGER else None
        user.is_active = is_active
        if password:
            user.password_hash = self.auth.hash_password(password)
        self.db.flush()
        if role_code == TEKNIK and teknik_service_ids is not None:
            assigned = set(teknik_service_ids)
            for sale in self.db.scalars(select(ServiceSale)).all():
                if sale.id in assigned:
                    sale.teknik_user_id = user.id
                elif sale.teknik_user_id == user.id:
                    sale.teknik_user_id = None
        self.db.commit()
        self.db.refresh(user)
        return user

    def register_pending(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
    ) -> User:
        email = (email or "").strip().lower()
        if not email or "@" not in email:
            raise ValueError("Geçerli bir e-posta girin.")
        if not password or len(password) < 6:
            raise ValueError("Şifre en az 6 karakter olmalıdır.")
        existing = self.db.scalars(
            select(User).where((User.email == email) | (User.username == email))
        ).first()
        if existing:
            raise ValueError("Bu e-posta ile kayıt zaten var.")
        user = User(
            username=email,
            email=email,
            full_name=(full_name or "").strip() or None,
            password_hash=self.auth.hash_password(password),
            is_active=False,
        )
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)
        return user

    def reset_password(self, *, actor: dict, user_id: int, password: str, email: str | None = None) -> None:
        if normalize_role(actor.get("role_code")) != ADMIN:
            raise ValueError("Şifre sıfırlama yalnızca yönetici içindir.")
        if not password or len(password) < 6:
            raise ValueError("Şifre en az 6 karakter olmalıdır.")
        user = self.db.get(User, user_id)
        if user is None:
            raise ValueError("Kullanıcı bulunamadı.")
        email_clean = (email or "").strip().lower()
        if email_clean:
            if "@" not in email_clean:
                raise ValueError("Geçerli bir e-posta girin.")
            email_clash = self.db.scalars(
                select(User).where(func.lower(User.email) == email_clean, User.id != user.id)
            ).first()
            if email_clash:
                raise ValueError("Bu e-posta kullanılıyor.")
            previous_email = (user.email or "").strip().lower()
            user.email = email_clean
            if previous_email and (user.username or "").strip().lower() == previous_email:
                username_clash = self.db.scalars(
                    select(User).where(User.username == email_clean, User.id != user.id)
                ).first()
                if username_clash:
                    raise ValueError("Bu e-posta kullanıcı adı olarak kullanılıyor.")
                user.username = email_clean
        user.password_hash = self.auth.hash_password(password)
        self.db.commit()
