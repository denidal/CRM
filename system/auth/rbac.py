"""Role checks and customer/service data scope."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from data.models.customer import Customer
from data.models.master_data import AccountManager, Partner
from data.models.service_sale import ServiceSale
from data.models.user import User, UserRole

ADMIN = "admin"
PARTNER = "partner"
ACC_MNGER = "acc_mnger"
TEKNIK = "teknik_ekip"
COMMERCIAL_ROLES = {PARTNER, ACC_MNGER}
FIELD_STATUSES = {"kurulum", "handover", "satis_onay", "kurulumda", "installation"}
KURULUM_STATUSES = {"kurulum", "kurulumda", "installation"}

ROLE_LABELS = {
    ADMIN: "Yönetici",
    PARTNER: "Partner",
    ACC_MNGER: "Hesap yöneticisi",
    TEKNIK: "Teknik ekip",
}


def normalize_role(role_code: str | None) -> str:
    raw = (role_code or "").strip().lower()
    aliases = {
        "yonetici": ADMIN,
        "administrator": ADMIN,
        "acc_manager": ACC_MNGER,
        "account_manager": ACC_MNGER,
        "teknik": TEKNIK,
        "tech": TEKNIK,
    }
    return aliases.get(raw, raw)


def session_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Oturum gerekli")
    return user


def role_of(user: dict[str, Any] | None) -> str:
    return normalize_role((user or {}).get("role_code"))


def is_admin(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    if role_of(user) == ADMIN:
        return True
    try:
        return int(user.get("role_id") or 0) == 1
    except (TypeError, ValueError):
        return False


def is_manager(user: dict[str, Any] | None) -> bool:
    if not user or is_admin(user):
        return False
    if role_of(user) == ACC_MNGER:
        return True
    try:
        return int(user.get("role_id") or 0) == 3
    except (TypeError, ValueError):
        return False


def can_assign_kurulum(user: dict[str, Any] | None) -> bool:
    return is_admin(user) or is_manager(user)


def can_assign_handover(user: dict[str, Any] | None) -> bool:
    return can_assign_kurulum(user)


def actor_snapshot(user: dict[str, Any] | None) -> dict[str, Any]:
    user = user or {}
    role = role_of(user)
    if is_admin(user):
        role = ADMIN
    name = (user.get("full_name") or user.get("username") or "").strip() or None
    return {
        "actor_user_id": int(user["id"]) if user.get("id") is not None else None,
        "actor_name": name,
        "actor_role": role or None,
        "changed_by": role or "sistem",
    }


def is_teknik(user: dict[str, Any] | None) -> bool:
    if not user or is_admin(user):
        return False
    if role_of(user) == TEKNIK:
        return True
    try:
        return int(user.get("role_id") or 0) == 4
    except (TypeError, ValueError):
        return False


def _teknik_queue_clause(user_id: int):
    return or_(
        ServiceSale.teknik_user_id == user_id,
        (ServiceSale.status == "kurulum") & (ServiceSale.teknik_user_id.is_(None)),
    )


def require_admin(user: dict[str, Any]) -> None:
    if not is_admin(user):
        raise HTTPException(status_code=403, detail="Bu işlem yalnızca yönetici içindir.")


def can_manage_catalog(user: dict[str, Any] | None) -> bool:
    return is_admin(user)


def can_view_catalog(user: dict[str, Any] | None) -> bool:
    return is_admin(user) or role_of(user) in {PARTNER, ACC_MNGER}


def can_view_commercial(user: dict[str, Any] | None) -> bool:
    if is_admin(user):
        return True
    return role_of(user) != TEKNIK


def can_create_customer(user: dict[str, Any] | None) -> bool:
    if is_admin(user):
        return True
    return role_of(user) == PARTNER and bool((user or {}).get("partner_id"))


def can_edit_customer_card(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    if is_teknik(user):
        return False
    return True


def apply_created_customer_scope(db: Session, user: dict[str, Any], customer: Customer) -> Customer:
    if role_of(user) == PARTNER and user.get("partner_id"):
        customer.partner_id = int(user["partner_id"])
        db.commit()
        db.refresh(customer)
    return customer


COMMERCIAL_FIELDS = (
    "fiyat",
    "para_birimi",
    "billing_frequency",
    "taahhut_suresi",
    "sozlesme_suresi",
    "previous_fiyat",
    "prorated_amount",
    "billing_proration_note",
    "catalog_price_key",
)


def redact_commercial_fields(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return row
    for key in COMMERCIAL_FIELDS:
        if key in row:
            row[key] = None
    return row


def _partner_name(db: Session, partner_id: int | None) -> str | None:
    if not partner_id:
        return None
    row = db.get(Partner, partner_id)
    return row.name if row else None


def _manager_name(db: Session, account_manager_id: int | None) -> str | None:
    if not account_manager_id:
        return None
    row = db.get(AccountManager, account_manager_id)
    return row.full_name if row else None


def visible_customer_ids(db: Session, user: dict[str, Any]) -> set[int] | None:
    """None means every customer."""
    role = role_of(user)
    if is_admin(user):
        return None
    if is_teknik(user):
        ids = db.scalars(
            select(ServiceSale.customer_id).where(_teknik_queue_clause(int(user["id"])))
        ).all()
        return {int(cid) for cid in ids if cid is not None}
    clauses = []
    if role == PARTNER and user.get("partner_id"):
        partner_id = int(user["partner_id"])
        name = _partner_name(db, partner_id)
        clauses.append(Customer.partner_id == partner_id)
        sale_filters = [ServiceSale.partner_id == partner_id]
        if name:
            sale_filters.append(ServiceSale.sales_channel == name)
        sale_ids = db.scalars(select(ServiceSale.customer_id).where(or_(*sale_filters))).all()
        ids = {int(cid) for cid in sale_ids if cid is not None}
        owned = db.scalars(select(Customer.id).where(Customer.partner_id == partner_id)).all()
        ids.update(int(cid) for cid in owned)
        return ids
    if role == ACC_MNGER and user.get("account_manager_id"):
        manager_id = int(user["account_manager_id"])
        name = _manager_name(db, manager_id)
        sale_filter = [ServiceSale.account_manager_id == manager_id]
        if name:
            sale_filter.append(ServiceSale.acc_mnger == name)
        sale_ids = db.scalars(select(ServiceSale.customer_id).where(or_(*sale_filter))).all()
        ids = {int(cid) for cid in sale_ids if cid is not None}
        owned = db.scalars(select(Customer.id).where(Customer.account_manager_id == manager_id)).all()
        ids.update(int(cid) for cid in owned)
        return ids
    return set()


def visible_service_ids(db: Session, user: dict[str, Any]) -> set[int] | None:
    role = role_of(user)
    if is_admin(user):
        return None
    if is_teknik(user):
        rows = db.scalars(
            select(ServiceSale.id).where(_teknik_queue_clause(int(user["id"])))
        ).all()
        return {int(sid) for sid in rows}
    if role == PARTNER and user.get("partner_id"):
        partner_id = int(user["partner_id"])
        name = _partner_name(db, partner_id)
        owned_customers = {
            int(cid)
            for cid in db.scalars(select(Customer.id).where(Customer.partner_id == partner_id)).all()
        }
        sale_filters = [ServiceSale.partner_id == partner_id]
        if name:
            sale_filters.append(ServiceSale.sales_channel == name)
        if owned_customers:
            sale_filters.append(ServiceSale.customer_id.in_(owned_customers))
        rows = db.scalars(select(ServiceSale.id).where(or_(*sale_filters))).all()
        return {int(sid) for sid in rows}
    customer_ids = visible_customer_ids(db, user) or set()
    if not customer_ids:
        return set()
    rows = db.scalars(select(ServiceSale.id).where(ServiceSale.customer_id.in_(customer_ids))).all()
    return {int(sid) for sid in rows}


def can_access_customer(db: Session, user: dict[str, Any], customer_id: int) -> bool:
    allowed = visible_customer_ids(db, user)
    return allowed is None or int(customer_id) in allowed


def can_access_service(db: Session, user: dict[str, Any], sale: ServiceSale | None) -> bool:
    if sale is None:
        return False
    allowed = visible_service_ids(db, user)
    return allowed is None or int(sale.id) in allowed


def assert_customer_access(db: Session, user: dict[str, Any], customer_id: int) -> None:
    if not can_access_customer(db, user, customer_id):
        raise HTTPException(status_code=403, detail="Bu müşteri kaydına erişim yok.")


def assert_service_access(db: Session, user: dict[str, Any], sale: ServiceSale | None) -> None:
    if sale is None:
        raise HTTPException(status_code=404, detail="Hizmet bulunamadı")
    if not can_access_service(db, user, sale):
        raise HTTPException(status_code=403, detail="Bu servis kaydına erişim yok.")


def _sale_status(sale: ServiceSale | None) -> str:
    return ((sale.status if sale is not None else "") or "").strip()


def can_mutate_service(user: dict[str, Any], sale: ServiceSale | None) -> bool:
    if sale is None:
        return False
    if is_admin(user):
        return True
    if is_teknik(user):
        return sale.teknik_user_id is not None and int(sale.teknik_user_id) == int(user["id"])
    return True


def can_edit_installation(user: dict[str, Any], sale: ServiceSale | None) -> bool:
    if sale is None:
        return False
    if is_admin(user):
        return True
    if is_teknik(user):
        return (
            _sale_status(sale) in KURULUM_STATUSES
            and sale.teknik_user_id is not None
            and int(sale.teknik_user_id) == int(user["id"])
        )
    return True


def assert_service_mutate(db: Session, user: dict[str, Any], sale: ServiceSale | None) -> None:
    assert_service_access(db, user, sale)
    if not can_mutate_service(user, sale):
        raise HTTPException(status_code=403, detail="Bu servisi yalnızca atanan teknisyen düzenleyebilir.")


def assert_service_edit(db: Session, user: dict[str, Any], sale: ServiceSale | None) -> None:
    assert_service_access(db, user, sale)
    if not can_edit_installation(user, sale):
        raise HTTPException(
            status_code=403,
            detail="Kurulum bilgilerini yalnızca atanan teknisyen kurulum aşamasında düzenleyebilir.",
        )


def can_claim_service(user: dict[str, Any], sale: ServiceSale | None) -> bool:
    if sale is None or not is_teknik(user):
        return False
    return _sale_status(sale) in KURULUM_STATUSES and sale.teknik_user_id is None


def _assignment_note(actor_name: str, previous_name: str, target_name: str) -> str:
    return f"{actor_name} · kurulum atama · Teknik Ekip: {previous_name} → {target_name}"


def _user_display_name(db: Session, user_id: int | None) -> str:
    if not user_id:
        return "Atanmamış"
    row = db.get(User, int(user_id))
    if row is None:
        return "Atanmamış"
    return (row.full_name or row.username or "").strip() or "Atanmamış"


def claim_kurulum_service(db: Session, user: dict[str, Any], service_id: int) -> ServiceSale:
    if not is_teknik(user):
        raise HTTPException(status_code=403, detail="Kurulum kaydını yalnızca teknik ekip üzerine alabilir.")
    sale = db.get(ServiceSale, int(service_id))
    if sale is None:
        raise HTTPException(status_code=404, detail="Hizmet bulunamadı")
    result = db.execute(
        update(ServiceSale)
        .where(
            ServiceSale.id == int(service_id),
            ServiceSale.status == "kurulum",
            ServiceSale.teknik_user_id.is_(None),
        )
        .values(teknik_user_id=int(user["id"]))
    )
    db.commit()
    if result.rowcount != 1:
        raise HTTPException(
            status_code=409,
            detail="Bu kurulum kaydı alınamadı. Kayıt başka bir teknisyene atanmış veya artık kuyrukta değil.",
        )
    db.refresh(sale)
    from system.services.service_sale_service import ServiceSaleService

    actor = actor_snapshot(user)
    actor_name = actor.get("actor_name") or actor.get("changed_by") or "teknik_ekip"
    target_name = actor_name
    ServiceSaleService(db).log_status_change(
        sale.id,
        old_status=sale.status,
        new_status=sale.status,
        note=_assignment_note(str(actor_name), "Atanmamış", str(target_name)),
        action_kind="claim",
        target_user_id=int(user["id"]),
        target_user_name=str(target_name),
        **{k: actor[k] for k in ("changed_by", "actor_user_id", "actor_name", "actor_role")},
    )
    return sale


def claim_handover_service(db: Session, user: dict[str, Any], service_id: int) -> ServiceSale:
    return claim_kurulum_service(db, user, service_id)


def assign_kurulum_service(
    db: Session,
    user: dict[str, Any],
    service_id: int,
    teknik_user_id: int,
) -> ServiceSale:
    if not can_assign_kurulum(user):
        raise HTTPException(status_code=403, detail="Kurulum ataması yalnızca yönetici veya hesap yöneticisi içindir.")
    sale = db.get(ServiceSale, int(service_id))
    if sale is None:
        raise HTTPException(status_code=404, detail="Hizmet bulunamadı")
    if not can_access_service(db, user, sale):
        raise HTTPException(status_code=403, detail="Bu servis kaydına erişim yok.")
    if _sale_status(sale) not in KURULUM_STATUSES:
        raise HTTPException(status_code=409, detail="Yalnızca kurulum durumundaki servisler atanabilir.")
    target = db.get(User, int(teknik_user_id))
    if target is None or not target.is_active:
        raise HTTPException(status_code=400, detail="Teknik ekip kullanıcısı bulunamadı.")
    target_role = db.get(UserRole, target.role_id) if target.role_id else None
    role_code = normalize_role(target_role.role_code) if target_role else ""
    if role_code != TEKNIK and int(target.role_id or 0) != 4:
        raise HTTPException(status_code=400, detail="Atama yalnızca teknik ekip kullanıcısına yapılabilir.")
    previous_id = sale.teknik_user_id
    previous_name = _user_display_name(db, previous_id)
    sale.teknik_user_id = int(target.id)
    db.commit()
    db.refresh(sale)
    actor = actor_snapshot(user)
    actor_name = actor.get("actor_name") or actor.get("changed_by") or "acc_mnger"
    target_name = (target.full_name or target.username or "").strip()
    action = "reassign" if previous_id else "assign"
    from system.services.service_sale_service import ServiceSaleService

    ServiceSaleService(db).log_status_change(
        sale.id,
        old_status=sale.status,
        new_status=sale.status,
        note=_assignment_note(str(actor_name), previous_name, target_name),
        action_kind=action,
        target_user_id=int(target.id),
        target_user_name=target_name,
        **{k: actor[k] for k in ("changed_by", "actor_user_id", "actor_name", "actor_role")},
    )
    return sale


def assign_handover_service(
    db: Session,
    user: dict[str, Any],
    service_id: int,
    teknik_user_id: int,
) -> ServiceSale:
    return assign_kurulum_service(db, user, service_id, teknik_user_id)


def actor_for_user(user: dict[str, Any]) -> str:
    role = role_of(user)
    if role == TEKNIK:
        return TEKNIK
    if role in COMMERCIAL_ROLES:
        return ACC_MNGER
    return "admin"


def assert_lifecycle_actor(user: dict[str, Any], expected_actor: str) -> None:
    if is_admin(user):
        return
    if actor_for_user(user) != expected_actor:
        raise HTTPException(status_code=403, detail="Bu adım sizin rolünüze ait değil.")


def load_user_record(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)
