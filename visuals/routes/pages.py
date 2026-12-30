from __future__ import annotations
from data.models.customer_document import CustomerDocument, REQUIRED_CUSTOMER_DOCS

import os
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from fastapi.responses import HTMLResponse, RedirectResponse, Response

import secrets
from fastapi.responses import JSONResponse


from data.config.db import get_db
from data.models.ip_block import IpBlock
from data.models.service_sale import ServiceSale, ServiceStatusLog
from data.repositories.iss_repo import IssRepository
from data.repositories.pop_repo import PopRepository
from system.domain.abone_flow import HIZMET_TIPLERI
from system.services.abone_service import AboneService
from system.services.customer_service import CustomerService
from system.services.service_sale_service import ServiceSaleService
from visuals.helpers import (
    STATUS_LOG_PAGE_SIZE,
    hotspot_paketleri,
    internet_hizleri,
    is_ready_status,
    money,
    remaining_days,
    sale_dict,
    short_status_note,
    sozlesme_sureleri,
)

COMPANY_NAME = os.getenv("COMPANY_NAME") or os.getenv("BTK_OPERATOR_NAME") or "CRM"

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["short_status_note"] = short_status_note


def _logo_version() -> int:
    logo_path = Path(__file__).resolve().parents[2] / "logo.png"
    try:
        return int(logo_path.stat().st_mtime)
    except OSError:
        return 0


templates.env.globals["logo_version"] = _logo_version
router = APIRouter()

MUSTERI_TIPLERI = [
    ("G-SAHIS", "Şahıs"),
    ("G-SIRKET", "Ofis / şahıs işletmesi"),
    ("T-SIRKET", "Kurumsal internet"),
    ("T-KAMU", "Kamu"),
]


def _customer_name_map(db: Session) -> dict[int, str]:
    return {c.id: c.otel_adi for c in CustomerService(db).list_customers(durum=None)}


def _customer_code_map(db: Session) -> dict[int, str]:
    return {
        c.id: (c.musteri_no or f"MST{c.id:03d}")
        for c in CustomerService(db).list_customers(durum=None)
    }


def _customer_public_map(db: Session) -> dict[int, str]:
    return {
        c.id: c.public_id
        for c in CustomerService(db).list_customers(durum=None)
        if c.public_id
    }


def _product_label(db: Session, sale: ServiceSale | dict | None) -> str:
    if sale is None:
        return ""
    getter = sale.get if isinstance(sale, dict) else lambda key, default=None: getattr(sale, key, default)
    product_id = getter("product_id")
    if product_id is not None:
        try:
            from data.models.product import Product

            product = db.get(Product, int(product_id))
        except Exception:
            product = None
        name = getattr(product, "product_name", None) if product is not None else None
        if name:
            return str(name)
    for key in ("servis_gosterim_adi", "paket_adi", "product_name", "internet_hiz", "l1_servis_adi"):
        value = getter(key)
        if value:
            return str(value)
    sale_id = getter("id")
    return f"Servis #{sale_id}" if sale_id is not None else ""


def _page_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Oturum gerekli")
    return user


def _forbidden(detail: str = "Bu kayda erişim yok.") -> HTMLResponse:
    return HTMLResponse(detail, status_code=403)


def _customer_page_url(customer) -> str:
    public_id = getattr(customer, "public_id", None)
    if public_id:
        return f"/customers/{public_id}"
    return "/customers"


def _resolve_customer_ref(db: Session, customer_ref: str):
    raw = (customer_ref or "").strip()
    if not raw or raw.isdigit():
        return None
    return CustomerService(db).get_by_public_id(raw)


def _require_customer_page(db: Session, request: Request, customer_ref: str):
    from system.auth.rbac import can_access_customer

    customer = _resolve_customer_ref(db, customer_ref)
    if customer is None:
        return None, HTMLResponse("Müşteri bulunamadı", status_code=404)
    if not can_access_customer(db, _page_user(request), customer.id):
        return None, _forbidden("Bu müşteri kaydına erişim yok.")
    return customer, None


def _bind_customer_ref(db: Session, request: Request, customer_ref: str):
    customer, error = _require_customer_page(db, request, customer_ref)
    if error:
        return None, None, error
    return customer.public_id or customer_ref, int(customer.id), None


def _teknik_users(db: Session) -> list[dict]:
    from system.services.user_service import UserService

    return [
        row
        for row in UserService(db).list_users()
        if row.get("role_code") == "teknik_ekip" and row.get("is_active")
    ]


def _kurulum_queue(rows: list[dict], user: dict | None) -> list[dict]:
    from system.auth.rbac import is_teknik

    if not is_teknik(user):
        return []
    items: list[dict] = []
    for customer in rows:
        services = list(customer.get("unassigned_services") or [])
        for loc in customer.get("locations") or []:
            services.extend(loc.get("services") or [])
        for srv in services:
            status = (srv.get("status") or srv.get("durum") or "").strip()
            if status == "kurulum" and srv.get("teknik_user_id") is None:
                items.append(
                    {
                        "id": srv.get("id"),
                        "customer_id": customer.get("id"),
                        "customer_name": customer.get("otel_adi"),
                        "product_name": srv.get("product_name")
                        or srv.get("servis_gosterim_adi")
                        or srv.get("paket_adi")
                        or srv.get("internet_hiz")
                        or srv.get("l1_servis_adi")
                        or f"Servis #{srv.get('id')}",
                        "lokasyon_adi": srv.get("lokasyon_adi"),
                    }
                )
    return items


def _all_sales(db: Session, user: dict | None = None) -> list[ServiceSale]:
    from system.auth.rbac import visible_service_ids

    stmt = (
        select(ServiceSale)
        .options(
            selectinload(ServiceSale.pop),
            selectinload(ServiceSale.location),
            selectinload(ServiceSale.b_location),
            selectinload(ServiceSale.customer),
        )
        .order_by(ServiceSale.id.desc())
    )
    rows = list(db.scalars(stmt).all())
    if user is None:
        return rows
    allowed = visible_service_ids(db, user)
    if allowed is None:
        return rows
    return [sale for sale in rows if sale.id in allowed]


def _assigned_ips_by_sale(db: Session) -> dict[int, list[dict]]:
    from system.services.master_data_service import MasterDataService

    grouped: dict[int, list[dict]] = {}
    for row in MasterDataService(db).list_ip_pool():
        sale_id = getattr(row, "service_sale_id", None)
        if sale_id is None:
            continue
        status = (row.status or "").strip() or "assigned"
        grouped.setdefault(int(sale_id), []).append(
            {
                "id": row.id,
                "address": row.address,
                "status": status,
                "label": "in-use" if status == "assigned" else status,
            }
        )
    return grouped


def _enrich_rows(
    sales: list[ServiceSale],
    names: dict[int, str],
    codes: dict[int, str] | None = None,
    assigned_ips: dict[int, list[dict]] | None = None,
) -> list[dict]:
    rows = []
    for s in sales:
        d = sale_dict(s)
        d["customer_name"] = names.get(s.customer_id, f"#{s.customer_id}")
        if not d.get("customer_public_id"):
            customer = getattr(s, "customer", None)
            d["customer_public_id"] = getattr(customer, "public_id", None)
        if codes is not None:
            d["musteri_no"] = codes.get(s.customer_id, f"MST{s.customer_id:03d}")
        if assigned_ips is not None:
            d["assigned_ips"] = assigned_ips.get(int(s.id), [])
        rows.append(d)
    return rows


def _is_offer(row: dict) -> bool:
    durum = (row.get("contract_durum") or row.get("status") or "").strip().casefold()
    return durum in {
        "tekliflendirildi",
        "teklif",
        "pending",
        "onay_bekliyor",
        "onay bekliyor",
    }


def _usd_try_rate() -> float:
    try:
        return float(os.getenv("USD_TRY_RATE", "40"))
    except ValueError:
        return 40.0


def _to_try(fiyat, para_birimi: str | None, rate: float) -> float:
    if fiyat is None:
        return 0.0
    amount = float(fiyat)
    cur = (para_birimi or "TL").strip().upper()
    if cur in {"USD", "$", "US$"}:
        return amount * rate
    return amount


def _fold_tr(value: str | None) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", (value or "").strip().casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(str.maketrans("ışğüöç", "isguoc"))
    return " ".join(text.replace("/", " ").replace("-", " ").replace("_", " ").split())


def _status_key(value: str | None) -> str:
    return _fold_tr(value).replace(" ", "_")


_ACTIVE_STATUS_KEYS = {"faturalama", "faturalanan", "aktif", "active", "tamamlandi", "onaylandi"}
_INSTALLING_STATUS_KEYS = {
    "kurulum",
    "kurulumda",
    "installation",
    "installing",
    "provisioning",
    "handover",
    "acc_mnger_onay",
}
_CLOSED_STATUS_KEYS = {"iptal", "deaktif", "cancelled", "canceled", "archived", "arsiv", "inactive"}
_PAID_INVOICE_KEYS = {"paid", "odendi", "tahsil_edildi", "collected", "tahsil"}
_CANCELLED_INVOICE_KEYS = {"cancelled", "canceled", "iptal", "iptal_edildi", "void"}


def _service_family(sale: ServiceSale) -> str | None:
    service_type = _fold_tr(getattr(sale, "service_type", None))
    l1_name = _fold_tr(getattr(sale, "l1_servis_adi", None))
    package_name = _fold_tr(getattr(sale, "paket_adi", None))
    blob = f"{service_type} {l1_name} {package_name}"
    if "hotspot" in blob:
        return "hotspot"
    if "internet" in l1_name or service_type == "internet" or "wifi" in l1_name or service_type == "wifi":
        return "internet"
    return None


def _is_closed_sale(sale: ServiceSale) -> bool:
    return _status_key(getattr(sale, "status", None)) in _CLOSED_STATUS_KEYS


def _pending_revenue_amount(sale: ServiceSale, rate: float) -> float:
    amount = _to_try(getattr(sale, "fiyat", None), getattr(sale, "para_birimi", None), rate)
    frequency = _fold_tr(getattr(sale, "billing_frequency", None))
    install_date = getattr(sale, "tahmini_kurulum_tarihi", None)
    if "tek" in frequency or install_date is None:
        return amount
    return _prorate_first_month_amount(amount, _parse_iso_date(install_date))


def _load_customer_and_service_documents(
    db: Session,
    customer_id: int,
    service_ids: list[int] | None = None,
) -> tuple[list[dict[str, object]], dict[int, list[dict[str, object]]]]:
    customer_docs: list[dict[str, object]] = []
    service_docs_by_id: dict[int, list[dict[str, object]]] = {
        int(sid): [] for sid in (service_ids or [])
    }

    from data.models.customer_document import CustomerDocument

    doc_stmt = select(CustomerDocument).order_by(CustomerDocument.id.desc())
    if customer_id:
        doc_stmt = doc_stmt.where(CustomerDocument.customer_id == customer_id)
    elif service_ids:
        doc_stmt = doc_stmt.where(CustomerDocument.service_sale_id.in_(service_ids))
    else:
        doc_stmt = doc_stmt.where(CustomerDocument.customer_id == customer_id)
    rows = db.execute(doc_stmt).scalars().all()
    for row in rows:
        doc_id = getattr(row, "id", None)
        doc_type = (getattr(row, "doc_type", None) or "").strip().lower()
        scope = (getattr(row, "scope", None) or "").strip().lower()
        svc_id = getattr(row, "service_sale_id", None)
        loc_id = getattr(row, "location_id", None)
        filename = (
            getattr(row, "original_filename", None)
            or getattr(row, "filename", None)
            or f"Doküman #{doc_id}"
        )
        if svc_id is not None:
            from system.services.document_upload import display_document_name, standardize_stored_document

            standardize_stored_document(db, row)
            filename = display_document_name(db, row)
        url = (
            getattr(row, "url", None)
            or getattr(row, "file_url", None)
            or (f"/documents/{doc_id}/file" if doc_id is not None else None)
        )
        item: dict[str, object] = {
            "id": doc_id,
            "customer_id": customer_id,
            "service_sale_id": svc_id,
            "location_id": loc_id,
            "scope": scope or ("service" if svc_id else "customer"),
            "doc_type": doc_type,
            "filename": filename,
            "original_filename": filename,
            "url": url,
            "created_at": getattr(row, "uploaded_at", None) or getattr(row, "created_at", None),
        }
        if svc_id is not None or scope == "service":
            if svc_id is not None:
                service_docs_by_id.setdefault(int(svc_id), []).append(item)
        else:
            customer_docs.append(item)

    return customer_docs, service_docs_by_id

def _build_customer_service_tree(
    db: Session,
    q: str | None = None,
    durum: str | None = None,
    user: dict | None = None,
) -> list[dict]:
    from data.models.service_sale import ServiceLocation
    from system.auth.rbac import visible_customer_ids

    raw = CustomerService(db).list_customers(q=q, durum=None)
    if user is not None:
        allowed_customers = visible_customer_ids(db, user)
        if allowed_customers is not None:
            raw = [c for c in raw if c.id in allowed_customers]
    all_sales = list(_all_sales(db, user))
    all_service_ids = [
        int(getattr(s, "id"))
        for s in all_sales
        if getattr(s, "id", None) is not None
    ]
    _, service_docs_by_service_id = _load_customer_and_service_documents(
        db=db,
        customer_id=0,
        service_ids=all_service_ids,
    )

    def _attach_service_docs(d: dict, sid: int) -> dict:
        s_docs = service_docs_by_service_id.get(sid, [])
        contract_doc = next(
            (doc for doc in s_docs if doc.get("doc_type") in {"servis_sozlesmesi", "sozlesme", "msa"}),
            None,
        )
        order_form_doc = next(
            (doc for doc in s_docs if doc.get("doc_type") == "siparis_formu"),
            None,
        )
        d["documents"] = s_docs
        d["contract_doc"] = contract_doc
        d["order_form_doc"] = order_form_doc
        d["contract_url"] = contract_doc.get("url") if contract_doc else None
        d["order_form_url"] = order_form_doc.get("url") if order_form_doc else None
        d["detail_url"] = f"/services/{sid}"
        return d

    assigned_ips = _assigned_ips_by_sale(db)
    sales_by_customer: dict[int, list[dict]] = {}
    for s in all_sales:
        d = sale_dict(s)
        d["assigned_ips"] = assigned_ips.get(int(s.id), [])
        d["product_name"] = _product_label(db, s)
        if user is not None:
            from system.auth.rbac import can_view_commercial, redact_commercial_fields

            if not can_view_commercial(user):
                redact_commercial_fields(d)
        sid = int(d.get("id") or s.id)
        d["id"] = sid
        loc_id = d.get("location_id")
        if loc_id is None:
            loc_id = getattr(s, "location_id", None)
        d["location_id"] = int(loc_id) if loc_id is not None else None
        rel_id = d.get("related_service_id")
        if rel_id is None:
            rel_id = getattr(s, "related_service_id", None)
        d["related_service_id"] = int(rel_id) if rel_id is not None else None
        d["has_related_r"] = bool(
            d.get("is_related_service") or getattr(s, "is_related_service", False)
        )
        _attach_service_docs(d, sid)
        sales_by_customer.setdefault(s.customer_id, []).append(d)

    all_service_locs = list(
        db.scalars(select(ServiceLocation).order_by(ServiceLocation.id.asc())).all()
    )
    service_locs_by_customer: dict[int, list[ServiceLocation]] = {}
    for sl in all_service_locs:
        service_locs_by_customer.setdefault(sl.customer_id, []).append(sl)

    def _apply_related_flags(loc_services: list[dict]) -> None:
        loc_service_ids = {int(s["id"]) for s in loc_services if s.get("id") is not None}
        related_ids: set[int] = set()
        for s in loc_services:
            sid = int(s["id"])
            rel_id = s.get("related_service_id")
            if rel_id is not None and rel_id in loc_service_ids:
                related_ids.add(sid)
                related_ids.add(rel_id)
            elif s.get("has_related_r"):
                related_ids.add(sid)
        for s in loc_services:
            s["has_related_r"] = int(s["id"]) in related_ids

    rows = []
    for c in raw:
        if durum and (c.durum or "") != durum:
            continue
        if not durum and (c.durum or "").casefold() in {"arsiv", "archived"}:
            continue

        c_services = sorted(
            sales_by_customer.get(c.id, []),
            key=lambda x: int(x.get("id") or 0),
            reverse=True,
        )
        locations: list[dict] = []
        service_loc_map: dict[int, dict] = {}
        seen_labels: set[str] = set()

        # 1) Primary locations from service_locations (matches service_sales.location_id)
        for sl in service_locs_by_customer.get(c.id, []):
            lid = int(sl.id)
            label = sl.lokasyon_adi or f"Lokasyon #{lid}"
            entry = {
                "id": lid,
                "label": label,
                "lokasyon_kodu": sl.lokasyon_kodu,
                "adres_kodu": sl.lokasyon_kodu,
                "il": sl.il,
                "ilce": sl.ilce,
                "otel_adres": sl.acik_adres,
                "services": [],
            }
            locations.append(entry)
            service_loc_map[lid] = entry
            seen_labels.add(label.strip().casefold())

        # 2) Sync any customer_addresses not yet in service_locations so they share ServiceLocation.id
        for addr in (c.addresses or []):
            label = (addr.label or f"Adres #{addr.id}").strip()
            if label.casefold() in seen_labels:
                continue
            sl = CustomerService(db)._ensure_service_location_for_address(c.id, addr)
            lid = int(sl.id)
            if lid in service_loc_map:
                continue
            entry = {
                "id": lid,
                "label": sl.lokasyon_adi or label,
                "lokasyon_kodu": sl.lokasyon_kodu,
                "adres_kodu": sl.lokasyon_kodu,
                "il": sl.il or addr.il,
                "ilce": sl.ilce or addr.ilce,
                "otel_adres": sl.acik_adres or addr.otel_adres,
                "services": [],
            }
            locations.append(entry)
            service_loc_map[lid] = entry
            seen_labels.add(label.casefold())

        unassigned_services: list[dict] = []
        for srv in c_services:
            lid = srv.get("location_id")
            if lid is not None and int(lid) in service_loc_map:
                service_loc_map[int(lid)]["services"].append(srv)
            else:
                unassigned_services.append(srv)

        for loc_entry in locations:
            _apply_related_flags(loc_entry["services"])

        rows.append(
            {
                "id": c.id,
                "public_id": c.public_id,
                "otel_adi": c.otel_adi,
                "firma_unvan": c.firma_unvan,
                "musteri_no": c.musteri_no,
                "irtibat_yetkili_telefon": c.irtibat_yetkili_telefon,
                "irtibat_yetkili_email": c.irtibat_yetkili_email,
                "durum": c.durum,
                "is_ready": is_ready_status(c.durum),
                "locations": locations,
                "services": c_services,
                "unassigned_services": unassigned_services,
            }
        )
    return rows

def _notify_service_status_change(
    db: Session,
    sale: object,
    old_status: str | None,
    new_status: str,
    is_new: bool = False,
) -> None:
    try:
        from system.services.notification_service import NotificationService  # type: ignore[import-not-found]

        notifier = NotificationService(db)
        for fn_name in ("send_service_status_email", "notify_service_status_change", "send_status_email"):
            fn = getattr(notifier, fn_name, None)
            if callable(fn):
                fn(sale=sale, old_status=old_status, new_status=new_status, is_new=is_new)
                return
    except Exception:
        pass

def _apply_service_update(
    svc_sales: ServiceSaleService,
    db: Session,
    sale: object,
    payload: dict[str, object],
):
    service_id = getattr(sale, "id")
    normalized_payload = dict(payload)
    normalized_payload.pop("tahmini_kurulum_tarihi", None)
    normalized_payload.pop("sozlesme_bitis_tarihi", None)
    normalized_payload.pop("end_date", None)

    for method_name in ("update_service", "update"):
        fn = getattr(svc_sales, method_name, None)
        if callable(fn):
            try:
                return fn(service_id, normalized_payload)
            except TypeError:
                return fn(sale, normalized_payload)

    for k, v in normalized_payload.items():
        if hasattr(sale, k):
            setattr(sale, k, v)
    db.flush()
    return sale

def _get_service_sale_or_none(svc_sales: ServiceSaleService, db: Session, service_id: int):
    for method_name in ("get", "get_by_id", "get_service"):
        fn = getattr(svc_sales, method_name, None)
        if callable(fn):
            try:
                obj = fn(service_id)
                if obj is not None:
                    return obj
            except Exception:
                pass
    try:
        from data.models.service_sale import ServiceSale  # type: ignore[import-not-found]

        return db.execute(select(ServiceSale).where(ServiceSale.id == service_id)).scalar_one_or_none()
    except Exception:
        return None

    
def _dashboard_home(db: Session, user: dict | None = None) -> tuple[dict, list[dict], list[dict]]:
    from system.auth.rbac import visible_customer_ids

    names = _customer_name_map(db)
    codes = _customer_code_map(db)
    customers = [
        c
        for c in CustomerService(db).list_customers(durum=None)
        if (c.durum or "").casefold() not in {"arsiv", "archived"}
    ]
    if user is not None:
        allowed_customers = visible_customer_ids(db, user)
        if allowed_customers is not None:
            customers = [c for c in customers if c.id in allowed_customers]
    sales = [s for s in _all_sales(db, user) if (s.status or "active") not in {"cancelled", "archived"}]
    rows = _enrich_rows(sales, names, codes)
    rate = _usd_try_rate()

    by_type: dict[str, dict] = {}
    for s in sales:
        t = s.service_type or "other"
        bucket = by_type.setdefault(t, {"count": 0, "revenue": 0.0})
        bucket["count"] += 1
        bucket["revenue"] += _to_try(s.fiyat, s.para_birimi, rate)

    internet = [s for s in sales if s.service_type == "internet"]
    hotspot = [s for s in sales if s.service_type == "hotspot"]
    total_revenue = sum(b["revenue"] for b in by_type.values())

    service_breakdown = [
        {
            "type": t,
            "count": b["count"],
            "revenue_label": money(b["revenue"], "₺"),
        }
        for t, b in sorted(by_type.items())
    ]

    urgent = [
        r
        for r in rows
        if r["days_left"] is not None and 0 <= r["days_left"] < 60 and not _is_offer(r)
    ]
    urgent.sort(key=lambda r: (r["days_left"] is None, r["days_left"]))

    offers = [r for r in rows if _is_offer(r)]
    offers.sort(key=lambda r: r.get("id") or 0, reverse=True)

    stats = {
        "customer_count": len(customers),
        "internet_count": len(internet),
        "hotspot_count": len(hotspot),
        "total_revenue_label": money(total_revenue, "₺"),
        "service_breakdown": service_breakdown,
        "company_name": COMPANY_NAME,
    }
    return stats, urgent[:40], offers[:40]


@router.get("/catalog", response_class=HTMLResponse)  # (or whatever your exact path is, e.g., /finance/products)
def catalog_page(request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import can_manage_catalog
    from system.services.finance_service import FinanceService

    user = _page_user(request)
    try:
        saved_prices = FinanceService(db).get_catalog_prices()
    except Exception:
        saved_prices = {}

    return templates.TemplateResponse(
        request,
        "finance/products.html",
        {
            "request": request,
            "prices": saved_prices,
            "catalog_readonly": not can_manage_catalog(user),
            "title": "Ürün ve Fiyat Kataloğu"
        }
    )

from io import BytesIO
from fastapi.responses import StreamingResponse


def _collect_home_kpis(db: Session, user: dict | None = None) -> dict[str, object]:
    """KPI numbers from live customer, service, and invoice rows."""
    from system.auth.rbac import TEKNIK, role_of, visible_customer_ids

    try:
        customers = [
            c
            for c in CustomerService(db).list_customers(durum=None)
            if _fold_tr(getattr(c, "durum", None)) not in {"arsiv", "archived"}
        ]
        if user is not None:
            allowed_customers = visible_customer_ids(db, user)
            if allowed_customers is not None:
                customers = [c for c in customers if c.id in allowed_customers]
        sales = [s for s in _all_sales(db, user) if not _is_closed_sale(s)]
        rate = _usd_try_rate()
        active_sales = [s for s in sales if _status_key(s.status) in _ACTIVE_STATUS_KEYS]
        installing_sales = [s for s in sales if _status_key(s.status) in _INSTALLING_STATUS_KEYS]
        pending_sales = [s for s in sales if _status_key(s.status) not in _ACTIVE_STATUS_KEYS]
        active_customer_ids = {s.customer_id for s in active_sales if s.customer_id is not None}
        hide_money = user is not None and role_of(user) == TEKNIK
        active_revenue = 0.0 if hide_money else round(sum(_to_try(s.fiyat, s.para_birimi, rate) for s in active_sales), 2)
        pending_revenue = 0.0 if hide_money else round(sum(_pending_revenue_amount(s, rate) for s in pending_sales), 2)
        try:
            overdue_receivables, overdue_invoices_count = _get_overdue_receivables_parasut(db)
            overdue_note = (
                f"{overdue_invoices_count} vadesi geçmiş fatura"
                if overdue_invoices_count
                else "Vadesi geçmiş fatura yok"
            )
        except Exception:
            overdue_receivables, overdue_invoices_count = 0.0, 0
            overdue_note = "Fatura kaydı okunamadı"
        return {
            "customer_count": len(customers),
            "registered_customers_count": sum(1 for c in customers if c.id not in active_customer_ids),
            "active_customers_count": len(active_customer_ids),
            "active_services_count": len(active_sales),
            "installing_services_count": len(installing_sales),
            "internet_count": sum(1 for s in sales if _service_family(s) == "internet"),
            "hotspot_count": sum(1 for s in sales if _service_family(s) == "hotspot"),
            "active_revenue": active_revenue,
            "pending_revenue": pending_revenue,
            "overdue_receivables": overdue_receivables,
            "overdue_invoices_count": overdue_invoices_count,
            "overdue_note": overdue_note,
        }
    except Exception:
        return {
            "customer_count": 0,
            "registered_customers_count": 0,
            "active_customers_count": 0,
            "active_services_count": 0,
            "installing_services_count": 0,
            "internet_count": 0,
            "hotspot_count": 0,
            "active_revenue": 0.0,
            "pending_revenue": 0.0,
            "overdue_receivables": 0.0,
            "overdue_invoices_count": 0,
            "overdue_note": "Fatura kaydı okunamadı",
        }


def _apply_home_kpis(stats: dict, kpis: dict[str, object]) -> None:
    stats["customer_count"] = kpis["customer_count"]
    stats["active_customer_count"] = kpis["active_customers_count"]
    stats["registered_customer_count"] = kpis["registered_customers_count"]
    stats["active_service_count"] = kpis["active_services_count"]
    stats["installing_service_count"] = kpis["installing_services_count"]
    stats["internet_count"] = kpis["internet_count"]
    stats["hotspot_count"] = kpis["hotspot_count"]
    stats["active_revenue_label"] = money(kpis["active_revenue"], "₺")
    stats["pending_revenue_label"] = money(kpis["pending_revenue"], "₺")
    stats["overdue_receivables_label"] = money(kpis["overdue_receivables"], "₺")
    stats["overdue_receivables_note"] = kpis["overdue_note"]


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    user = _page_user(request)
    try:
        stats, urgent, offers = _dashboard_home(db, user)
        names = _customer_name_map(db)
        codes = _customer_code_map(db)
        enriched_sales = _enrich_rows(
            [s for s in _all_sales(db, user) if not _is_closed_sale(s)],
            names,
            codes,
        )
    except Exception:
        stats = {
            "customer_count": 0,
            "internet_count": 0,
            "hotspot_count": 0,
            "total_revenue_label": "—",
            "service_breakdown": [],
            "company_name": COMPANY_NAME,
        }
        urgent, offers, enriched_sales = [], [], []

    kpis = _collect_home_kpis(db, user)
    _apply_home_kpis(stats, kpis)

    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "title": "CRM",
            "stats": stats,
            "urgent": urgent,
            "offers": offers,
            "company_name": stats.get("company_name") or COMPANY_NAME,
            "registered_customers_count": kpis["registered_customers_count"],
            "active_customers_count": kpis["active_customers_count"],
            "active_services_count": kpis["active_services_count"],
            "installing_services_count": kpis["installing_services_count"],
            "active_revenue": kpis["active_revenue"],
            "pending_revenue": kpis["pending_revenue"],
            "overdue_receivables": kpis["overdue_receivables"],
            "overdue_invoices_count": kpis["overdue_invoices_count"],
            "sales_rows": enriched_sales,
        },
    )


_EXPORT_HEADERS = [
    "Müşteri Kodu",
    "Müşteri Adı",
    "Lokasyon Kodu",
    "Servis Tipi",
    "Paket / Hız",
    "Durum",
    "Fiyat",
    "Para Birimi",
    "Tahmini Kurulum Tarihi",
    "Sözleşme Başlangıç",
    "Sözleşme Bitiş",
    "Tedarikçi No",
    "IP",
    "Sağlayıcı",
    "Hesap Yöneticisi",
    "Partner",
]


def _format_customer_code(customer: object | None) -> str:
    raw = (getattr(customer, "musteri_no", None) or "").strip()
    if raw:
        return raw
    customer_id = getattr(customer, "id", None)
    if customer_id:
        return f"IF{int(customer_id):04d}"
    return ""


def _iso_cell(value: object) -> str:
    if value is None or value == "":
        return ""
    if hasattr(value, "isoformat"):
        return str(value.isoformat())[:10]
    return str(value)[:10]


def _export_line(customer: object | None, sale: ServiceSale | None, status_labels: dict[str, str]) -> list:
    code = _format_customer_code(customer)
    name = getattr(customer, "otel_adi", "") if customer is not None else ""
    if sale is None:
        return [code, name, "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
    price = "" if sale.fiyat is None else float(sale.fiyat)
    return [
        code,
        name,
        getattr(sale, "lokasyon_kodu", None) or "",
        sale.l1_servis_adi or sale.service_type or "",
        sale.paket_adi or sale.internet_hiz or sale.servis_gosterim_adi or "",
        status_labels.get(sale.status or "", sale.status or ""),
        price,
        sale.para_birimi or "TL",
        _iso_cell(sale.tahmini_kurulum_tarihi),
        _iso_cell(sale.sozlesme_baslangic_tarihi),
        _iso_cell(sale.sozlesme_bitis_tarihi),
        sale.tedarikci_devre_no or "",
        sale.assigned_ip or "",
        sale.provider_code or "",
        sale.acc_mnger or "",
        sale.sales_channel or "",
    ]


def _crm_export_rows(
    db: Session,
    include_customers_without_services: bool,
    user: dict | None = None,
) -> list[list]:
    from data.models.service_sale import SERVICE_STATUSES
    from system.auth.rbac import TEKNIK, role_of, visible_customer_ids

    status_labels = {key: label for key, label in SERVICE_STATUSES}
    customers = CustomerService(db).list_customers(durum=None)
    if user is not None:
        allowed_customers = visible_customer_ids(db, user)
        if allowed_customers is not None:
            customers = [c for c in customers if c.id in allowed_customers]
    by_id = {c.id: c for c in customers}
    seen_customer_ids: set[int] = set()
    rows: list[list] = []
    hide_money = user is not None and role_of(user) == TEKNIK
    for sale in _all_sales(db, user):
        customer = sale.customer or by_id.get(sale.customer_id)
        if sale.customer_id is not None:
            seen_customer_ids.add(int(sale.customer_id))
        line = _export_line(customer, sale, status_labels)
        if hide_money:
            line[6] = ""
            line[7] = ""
        rows.append(line)
    if include_customers_without_services:
        for customer in customers:
            if customer.id in seen_customer_ids:
                continue
            if _fold_tr(getattr(customer, "durum", None)) in {"arsiv", "archived"}:
                continue
            rows.append(_export_line(customer, None, status_labels))
    return rows


def _xlsx_response(
    db: Session,
    *,
    include_customers_without_services: bool,
    filename: str,
    user: dict | None = None,
):
    try:
        import openpyxl
    except ImportError:
        return HTMLResponse("openpyxl yüklü değil (pip install openpyxl)", status_code=500)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Müşteriler" if include_customers_without_services else "Servisler"
    ws.append(_EXPORT_HEADERS)
    for line in _crm_export_rows(db, include_customers_without_services, user):
        ws.append(line)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/customers/export")
def customers_excel_export(request: Request, db: Session = Depends(get_db)):
    return _xlsx_response(
        db,
        include_customers_without_services=True,
        filename=f"musteriler_{date.today().isoformat()}.xlsx",
        user=_page_user(request),
    )


@router.get("/servisler/export")
def services_excel_export(request: Request, db: Session = Depends(get_db)):
    return _xlsx_response(
        db,
        include_customers_without_services=False,
        filename=f"servisler_{date.today().isoformat()}.xlsx",
        user=_page_user(request),
    )


@router.get("/export/excel")
@router.get("/dashboard/export")
def dashboard_excel_export():
    return RedirectResponse("/servisler/export", status_code=307)

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if getattr(request.state, "user", None):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request,
        "auth/login.html",
        {
            "title": "Giriş",
            "error": None,
            "notice": None,
            "next_url": request.query_params.get("next") or "/",
        },
    )


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(""),
    username: str = Form(""),
    password: str = Form(...),
    next: str = Form("/"),
    db: Session = Depends(get_db),
):
    from system.auth.guards import COOKIE_NAME
    from system.services.auth_service import AuthService

    identity = (email or username).strip()
    try:
        result = AuthService(db).login(identity, password)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"title": "Giriş", "error": str(exc), "next_url": next or "/", "notice": None},
            status_code=401,
        )
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(COOKIE_NAME, result["token"], httponly=True, samesite="lax", path="/")
    return response


@router.get("/logout")
def logout():
    from system.auth.guards import COOKIE_NAME

    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(
        request,
        "auth/register.html",
        {"title": "Kayıt", "error": None, "notice": None},
    )


@router.post("/register")
def register_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.services.user_service import UserService

    users = UserService(db)
    users.ensure_schema()
    try:
        users.register_pending(email=email, password=password, full_name=full_name)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"title": "Kayıt", "error": str(exc), "notice": None},
            status_code=400,
        )
    return templates.TemplateResponse(
        request,
        "auth/register.html",
        {
            "title": "Kayıt",
            "error": None,
            "notice": "Kayıt alındı. Yönetici onayından sonra giriş yapabilirsiniz.",
        },
    )


@router.get("/customers", response_class=HTMLResponse)
def customers_list(
    request: Request,
    q: str | None = None,
    durum: str | None = None,
    export: str | None = None,
    db: Session = Depends(get_db),
):
    user = _page_user(request)
    if export:
        return _xlsx_response(
            db,
            include_customers_without_services=True,
            filename=f"musteriler_{date.today().isoformat()}.xlsx",
            user=user,
        )
    rows = _build_customer_service_tree(db, q=q, durum=durum, user=user)

    return templates.TemplateResponse(
        request,
        "customers/list.html",
        {
            "customers": rows,
            "kurulum_queue": _kurulum_queue(rows, user),
            "q": q or "",
            "total_count": len(rows),
            "title": "Müşteri & Servisler",
        },
    )

@router.get("/servisler", response_class=HTMLResponse)
def servisler_list(
    request: Request,
    q: str | None = None,
    type: str | None = None,
    urgent: int = 0,
    export: str | None = None,
    customer_id: str | None = None,
    db: Session = Depends(get_db),
):
    user = _page_user(request)
    if export:
        return _xlsx_response(
            db,
            include_customers_without_services=False,
            filename=f"servisler_{date.today().isoformat()}.xlsx",
            user=user,
        )
    rows = _build_customer_service_tree(db, q=q, user=user)
    if type or urgent:
        for cust in rows:
            for loc in cust["locations"]:
                filtered = loc["services"]
                if type:
                    filtered = [s for s in filtered if s.get("service_type") == type]
                if urgent:
                    filtered = [
                        s for s in filtered if s.get("days_left") is not None and s["days_left"] < 60
                    ]
                loc["services"] = filtered
            unassigned = cust["unassigned_services"]
            if type:
                unassigned = [s for s in unassigned if s.get("service_type") == type]
            if urgent:
                unassigned = [
                    s for s in unassigned if s.get("days_left") is not None and s["days_left"] < 60
                ]
            cust["unassigned_services"] = unassigned

    return templates.TemplateResponse(
        request,
        "customers/list.html",
        {
            "customers": rows,
            "kurulum_queue": _kurulum_queue(rows, user),
            "q": q or "",
            "total_count": len(rows),
            "title": "Müşteri & Servisler",
            "focus_customer_id": customer_id,
        },
    )

@router.get("/servisler/new", response_class=HTMLResponse)
def servis_new_form(
    request: Request,
    customer_id: str | None = None,
    location_id: int | None = None,
    db: Session = Depends(get_db),
):
    from data.models.customer_address import CustomerAddress
    from data.models.service_sale import COMMITMENT_OPTIONS, SERVICE_STATUSES
    from system.auth.rbac import TEKNIK, can_access_customer, role_of
    from system.services.finance_service import FinanceService

    user = _page_user(request)
    if role_of(user) == TEKNIK:
        return _forbidden("Servis oluşturma bu rol için kapalı.")
    if customer_id:
        resolved = _resolve_customer_ref(db, customer_id)
        if resolved is None:
            return HTMLResponse("Müşteri bulunamadı", status_code=404)
        if not can_access_customer(db, user, resolved.id):
            return _forbidden("Bu müşteri kaydına erişim yok.")
        customer_id = resolved.id
    svc_sales = ServiceSaleService(db)
    try:
        fin = FinanceService(db)
        products = fin.list_products() or []
        raw_prices = fin.get_catalog_prices() or {}
        saved_prices = {
            str(k): (float(v) if v is not None else None)
            for k, v in raw_prices.items()
        }
        if not products and saved_prices:
            products = [
                {
                    "id": code,
                    "code": code,
                    "name": code.replace("_", " ").title(),
                    "price": price,
                }
                for code, price in saved_prices.items()
            ]
    except Exception:
        db.rollback()
        products = []
        saved_prices = {}

    pops = PopRepository(db).list(only_active=True)
    customers = CustomerService(db).list_customers()
    effective_customer_id = customer_id or (customers[0].id if customers else None)
    locations = _load_customer_locations(db, svc_sales, effective_customer_id)

    effective_location_id = location_id
    if effective_location_id is None and locations:
        first_loc = locations[0]
        effective_location_id = (
            first_loc.get("id") if isinstance(first_loc, dict) else getattr(first_loc, "id", None)
        )

    customer_locations: list[dict[str, object]] = []
    seen_loc_keys: set[tuple[str, str]] = set()

    def _loc_field(item: object, *names: str) -> object:
        if isinstance(item, dict):
            for n in names:
                if n in item and item[n] is not None:
                    return item[n]
            return None
        for n in names:
            val = getattr(item, n, None)
            if val is not None:
                return val
        return None

    for loc in locations:
        loc_id = _loc_field(loc, "id")
        code = str(_loc_field(loc, "lokasyon_kodu", "adres_kodu") or "").strip()
        name = str(_loc_field(loc, "lokasyon_adi", "label", "name") or "").strip()
        il = str(_loc_field(loc, "il") or "").strip()
        ilce = str(_loc_field(loc, "ilce") or "").strip()
        adres = str(_loc_field(loc, "acik_adres", "otel_adres", "address") or "").strip()
        dedup_key = (code.upper(), name.lower())
        if dedup_key in seen_loc_keys and not loc_id:
            continue
        seen_loc_keys.add(dedup_key)
        parts = [p for p in (code, name or adres, "/".join(x for x in (ilce, il) if x)) if p]
        customer_locations.append(
            {
                "id": loc_id,
                "lokasyon_kodu": code or None,
                "lokasyon_adi": name or adres or (f"Lokasyon #{loc_id}" if loc_id else "Lokasyon"),
                "il": il or None,
                "ilce": ilce or None,
                "acik_adres": adres or None,
                "label": " — ".join(parts) if parts else f"Lokasyon #{loc_id}",
            }
        )

    if effective_customer_id is not None:
        addresses = (
            db.execute(
                select(CustomerAddress)
                .where(CustomerAddress.customer_id == effective_customer_id)
                .order_by(CustomerAddress.id.asc())
            )
            .scalars()
            .all()
        )
        for addr in addresses:
            code = str(
                getattr(addr, "lokasyon_kodu", None) or getattr(addr, "adres_kodu", None) or ""
            ).strip()
            name = str(getattr(addr, "label", None) or f"Adres #{addr.id}").strip()
            il = str(getattr(addr, "il", None) or "").strip()
            ilce = str(getattr(addr, "ilce", None) or "").strip()
            adres = str(getattr(addr, "otel_adres", None) or "").strip()
            dedup_key = (code.upper(), name.lower())
            if dedup_key in seen_loc_keys:
                continue
            seen_loc_keys.add(dedup_key)
            parts = [p for p in (code, name or adres, "/".join(x for x in (ilce, il) if x)) if p]
            customer_locations.append(
                {
                    "id": addr.id,
                    "lokasyon_kodu": code or None,
                    "lokasyon_adi": name or adres or f"Adres #{addr.id}",
                    "il": il or None,
                    "ilce": ilce or None,
                    "acik_adres": adres or None,
                    "label": " — ".join(parts) if parts else f"Adres #{addr.id}",
                }
            )

    customer_services = (
        svc_sales.list_for_customer(effective_customer_id)
        if effective_customer_id is not None
        else []
    )
    if effective_location_id is not None:
        existing_location_services = [
            svc
            for svc in customer_services
            if getattr(svc, "location_id", None) == effective_location_id
        ]
    else:
        existing_location_services = list(customer_services)

    return templates.TemplateResponse(
        request,
        "services/form.html",
        {
            "customers": customers,
            "locations": locations,
            "customer_locations": customer_locations,
            "existing_location_services": existing_location_services,
            "pops": pops,
            "products": products,
            "prices": saved_prices,
            **_master_form_context(db),
            "statuses": SERVICE_STATUSES,
            "commitments": COMMITMENT_OPTIONS,
            "selected_customer_id": effective_customer_id,
            "selected_location_id": effective_location_id,
            "today": date.today().isoformat(),
            "error": None,
            "draft_id": "",
            "staged_files": {},
            "title": "Yeni Servis",
        },
    )

from fastapi.responses import FileResponse

@router.get("/documents/{doc_id}/file")
def download_customer_document(doc_id: int, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import can_access_customer, can_access_service

    user = _page_user(request)
    doc = db.get(CustomerDocument, doc_id)
    if not doc:
        return HTMLResponse("Belge bulunamadı", status_code=404)
    if doc.service_sale_id:
        sale = db.get(ServiceSale, doc.service_sale_id)
        if not can_access_service(db, user, sale):
            return _forbidden("Bu belgeye erişim yok.")
    elif not can_access_customer(db, user, doc.customer_id):
        return _forbidden("Bu belgeye erişim yok.")
    from system.services.document_upload import display_document_name, standardize_stored_document

    if doc.service_sale_id is not None:
        standardize_stored_document(db, doc)
    path = Path(doc.stored_path)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    if not path.exists():
        return HTMLResponse("Dosya diskte bulunamadı", status_code=404)
    download_name = (
        display_document_name(db, doc)
        if doc.service_sale_id is not None
        else (doc.original_filename or path.name)
    )
    return FileResponse(
        path=path,
        filename=download_name,
        media_type=doc.content_type or "application/octet-stream",
    )

    
@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)

from fastapi import Depends, File, Form, Request, UploadFile
from system.domain.customer_identity import DuplicateCustomerNameError
from system.services.document_upload import save_uploaded_document
from system.services.draft_upload import (
    clear_draft,
    ensure_draft_id,
    load_staged_files,
    merge_uploads,
    stage_files,
    staged_as_upload,
    staged_filenames,
)


async def _read_upload_item(upload: UploadFile | None) -> dict | None:
    if upload is None or not (upload.filename or "").strip():
        return None
    content = await upload.read()
    if not content:
        return None
    return {
        "filename": upload.filename,
        "content": content,
        "content_type": upload.content_type,
    }

@router.post("/servisler/new")
async def servis_create(
    request: Request,
    customer_id: str = Form(...),
    product_id: str = Form(""),
    location_id: str = Form(""),
    lokasyon_adi: str = Form(""),
    lokasyon_il: str = Form(""),
    lokasyon_ilce: str = Form(""),
    lokasyon_adres: str = Form(""),
    b_location_id: str = Form(""),
    b_lokasyon_adi: str = Form(""),
    b_lokasyon_il: str = Form(""),
    b_lokasyon_ilce: str = Form(""),
    b_lokasyon_adres: str = Form(""),
    b_ucu: str = Form(""),
    is_related: str = Form(""),
    related_service_id: str = Form(""),
    l1_servis_adi: str = Form(""),
    service_type: str = Form("internet"),
    billing_frequency: str = Form(""),
    a_ucu: str = Form(""),
    servis_gosterim_adi: str = Form(""),
    taahhut_suresi: str = Form("taahhutsuz"),
    internet_hiz: str = Form(""),
    product_name: str = Form(""),
    unit_price: str = Form(...),
    quantity: str = Form("1"),
    start_date: str = Form(""),
    draft_id: str = Form(""),
    durum: str = Form("teklif"),
    acc_mnger: str = Form(""),
    sales_channel: str = Form(""),
    provider_code: str = Form(""),
    equipment_ownership: str = Form(""),
    pop_id: str = Form(""),
    switch_name: str = Form(""),
    vlan_id: str = Form(""),
    port_id: str = Form(""),
    assigned_ip: str = Form(""),
    ip_source: str = Form(""),
    ip_pool_id: str = Form(""),
    tedarikci_devre_no: str = Form(""),
    p2p_circuit_type: str = Form(""),
    radius_username: str = Form(""),
    hat_no: str = Form(""),
    siparis_formu: UploadFile | None = File(None),
    servis_sozlesmesi: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    from data.models.customer_address import CustomerAddress
    from data.models.service_sale import COMMITMENT_OPTIONS, SERVICE_STATUSES, ServiceSale
    from system.domain.service_hierarchy import normalize_service_type
    from system.services.finance_service import FinanceService

    from system.auth.rbac import TEKNIK, can_access_customer, role_of
    from system.domain.service_hierarchy import get_l1_rule

    user = _page_user(request)
    if role_of(user) == TEKNIK:
        return _forbidden("Servis oluşturma bu rol için kapalı.")
    resolved_customer = _resolve_customer_ref(db, str(customer_id))
    if resolved_customer is None:
        return HTMLResponse("Müşteri bulunamadı", status_code=404)
    customer_id = resolved_customer.id
    if not can_access_customer(db, user, customer_id):
        return _forbidden("Bu müşteri kaydına erişim yok.")

    l1_rule = get_l1_rule(l1_servis_adi)
    if l1_rule:
        resolved_service_type = l1_rule["service_type"]
    else:
        raw_type_source = (service_type or l1_servis_adi or "internet").strip().lower()
        resolved_service_type = (
            "p2p" if raw_type_source == "p2p" else normalize_service_type(raw_type_source)
        )

    parsed_related_id = int(related_service_id) if related_service_id.strip().isdigit() else None
    parsed_is_related = (
        is_related.strip().lower() in {"1", "true", "on", "yes"}
        or parsed_related_id is not None
    )

    draft_token = ensure_draft_id(draft_id)
    uploaded_docs: dict[str, dict] = {}
    siparis_item = await _read_upload_item(siparis_formu)
    sozlesme_item = await _read_upload_item(servis_sozlesmesi)
    if siparis_item:
        uploaded_docs["siparis_formu"] = siparis_item
    if sozlesme_item:
        uploaded_docs["servis_sozlesmesi"] = sozlesme_item
    merged_docs = merge_uploads(uploaded_docs, load_staged_files(draft_token))
    stage_files(draft_token, merged_docs)

    try:
        clean_price = (
            float(unit_price.replace(".", "").replace(",", "."))
            if isinstance(unit_price, str) and "," in unit_price
            else float(str(unit_price).replace(",", "."))
        )
        clean_qty = float(quantity or 1)
        resolved_name = (
            servis_gosterim_adi or product_name or internet_hiz or l1_servis_adi or ""
        ).strip()
        resolved_status = (durum or "teklif").strip() or "teklif"

        payload = {
            "product_id": int(product_id) if product_id.isdigit() else None,
            "location_id": int(location_id) if location_id.isdigit() else None,
            "lokasyon_adi": lokasyon_adi,
            "lokasyon_il": lokasyon_il,
            "lokasyon_ilce": lokasyon_ilce,
            "lokasyon_adres": lokasyon_adres,
            "b_location_id": int(b_location_id) if b_location_id.strip().isdigit() else None,
            "b_lokasyon_adi": b_lokasyon_adi.strip() or None,
            "b_lokasyon_il": b_lokasyon_il.strip() or None,
            "b_lokasyon_ilce": b_lokasyon_ilce.strip() or None,
            "b_lokasyon_adres": b_lokasyon_adres.strip() or None,
            "b_ucu": b_ucu.strip() or None,
            "is_related_service": parsed_is_related,
            "related_service_id": parsed_related_id,
            "l1_servis_adi": l1_servis_adi.strip() or None,
            "service_type": resolved_service_type,
            "billing_frequency": billing_frequency.strip() or None,
            "a_ucu": a_ucu.strip() or None,
            "servis_gosterim_adi": servis_gosterim_adi.strip() or None,
            "taahhut_suresi": taahhut_suresi,
            "paket_adi": resolved_name or None,
            "internet_hiz": (internet_hiz or resolved_name) or None,
            "fiyat": clean_price * clean_qty,
            "para_birimi": "TL",
            "sozlesme_baslangic_tarihi": start_date or None,
            "status": "teklif",
            "contract_durum": "teklif",
            "pop_id": int(pop_id) if pop_id.isdigit() else None,
            "radius_username": radius_username.strip() or None,
            "acc_mnger": acc_mnger.strip() or None,
            "sales_channel": sales_channel.strip() or None,
            "provider_code": provider_code.strip() or None,
            "equipment_ownership": equipment_ownership.strip() or None,
            "switch_name": switch_name.strip() or None,
            "vlan_id": vlan_id.strip() or None,
            "port_id": port_id.strip() or None,
            "assigned_ip": assigned_ip.strip() or None,
            "ip_source": ip_source.strip() or None,
            "ip_pool_id": int(ip_pool_id) if ip_pool_id.isdigit() else None,
            "tedarikci_devre_no": tedarikci_devre_no.strip() or None,
            "p2p_circuit_type": p2p_circuit_type.strip() or None,
            "hat_no": None,
        }

        sale = ServiceSaleService(db).add_service(customer_id, payload)
        if parsed_is_related and parsed_related_id is not None:
            prior_sale = db.get(ServiceSale, parsed_related_id)
            if prior_sale is not None and prior_sale.customer_id == customer_id:
                sale.mark_related_with(prior_sale)

        await save_uploaded_document(
            db,
            upload=staged_as_upload(merged_docs.get("siparis_formu")),
            customer_id=customer_id,
            doc_type="siparis_formu",
            scope="service",
            service_sale_id=sale.id,
            location_id=sale.location_id,
        )
        await save_uploaded_document(
            db,
            upload=staged_as_upload(merged_docs.get("servis_sozlesmesi")),
            customer_id=customer_id,
            doc_type="servis_sozlesmesi",
            scope="service",
            service_sale_id=sale.id,
            location_id=sale.location_id,
        )
        db.commit()
        clear_draft(draft_token)

        _notify_service_status_change(
            db=db,
            sale=sale,
            old_status=None,
            new_status=resolved_status,
            is_new=True,
        )
        return RedirectResponse("/servisler", status_code=303)
    except ValueError as exc:
        db.rollback()
        staged_names = staged_filenames(draft_token) or {
            field: str(item.get("filename") or "") for field, item in merged_docs.items()
        }
        svc_sales = ServiceSaleService(db)
        try:
            fin = FinanceService(db)
            products = fin.list_products()
            saved_prices = fin.get_catalog_prices() or {}
        except Exception:
            db.rollback()
            products = []
            saved_prices = {}

        effective_location_id = int(location_id) if location_id.strip().isdigit() else None
        locations = _load_customer_locations(db, svc_sales, customer_id)
        customer_locations: list[dict[str, object]] = []
        seen_loc_keys: set[tuple[str, str]] = set()

        def _loc_field(item: object, *names: str) -> object:
            if isinstance(item, dict):
                for n in names:
                    if n in item and item[n] is not None:
                        return item[n]
                return None
            for n in names:
                val = getattr(item, n, None)
                if val is not None:
                    return val
            return None

        for loc in locations:
            loc_id = _loc_field(loc, "id")
            code = str(_loc_field(loc, "lokasyon_kodu", "adres_kodu") or "").strip()
            name = str(_loc_field(loc, "lokasyon_adi", "label", "name") or "").strip()
            il = str(_loc_field(loc, "il") or "").strip()
            ilce = str(_loc_field(loc, "ilce") or "").strip()
            adres = str(_loc_field(loc, "acik_adres", "otel_adres", "address") or "").strip()
            dedup_key = (code.upper(), name.lower())
            if dedup_key in seen_loc_keys and not loc_id:
                continue
            seen_loc_keys.add(dedup_key)
            parts = [p for p in (code, name or adres, "/".join(x for x in (ilce, il) if x)) if p]
            customer_locations.append(
                {
                    "id": loc_id,
                    "lokasyon_kodu": code or None,
                    "lokasyon_adi": name or adres or (f"Lokasyon #{loc_id}" if loc_id else "Lokasyon"),
                    "il": il or None,
                    "ilce": ilce or None,
                    "acik_adres": adres or None,
                    "label": " — ".join(parts) if parts else f"Lokasyon #{loc_id}",
                }
            )

        addresses = (
            db.execute(
                select(CustomerAddress)
                .where(CustomerAddress.customer_id == customer_id)
                .order_by(CustomerAddress.id.asc())
            )
            .scalars()
            .all()
        )
        for addr in addresses:
            code = str(
                getattr(addr, "lokasyon_kodu", None) or getattr(addr, "adres_kodu", None) or ""
            ).strip()
            name = str(getattr(addr, "label", None) or f"Adres #{addr.id}").strip()
            il = str(getattr(addr, "il", None) or "").strip()
            ilce = str(getattr(addr, "ilce", None) or "").strip()
            adres = str(getattr(addr, "otel_adres", None) or "").strip()
            dedup_key = (code.upper(), name.lower())
            if dedup_key in seen_loc_keys:
                continue
            seen_loc_keys.add(dedup_key)
            parts = [p for p in (code, name or adres, "/".join(x for x in (ilce, il) if x)) if p]
            customer_locations.append(
                {
                    "id": addr.id,
                    "lokasyon_kodu": code or None,
                    "lokasyon_adi": name or adres or f"Adres #{addr.id}",
                    "il": il or None,
                    "ilce": ilce or None,
                    "acik_adres": adres or None,
                    "label": " — ".join(parts) if parts else f"Adres #{addr.id}",
                }
            )

        customer_services = svc_sales.list_for_customer(customer_id)
        services_by_location: dict[str, list[dict[str, object]]] = {}
        for svc in customer_services:
            sloc_id = getattr(svc, "location_id", None)
            if sloc_id is None:
                continue
            sid = getattr(svc, "id", None)
            sname = (
                getattr(svc, "servis_gosterim_adi", None)
                or getattr(svc, "paket_adi", None)
                or getattr(svc, "l1_servis_adi", None)
                or getattr(svc, "service_type", None)
                or f"Servis #{sid}"
            )
            sstatus = getattr(svc, "status", None) or ""
            label = f"#{sid} — {sname}" + (f" ({sstatus})" if sstatus else "")
            services_by_location.setdefault(str(sloc_id), []).append({"id": sid, "label": label})

        existing_location_services = (
            [
                svc
                for svc in customer_services
                if getattr(svc, "location_id", None) == effective_location_id
            ]
            if effective_location_id is not None
            else list(customer_services)
        )

        return templates.TemplateResponse(
            request,
            "services/form.html",
            {
                "customers": CustomerService(db).list_customers(),
                "locations": locations,
                "customer_locations": customer_locations,
                "existing_location_services": existing_location_services,
                "services_by_location": services_by_location,
                "pops": PopRepository(db).list(only_active=True),
                **_master_form_context(db),
                "products": products,
                "prices": saved_prices,
                "statuses": SERVICE_STATUSES,
                "commitments": COMMITMENT_OPTIONS,
                "selected_customer_id": customer_id,
                "selected_location_id": effective_location_id,
                "today": date.today().isoformat(),
                "error": str(exc),
                "draft_id": draft_token,
                "staged_files": staged_names,
                "title": "Yeni Servis",
            },
            status_code=400,
        )
    
from fastapi import Depends, File, Form, Request, UploadFile

@router.post("/customers/{customer_id}/archive")
def customer_archive(customer_id: str, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import is_admin

    user = _page_user(request)
    if not is_admin(user):
        return _forbidden("Arşivleme yalnızca yönetici içindir.")
    customer, error = _require_customer_page(db, request, customer_id)
    if error:
        return error
    CustomerService(db).repo.archive(customer.id)
    return RedirectResponse("/customers", status_code=303)


@router.get("/customers/new", response_class=HTMLResponse)
def customer_create_form(request: Request):
    from system.auth.rbac import can_create_customer

    if not can_create_customer(_page_user(request)):
        return _forbidden("Müşteri oluşturma bu rol için kapalı.")
    return templates.TemplateResponse(
        request,
        "customers/create.html",
        {
            "title": "Yeni Müşteri",
            "error": None,
            "musteri_tipleri": MUSTERI_TIPLERI,
            "required_docs": REQUIRED_CUSTOMER_DOCS,
            "form_data": {},
            "draft_id": "",
            "staged_files": {},
            "tckn_lookup_configured": bool((os.getenv("TCKN_LOOKUP_URL") or "").strip()),
        },
    )

def _load_customer_locations(
    db: Session,
    svc_sales: ServiceSaleService,
    customer_id: int | None,
    customers: list | None = None,
):
    target_id = customer_id
    if not target_id:
        customer_rows = customers if customers is not None else CustomerService(db).list_customers()
        if customer_rows:
            target_id = customer_rows[0].id
    if not target_id:
        return []
    try:
        locs = svc_sales.list_locations_for_customer(target_id) or []
    except Exception:
        locs = []
    if not locs:
        try:
            cust = CustomerService(db).ensure_addresses(target_id)
            locs = list(cust.addresses or [])
        except Exception:
            locs = []
    return locs

from starlette.datastructures import UploadFile as StarletteUploadFile

@router.post("/customers/{customer_id}/documents")
async def customer_upload_document(
    request: Request,
    customer_id: str,
    document: UploadFile | None = File(None),
    file: UploadFile | None = File(None),
    doc_type: str = Form("msa"),
    draft_id: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.auth.rbac import can_access_customer, can_edit_customer_card

    user = _page_user(request)
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    if not can_edit_customer_card(user):
        return _forbidden("Müşteri kartı bu rol için kapalı.")
    upload = document or file
    draft_token = ensure_draft_id(draft_id or f"msa{customer_id}")
    uploaded_item = await _read_upload_item(upload)
    merged = merge_uploads(
        {"document": uploaded_item} if uploaded_item else {},
        load_staged_files(draft_token),
    )
    stage_files(draft_token, merged)
    staged_upload = staged_as_upload(merged.get("document"))
    if staged_upload is None:
        return RedirectResponse(
            f"/customers/{public_ref}?doc_error={quote('MSA dosyası seçilmedi.')}&draft_id={draft_token}#msa-upload-form",
            status_code=303,
        )

    normalized_type = (doc_type or "msa").strip().lower()
    if normalized_type not in {
        "msa",
        "framework_contract",
        "servis_sozlesmesi",
        "sozlesme",
        "siparis_formu",
        "yetkili_kimlik",
        "gonderilen_sozlesme",
    }:
        normalized_type = "msa"

    try:
        await save_uploaded_document(
            db,
            upload=staged_upload,
            customer_id=customer_id,
            doc_type=normalized_type,
            scope="customer",
            service_sale_id=None,
            location_id=None,
        )
        db.commit()
        clear_draft(draft_token)
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(
            f"/customers/{public_ref}?doc_error={quote(str(exc))}&draft_id={draft_token}#msa-upload-form",
            status_code=303,
        )
    except Exception:
        db.rollback()
        raise

    return RedirectResponse(f"/customers/{public_ref}#contracts-archive", status_code=303)


@router.post("/customers/{customer_id}/sent-contract")
async def customer_sent_contract(
    request: Request,
    customer_id: str,
    gonderilen_sozlesme: UploadFile | None = File(None),
    yetkili_kimlik: UploadFile | None = File(None),
    gonderilen_sozlesme_adi: str = Form(""),
    gonderilen_sozlesme_tarihi: str = Form(""),
    gonderilen_sozlesme_notu: str = Form(""),
    draft_id: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.auth.rbac import can_access_customer, can_edit_customer_card

    user = _page_user(request)
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    if not can_edit_customer_card(user):
        return _forbidden("Müşteri kartı bu rol için kapalı.")
    draft_token = ensure_draft_id(draft_id or f"sent{customer_id}")
    uploaded_files: dict[str, dict] = {}
    sent_item = await _read_upload_item(gonderilen_sozlesme)
    kimlik_item = await _read_upload_item(yetkili_kimlik)
    if sent_item:
        uploaded_files["gonderilen_sozlesme"] = sent_item
    if kimlik_item:
        uploaded_files["yetkili_kimlik"] = kimlik_item
    uploaded_files = merge_uploads(uploaded_files, load_staged_files(draft_token))
    stage_files(draft_token, uploaded_files)
    try:
        CustomerService(db).update(
            customer_id,
            {
                "gonderilen_sozlesme_adi": gonderilen_sozlesme_adi.strip() or None,
                "gonderilen_sozlesme_tarihi": gonderilen_sozlesme_tarihi.strip() or None,
                "gonderilen_sozlesme_notu": gonderilen_sozlesme_notu.strip() or None,
            },
        )
        if uploaded_files.get("gonderilen_sozlesme"):
            await save_uploaded_document(
                db,
                upload=staged_as_upload(uploaded_files.get("gonderilen_sozlesme")),
                customer_id=customer_id,
                doc_type="gonderilen_sozlesme",
                scope="customer",
            )
        if uploaded_files.get("yetkili_kimlik"):
            await save_uploaded_document(
                db,
                upload=staged_as_upload(uploaded_files.get("yetkili_kimlik")),
                customer_id=customer_id,
                doc_type="yetkili_kimlik",
                scope="customer",
            )
        db.commit()
        clear_draft(draft_token)
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(
            f"/customers/{public_ref}?card_error={quote(str(exc))}&draft_id={draft_token}#gonderilen-sozlesme",
            status_code=303,
        )
    return RedirectResponse(f"/customers/{public_ref}#gonderilen-sozlesme", status_code=303)


@router.post("/customers/new")
async def customer_create_submit(
    request: Request,
    db: Session = Depends(get_db),
):
    from system.auth.rbac import apply_created_customer_scope, can_create_customer

    user = _page_user(request)
    if not can_create_customer(user):
        return _forbidden("Müşteri oluşturma bu rol için kapalı.")
    raw = await request.form()
    form: dict[str, str] = {}
    uploaded_files: dict[str, dict] = {}
    doc_keys = {
        item[0] if isinstance(item, (tuple, list)) else str(item)
        for item in REQUIRED_CUSTOMER_DOCS
    }

    for key, val in raw.items():
        if key in doc_keys:
            if isinstance(val, StarletteUploadFile) and val.filename:
                content = await val.read()
                if content:
                    uploaded_files[key] = {
                        "filename": val.filename,
                        "content": content,
                        "content_type": val.content_type,
                    }
        elif isinstance(val, str):
            form[key] = val.strip()

    draft_token = ensure_draft_id(form.get("draft_id"))
    uploaded_files = merge_uploads(uploaded_files, load_staged_files(draft_token))
    form.pop("musteri_no", None)

    try:
        addresses = [
            {
                "label": form.get("addr_label") or "Ana Adres",
                "otel_adres": form.get("otel_adres") or None,
                "il": form.get("il") or None,
                "ilce": form.get("ilce") or None,
                "mahalle": form.get("addr_mahalle") or None,
                "sokak_cadde": form.get("addr_sokak_cadde") or None,
                "dis_kapi_no": form.get("addr_dis_kapi_no") or None,
                "ic_kapi_no": form.get("addr_ic_kapi_no") or None,
                "adres_kodu": form.get("addr_adres_kodu") or None,
                "posta_kodu": form.get("addr_posta_kodu") or None,
                "is_primary": True,
            }
        ]
        c = CustomerService(db).create(form, addresses=addresses, documents=uploaded_files)
        apply_created_customer_scope(db, user, c)
        clear_draft(draft_token)
        return RedirectResponse(_customer_page_url(c), status_code=303)
    except (DuplicateCustomerNameError, ValueError) as exc:
        staged_names = stage_files(draft_token, uploaded_files)
        status = 409 if isinstance(exc, DuplicateCustomerNameError) else 400
        return templates.TemplateResponse(
            request,
            "customers/create.html",
            {
                "title": "Yeni Müşteri",
                "error": str(exc),
                "musteri_tipleri": MUSTERI_TIPLERI,
                "required_docs": REQUIRED_CUSTOMER_DOCS,
                "form_data": form,
                "draft_id": draft_token,
                "staged_files": staged_names,
                "tckn_lookup_configured": bool((os.getenv("TCKN_LOOKUP_URL") or "").strip()),
            },
            status_code=status,
        )
    
@router.get("/customers/{customer_id}", response_class=HTMLResponse)
def customer_detail(request: Request, customer_id: str, db: Session = Depends(get_db)):
    from system.auth.rbac import can_access_customer

    user = _page_user(request)
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    svc = CustomerService(db)
    try:
        customer = svc.ensure_addresses(customer_id)
    except ValueError:
        return HTMLResponse("Müşteri bulunamadı", status_code=404)

    from system.auth.rbac import can_view_commercial, redact_commercial_fields, visible_service_ids

    raw_services = ServiceSaleService(db).list_for_customer(customer_id)
    allowed_services = visible_service_ids(db, user)
    if allowed_services is not None:
        raw_services = [s for s in raw_services if getattr(s, "id", None) in allowed_services]
    assigned_ips = _assigned_ips_by_sale(db)
    services = []
    for sale in raw_services:
        item = sale_dict(sale)
        item["product_name"] = _product_label(db, sale)
        item["assigned_ips"] = assigned_ips.get(int(sale.id), [])
        if not can_view_commercial(user):
            redact_commercial_fields(item)
        services.append(item)

    try:
        abone_rows = IssRepository(db).list_by_customer(customer_id)
    except Exception:
        abone_rows = []

    visible_ids = [getattr(s, "id", None) for s in raw_services if getattr(s, "id", None) is not None]
    customer_docs, service_docs_by_service_id = _load_customer_and_service_documents(
        db=db,
        customer_id=customer_id,
        service_ids=visible_ids,
    )
    if allowed_services is not None:
        service_docs_by_service_id = {
            sid: docs for sid, docs in service_docs_by_service_id.items() if sid in allowed_services
        }

    services_by_id: dict[int, dict] = {}
    for svc_item in services:
        sid = svc_item.get("id")
        s_docs = service_docs_by_service_id.get(sid, []) if sid is not None else []
        svc_item["documents"] = s_docs
        svc_item["contract_doc"] = next(
            (d for d in s_docs if d.get("doc_type") in {"servis_sozlesmesi", "sozlesme", "msa"}),
            None,
        )
        svc_item["order_form_doc"] = next(
            (d for d in s_docs if d.get("doc_type") == "siparis_formu"),
            None,
        )
        if sid is not None:
            services_by_id[int(sid)] = svc_item

    tree_rows = _build_customer_service_tree(db, user=user)
    customer_row = next(
        (row for row in tree_rows if int(row.get("id")) == int(customer.id)),
        None,
    )
    service_tree = customer_row.get("locations", []) if customer_row else []
    for loc_entry in service_tree:
        loc_entry["services"] = [
            srv_entry
            for srv_entry in loc_entry.get("services", [])
            if srv_entry.get("id") is not None and int(srv_entry.get("id")) in services_by_id
        ]
        for srv_entry in loc_entry.get("services", []):
            sid = srv_entry.get("id")
            if sid is not None and int(sid) in services_by_id:
                source = services_by_id[int(sid)]
                srv_entry["documents"] = source["documents"]
                srv_entry["contract_doc"] = source["contract_doc"]
                srv_entry["order_form_doc"] = source["order_form_doc"]
                srv_entry["product_name"] = source.get("product_name") or srv_entry.get("product_name")
                for key in (
                    "l1_servis_adi",
                    "internet_hiz",
                    "paket_adi",
                    "servis_gosterim_adi",
                    "a_ucu",
                    "lokasyon_adi",
                    "vlan_id",
                    "assigned_ip",
                    "assigned_ips",
                    "hat_no",
                    "status",
                    "durum",
                ):
                    if srv_entry.get(key) is None and source.get(key) is not None:
                        srv_entry[key] = source.get(key)

    return templates.TemplateResponse(
        request,
        "customers/detail.html",
        {
            "customer": customer,
            "addresses": customer.addresses or [],
            "services": services,
            "service_tree": service_tree,
            "abone_rows": abone_rows,
            "customer_documents": customer_docs,
            "service_documents_by_service": service_docs_by_service_id,
            "musteri_tipleri": MUSTERI_TIPLERI,
            "files": [
                {"name": "Vergi Levhası", "type": "vergi_levhasi"},
                {"name": "İmza Sirküleri", "type": "imza_sirkuleri"},
                {"name": "Ticaret Sicil Gazetesi", "type": "ticaret_sicil"},
                {"name": "Yetkili Kimlik Fotokopisi", "type": "yetkili_kimlik"},
            ],
            "title": customer.otel_adi,
            "tckn_lookup_configured": bool((os.getenv("TCKN_LOOKUP_URL") or "").strip()),
            "card_error": request.query_params.get("card_error"),
            "doc_error": request.query_params.get("doc_error"),
            "draft_id": request.query_params.get("draft_id") or "",
            "staged_files": staged_filenames(request.query_params.get("draft_id")),
            "can_edit_card": __import__("system.auth.rbac", fromlist=["can_edit_customer_card"]).can_edit_customer_card(user),
            "edit_open": bool(request.query_params.get("card_error") or request.query_params.get("draft_id")),
        },
    )

import calendar
from datetime import date, datetime
from decimal import Decimal


ACTIVE_SERVICE_STATUSES = {"faturalama", "faturalanan", "aktif", "active", "tamamlandi", "tamamlandı"}
INSTALLING_SERVICE_STATUSES = {"kurulum", "kurulumda", "installation", "handover", "acc_mnger_onay"}


def _parse_iso_date(val) -> date | None:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str) and val.strip():
        try:
            return date.fromisoformat(val.strip()[:10])
        except ValueError:
            return None
    return None


def _prorate_first_month_amount(monthly_amount: float, start_dt: date | None) -> float:
    """Prorate from start_dt through the end of start_dt's calendar month."""
    if monthly_amount <= 0 or not start_dt:
        return round(monthly_amount, 2)
    days_in_month = calendar.monthrange(start_dt.year, start_dt.month)[1]
    remaining_days = max(0, days_in_month - start_dt.day + 1)
    return round((monthly_amount * remaining_days) / days_in_month, 2)


def _get_overdue_receivables_parasut(db: Session) -> tuple[float, int]:
    """Unpaid financial_invoices whose due date is before today, in TRY."""
    from data.models.finance import FinancialInvoice

    today = date.today()
    rate = _usd_try_rate()
    total_overdue = 0.0
    overdue_count = 0
    invoices = list(db.scalars(select(FinancialInvoice)).all())
    for inv in invoices:
        status_key = _status_key(getattr(inv, "status", None))
        if status_key in _PAID_INVOICE_KEYS or status_key in _CANCELLED_INVOICE_KEYS:
            continue
        due = _parse_iso_date(getattr(inv, "due_date", None))
        if due and due < today:
            total_overdue += _to_try(getattr(inv, "amount", 0), getattr(inv, "currency", None), rate)
            overdue_count += 1
    return round(total_overdue, 2), overdue_count

def _catalog_change_options(db: Session, sale) -> list[dict[str, object]]:
    from system.services.finance_service import FinanceService

    try:
        prices = FinanceService(db).get_catalog_prices() or {}
    except Exception:
        db.rollback()
        prices = {}
    l1 = (getattr(sale, "l1_servis_adi", None) or "").strip()
    term = (getattr(sale, "taahhut_suresi", None) or "taahhutsuz").strip()
    tier = "24" if term == "24_ay" else "12" if term == "12_ay" else "tarife"
    group = {
        "ME RS Internet Hizmeti": "metro",
        "ME IF Internet Hizmeti": "metro",
        "WIFI Internet Hizmeti": "wifi",
        "P2P Kapasite Hizmeti": "p2p",
        "MPLS VPN Hizmeti": "mpls",
        "VPN Hizmeti": "vpn",
        "DDOS Hizmeti": "ddos",
    }.get(l1)
    options: list[dict[str, object]] = []
    if l1 == "Sunucu Barındırma Hizmeti":
        for key, value in prices.items():
            if str(key).startswith("kabin_fiyat_") and value is not None:
                label = str(key).removeprefix("kabin_fiyat_")
                label = label.upper() if label.upper().endswith("U") else f"{label.upper()}U"
                options.append({"label": label, "price": float(value)})
        return options
    if l1 in {"IP Satınalma", "IP Kiralama Hizmeti"}:
        for key, value in prices.items():
            if str(key).startswith("ip_fiyat_") and value is not None:
                options.append({"label": f"/{str(key).removeprefix('ip_fiyat_')}", "price": float(value)})
        return options
    if not group:
        return options
    prefix = f"{group}_{tier}_"
    found = False
    for key, value in prices.items():
        raw = str(key)
        if raw.startswith(prefix) and value is not None:
            speed = raw[len(prefix):]
            label = f"{speed} Mbps" if speed.isdigit() else speed.replace("_", " ")
            options.append({"label": label, "price": float(value)})
            found = True
    if not found and group != "metro":
        prefix = f"metro_{tier}_"
        for key, value in prices.items():
            raw = str(key)
            if raw.startswith(prefix) and value is not None:
                speed = raw[len(prefix):]
                label = f"{speed} Mbps" if speed.isdigit() else speed.replace("_", " ")
                options.append({"label": label, "price": float(value)})
    from system.domain.capacity import capacity_rank

    options.sort(key=lambda item: (capacity_rank(str(item["label"])) is None, capacity_rank(str(item["label"])) or 0, str(item["label"])))
    return options


def _capacity_change_options(db: Session, sale, direction: str) -> list[dict[str, object]]:
    from system.domain.capacity import filter_capacity_options

    current = getattr(sale, "internet_hiz", None) or getattr(sale, "paket_adi", None) or getattr(sale, "servis_gosterim_adi", None)
    return filter_capacity_options(_catalog_change_options(db, sale), current, direction=direction)


def _status_history_context(db: Session, request: Request, service_id: int) -> dict[str, object]:
    raw_page = (request.query_params.get("log_page") or "1").strip()
    try:
        page = int(raw_page)
    except ValueError:
        page = 1
    page = max(1, page)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(ServiceStatusLog)
            .where(ServiceStatusLog.service_sale_id == service_id)
        )
        or 0
    )
    pages = max(1, (total + STATUS_LOG_PAGE_SIZE - 1) // STATUS_LOG_PAGE_SIZE)
    page = min(page, pages)
    logs = list(
        db.scalars(
            select(ServiceStatusLog)
            .where(ServiceStatusLog.service_sale_id == service_id)
            .order_by(ServiceStatusLog.changed_at.desc(), ServiceStatusLog.id.desc())
            .offset((page - 1) * STATUS_LOG_PAGE_SIZE)
            .limit(STATUS_LOG_PAGE_SIZE)
        ).all()
    )
    return {
        "status_logs": logs,
        "status_log_page": page,
        "status_log_pages": pages,
        "status_log_total": total,
    }


def _next_lifecycle_action(sale, documents: list) -> dict[str, object] | None:
    from system.domain.status_flow import STEP_ACTORS, audit_field, next_forward_status

    stage = (getattr(sale, "commercial_stage", None) or "").strip()
    current = (getattr(sale, "status", None) or "").strip()
    if stage == "pending_teknik" and current == "satis_onay":
        return {
            "action": "commercial_confirm",
            "status": "",
            "label": "Teknik onay",
            "actor": "teknik_ekip",
            "note": "VLAN ve teknik alanlar düzenlenebilir. Sonraki adım: faturalama.",
            "missing": [],
        }
    if stage == "pending_faturalama":
        return {
            "action": "status",
            "status": "faturalama",
            "label": "Faturalama",
            "actor": "acc_mnger",
            "note": "Faturalama, ayın kullanılan ve kalan günlerine göre hesaplanır.",
            "missing": [],
        }
    if stage == "pending_release" and current == "satis_onay":
        return {
            "action": "cancel_release",
            "status": "",
            "label": "IP'yi havuza döndür",
            "actor": "teknik_ekip",
            "note": "Atanmış IP available durumuna alınır.",
            "missing": [],
        }
    if stage == "pending_finalize":
        return {
            "action": "cancel_finalize",
            "status": "",
            "label": "İptali kesinleştir",
            "actor": "acc_mnger",
            "note": "Faturalama ay başından iptal gününe kadar yazılır.",
            "missing": [],
        }

    nxt = next_forward_status(getattr(sale, "status", None))
    if not nxt:
        return None
    key, label = nxt
    types = {(doc.get("doc_type") or "").strip().lower() for doc in documents}
    missing: list[str] = []
    if key == "kurulum" and "siparis_formu" not in types:
        missing.append("Sipariş formu yüklenmelidir")
    if key == "handover":
        if "servis_sozlesmesi" not in types:
            missing.append("Servis sözleşmesi yüklenmelidir")
        if not getattr(sale, "kurulum_baslangic_tarihi", None):
            missing.append("Kurulum başlangıç tarihi girilmelidir")
    if key == "satis_onay":
        if "servis_sozlesmesi" not in types:
            missing.append("Servis sözleşmesi yüklenmelidir")
        if not getattr(sale, "kurulum_tamamlanma_tarihi", None):
            missing.append("Kurulum tamamlanma tarihi girilmelidir")
    if key == "faturalama":
        if "siparis_formu" not in types:
            missing.append("Sipariş formu yüklenmelidir")
        if "servis_sozlesmesi" not in types:
            missing.append("Servis sözleşmesi yüklenmelidir")
        if not getattr(sale, "handover_kabul_tarihi", None):
            missing.append("Handover kabul tarihi girilmelidir")
    meta = audit_field(key)
    date_label = meta[1] if meta else ""
    return {
        "action": "status",
        "status": key,
        "label": label,
        "actor": STEP_ACTORS.get(key, "acc_mnger"),
        "note": f"Kayıt: {date_label}",
        "missing": missing,
    }


def _master_form_context(db: Session) -> dict[str, object]:
    from system.services.master_data_service import MasterDataService

    master = MasterDataService(db)
    master.ensure_schema()
    return {
        "account_managers": master.list_account_managers(active_only=True),
        "partners": master.list_partners(active_only=True),
        "providers": master.list_providers(active_only=True),
        "ip_pool_available": master.list_ip_pool(status="available"),
        "sales_channels": [
            {"value": row.full_name, "label": f"{row.full_name} (AccMnger)", "kind": "acc_mnger"}
            for row in master.list_account_managers(active_only=True)
        ]
        + [
            {"value": row.name, "label": f"{row.name} (Partner)", "kind": "partner"}
            for row in master.list_partners(active_only=True)
        ],
    }


def _generate_unique_location_code(customer_id: int, existing_codes: set[str] | None = None, db: Session | None = None) -> str:
    if db is not None:
        return CustomerService(db).generate_unique_location_code(customer_id)
    from system.domain.service_hierarchy import next_if_location_code

    return next_if_location_code(f"IF{int(customer_id):04d}", existing_codes or set())


@router.post("/customers/{customer_id}/locations/json")
async def customer_add_location_json(
    request: Request,
    customer_id: str,
    db: Session = Depends(get_db),
):
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return JSONResponse({"ok": False, "error": "Müşteri bulunamadı"}, status_code=error.status_code)
    content_type = request.headers.get("content-type", "")
    payload = await request.json() if "application/json" in content_type else dict(await request.form())

    location_name = (payload.get("location_name") or payload.get("label") or "").strip()
    if not location_name:
        return JSONResponse(
            {"ok": False, "error": "Lokasyon adı zorunludur."},
            status_code=400,
        )

    existing_codes = {
        (getattr(addr, "lokasyon_kodu", None) or getattr(addr, "adres_kodu", "") or "").strip()
        for addr in (CustomerService(db).ensure_addresses(customer_id).addresses or [])
    }
    lokasyon_kodu = CustomerService(db).generate_unique_location_code(customer_id)

    data = {
        "label": location_name,
        "lokasyon_kodu": lokasyon_kodu,
        "adres_kodu": lokasyon_kodu,
        "il": (payload.get("il") or "").strip() or None,
        "ilce": (payload.get("ilce") or "").strip() or None,
        "otel_adres": (payload.get("otel_adres") or payload.get("adres") or "").strip() or None,
        "is_primary": False,
    }

    try:
        saved = CustomerService(db).add_address(customer_id, data)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    return JSONResponse(
        {
            "ok": True,
            "location": {
                "id": getattr(saved, "id", None),
                "customer_id": customer_id,
                "lokasyon_kodu": getattr(saved, "lokasyon_kodu", None) or lokasyon_kodu,
                "label": getattr(saved, "label", location_name),
                "il": getattr(saved, "il", data["il"]),
                "ilce": getattr(saved, "ilce", data["ilce"]),
                "otel_adres": getattr(saved, "otel_adres", data["otel_adres"]),
            },
        },
        status_code=201,
    )

@router.post("/customers/{customer_id}/update")
async def customer_update(request: Request, customer_id: str, db: Session = Depends(get_db)):
    from system.auth.rbac import can_access_customer, can_edit_customer_card

    user = _page_user(request)
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    if not can_edit_customer_card(user):
        return _forbidden("Müşteri kartı bu rol için kapalı.")
    raw = await request.form()
    form: dict[str, str] = {}
    uploaded_files: dict[str, dict] = {}
    doc_keys = {
        "vergi_levhasi",
        "ticaret_sicil",
        "imza_beyannamesi",
        "yetkili_kimlik",
        "msa",
        "gonderilen_sozlesme",
    }
    for key, val in raw.items():
        if key in doc_keys:
            if isinstance(val, StarletteUploadFile) and val.filename:
                item = await _read_upload_item(val)
                if item:
                    uploaded_files[key] = item
        elif isinstance(val, str):
            form[key] = val.strip()
    draft_token = ensure_draft_id(form.get("draft_id"))
    uploaded_files = merge_uploads(uploaded_files, load_staged_files(draft_token))
    stage_files(draft_token, uploaded_files)
    try:
        CustomerService(db).update(customer_id, form)
        for doc_type, item in uploaded_files.items():
            await save_uploaded_document(
                db,
                upload=staged_as_upload(item),
                customer_id=customer_id,
                doc_type=doc_type,
                scope="customer",
            )
        db.commit()
        clear_draft(draft_token)
        return RedirectResponse(f"/customers/{public_ref}", status_code=303)
    except DuplicateCustomerNameError as exc:
        return RedirectResponse(
            f"/customers/{public_ref}?card_error={quote(str(exc))}&draft_id={draft_token}#musteri-karti-duzenle",
            status_code=303,
        )
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(
            f"/customers/{public_ref}?card_error={quote(str(exc))}&draft_id={draft_token}#musteri-karti-duzenle",
            status_code=303,
        )


@router.post("/customers/{customer_id}/addresses")
async def customer_add_address(request: Request, customer_id: str, db: Session = Depends(get_db)):
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    form = dict(await request.form())
    form["is_primary"] = form.get("is_primary") in {"1", "true", "on", "yes"}
    try:
        CustomerService(db).add_address(customer_id, form)
        return RedirectResponse(f"/customers/{public_ref}#addresses", status_code=303)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)


@router.post("/customers/{customer_id}/addresses/{address_id}/delete")
def customer_delete_address(customer_id: str, address_id: int, request: Request, db: Session = Depends(get_db)):
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    try:
        CustomerService(db).delete_address(address_id)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    return RedirectResponse(f"/customers/{public_ref}#addresses", status_code=303)

@router.post("/customers/{customer_id}/addresses/json")
async def customer_add_address_json(
    request: Request,
    customer_id: str,
    db: Session = Depends(get_db),
):
    public_ref, customer_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return JSONResponse({"ok": False, "error": "Müşteri bulunamadı"}, status_code=error.status_code)
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        payload = await request.json()
    else:
        raw = await request.form()
        payload = dict(raw)

    data = {
        "label": (payload.get("label") or "").strip() or "Yeni Lokasyon",
        "il": (payload.get("il") or "").strip() or None,
        "ilce": (payload.get("ilce") or "").strip() or None,
        "mahalle": (payload.get("mahalle") or "").strip() or None,
        "sokak_cadde": (payload.get("sokak_cadde") or "").strip() or None,
        "dis_kapi_no": (payload.get("dis_kapi_no") or "").strip() or None,
        "ic_kapi_no": (payload.get("ic_kapi_no") or "").strip() or None,
        "adres_kodu": (payload.get("adres_kodu") or "").strip() or None,
        "posta_kodu": (payload.get("posta_kodu") or "").strip() or None,
        "otel_adres": (payload.get("otel_adres") or "").strip() or None,
        "is_primary": str(payload.get("is_primary", "")).lower() in {"1", "true", "on", "yes"},
    }

    try:
        addr = CustomerService(db).add_address(customer_id, data)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    return JSONResponse(
        {
            "ok": True,
            "address": {
                "id": addr.id,
                "customer_id": customer_id,
                "label": addr.label,
                "il": addr.il,
                "ilce": addr.ilce,
                "otel_adres": addr.otel_adres,
                "adres_kodu": addr.adres_kodu,
            },
        },
        status_code=201,
    )


@router.get("/customers/{customer_id}/services/new", response_class=HTMLResponse)
def service_form_legacy(customer_id: str, request: Request, db: Session = Depends(get_db)):
    public_ref, _resolved_id, error = _bind_customer_ref(db, request, customer_id)
    if error:
        return error
    return RedirectResponse(f"/servisler/new?customer_id={public_ref}", status_code=303)

@router.get("/archive", response_class=HTMLResponse)
def archive_page(request: Request, db: Session = Depends(get_db)):
    names = _customer_name_map(db)
    rows = _enrich_rows(_all_sales(db, _page_user(request)), names)
    rows = [
        r
        for r in rows
        if r.get("status") in {"cancelled", "inactive"}
        or (r["days_left"] is not None and r["days_left"] < 0)
    ]
    return templates.TemplateResponse(
        request, "archive/list.html", {"rows": rows, "title": "Arşiv"}
    )


@router.get("/system", response_class=HTMLResponse)
def system_page(request: Request):
    return templates.TemplateResponse(request, "system/index.html", {"title": "Sistem"})


@router.get("/pops", response_class=HTMLResponse)
def pops_list(request: Request, db: Session = Depends(get_db)):
    pops = PopRepository(db).list()
    return templates.TemplateResponse(
        request, "pops/list.html", {"pops": pops, "title": "POP Listesi"}
    )


@router.get("/radius", response_class=HTMLResponse)
def radius_page(
    request: Request,
    q: str = "",
    unassigned: int = 0,
    service_id: int | None = None,
    db: Session = Depends(get_db),
):
    from system.services.radius_service import RadiusService

    try:
        users = RadiusService(db).search(q=q, limit=200, unassigned_only=bool(unassigned))
        attachments = RadiusService(db).list_service_attachments()
    except Exception:
        users, attachments = [], []
    pops = PopRepository(db).list(only_active=True)
    return templates.TemplateResponse(
        request,
        "radius/list.html",
        {
            "users": users,
            "attachments": attachments,
            "pops": pops,
            "q": q,
            "unassigned": unassigned,
            "service_id": service_id,
            "title": "RADIUS",
            "error": None,
            "ok": None,
        },
    )


@router.post("/radius/attach")
def radius_attach(
    request: Request,
    service_id: int = Form(...),
    radius_username: str = Form(...),
    pop_id: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.services.radius_service import RadiusService

    try:
        RadiusService(db).attach_to_service(
            service_id,
            radius_username or None,
            int(pop_id) if pop_id else None,
        )
        RadiusService(db).sync_aaa(service_id)
        return RedirectResponse("/radius?ok=1", status_code=303)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "radius/list.html",
            {
                "users": [],
                "attachments": [],
                "pops": PopRepository(db).list(only_active=True),
                "q": "",
                "unassigned": 0,
                "service_id": service_id,
                "title": "RADIUS",
                "error": str(exc),
                "ok": None,
            },
            status_code=400,
        )


@router.get("/services/{service_id}", response_class=HTMLResponse)
def service_detail(request: Request, service_id: int, db: Session = Depends(get_db)):
    from data.models.service_sale import COMMITMENT_OPTIONS, SERVICE_STATUSES
    from system.domain.status_flow import next_forward_status

    from system.auth.rbac import (
        can_access_service,
        can_assign_kurulum,
        can_claim_service,
        can_edit_installation,
        can_mutate_service,
        can_view_commercial,
        is_teknik,
    )

    user = _page_user(request)
    svc_sales = ServiceSaleService(db)
    sale = svc_sales.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    if not can_access_service(db, user, sale):
        return _forbidden("Bu servis kaydına erişim yok.")

    customer = CustomerService(db).get(sale.customer_id)
    locations = svc_sales.list_locations_for_customer(sale.customer_id)
    pops = PopRepository(db).list(only_active=True)

    _, service_docs_by_service_id = _load_customer_and_service_documents(
        db=db,
        customer_id=sale.customer_id,
        service_ids=[service_id],
    )
    service_documents = list(service_docs_by_service_id.get(service_id, []))
    seen_doc_ids = {d.get("id") for d in service_documents}
    for doc in list(getattr(sale, "documents", None) or []):
        doc_id = getattr(doc, "id", None)
        if doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc_id)
        from system.services.document_upload import display_document_name, standardize_stored_document

        standardize_stored_document(db, doc)
        filename = display_document_name(db, doc)
        service_documents.append(
            {
                "id": doc_id,
                "doc_type": (getattr(doc, "doc_type", None) or "").strip().lower(),
                "filename": filename,
                "original_filename": filename,
                "url": f"/documents/{doc_id}/file" if doc_id else None,
                "service_sale_id": service_id,
            }
        )
    order_forms = [d for d in service_documents if d.get("doc_type") == "siparis_formu"]
    contracts = [
        d
        for d in service_documents
        if d.get("doc_type") in {"servis_sozlesmesi", "sozlesme", "msa"}
    ]

    row = sale_dict(sale)
    row["product_name"] = _product_label(db, sale)
    if row.get("lokasyon_adi") is None and getattr(sale, "location", None) is not None:
        row["lokasyon_adi"] = sale.location.lokasyon_adi
    if row.get("a_ucu") is None and customer is not None:
        row["a_ucu"] = getattr(customer, "otel_adres", None)
    if not can_view_commercial(user):
        from system.auth.rbac import redact_commercial_fields

        redact_commercial_fields(row)
    from system.domain.service_hierarchy import get_l1_rule, l1_capabilities

    l1_rule = get_l1_rule(sale.l1_servis_adi)
    if l1_rule:
        row["service_type"] = l1_rule["service_type"]
        if sale.service_type != l1_rule["service_type"]:
            sale.service_type = l1_rule["service_type"]
            db.add(sale)
            db.commit()
    row["customer_name"] = customer.otel_adi if customer else f"#{sale.customer_id}"
    from system.domain.billing_proration import billing_summary_for_sale

    row["billing_summary"] = billing_summary_for_sale(sale) if can_view_commercial(user) else None
    row["musteri_no"] = (
        (customer.musteri_no or f"MST{customer.id:03d}")
        if customer
        else f"MST{sale.customer_id:03d}"
    )
    row["documents"] = service_documents
    row["order_forms"] = order_forms
    row["contracts"] = contracts
    row["contract_doc"] = contracts[0] if contracts else None
    row["order_form_doc"] = order_forms[0] if order_forms else None
    db.commit()

    return templates.TemplateResponse(
        request,
        "services/detail.html",
        {
            "sale": sale,
            "row": row,
            "customer": customer,
            "locations": locations,
            "pops": pops,
            **_master_form_context(db),
            "documents": service_documents,
            "order_forms": order_forms,
            "contracts": contracts,
            "statuses": SERVICE_STATUSES,
            "next_status": next_forward_status(sale.status),
            "next_action": _next_lifecycle_action(sale, service_documents),
            "commercial_mode": (request.query_params.get("mode") or "").strip().lower(),
            "assigned_ips": _assigned_ips_by_sale(db).get(int(sale.id), []),
            "catalog_options": _catalog_change_options(db, sale) if can_view_commercial(user) else [],
            "upgrade_options": _capacity_change_options(db, sale, "upgrade") if can_view_commercial(user) else [],
            "downgrade_options": _capacity_change_options(db, sale, "downgrade") if can_view_commercial(user) else [],
            "l1_caps": l1_capabilities(sale.l1_servis_adi),
            "commitments": COMMITMENT_OPTIONS,
            "saved": request.query_params.get("saved") == "1",
            "error": request.query_params.get("error"),
            "show_commercial": can_view_commercial(user),
            "can_mutate": can_mutate_service(user, sale),
            "can_edit": can_edit_installation(user, sale),
            "is_teknik": is_teknik(user),
            "can_claim": can_claim_service(user, sale),
            "can_assign": can_assign_kurulum(user) and (sale.status or "") == "kurulum",
            "teknik_users": _teknik_users(db),
            **_status_history_context(db, request, service_id),
            "title": f"Servis Detayı · #{service_id}",
        },
    )

@router.post("/services/{service_id}/claim")
def service_claim(request: Request, service_id: int, db: Session = Depends(get_db)):
    from system.auth.rbac import claim_kurulum_service

    user = _page_user(request)
    try:
        claim_kurulum_service(db, user, service_id)
    except HTTPException as exc:
        if exc.status_code == 409:
            accept = request.headers.get("accept", "")
            if "application/json" in accept and "text/html" not in accept:
                return JSONResponse({"detail": exc.detail}, status_code=409)
            return HTMLResponse(str(exc.detail), status_code=409)
        if exc.status_code == 404:
            return HTMLResponse(str(exc.detail), status_code=404)
        return _forbidden(str(exc.detail))
    accept = request.headers.get("accept", "")
    if "application/json" in accept and "text/html" not in accept:
        return JSONResponse({"success": True, "service_id": service_id})
    return RedirectResponse(f"/services/{service_id}?saved=1", status_code=303)


@router.post("/services/{service_id}/assign")
async def service_assign(request: Request, service_id: int, db: Session = Depends(get_db)):
    from system.auth.rbac import assign_kurulum_service

    user = _page_user(request)
    form = await request.form()
    raw = str(form.get("teknik_user_id") or "").strip()
    if not raw.isdigit():
        return RedirectResponse(f"/services/{service_id}?error={quote('Teknik ekip seçilmelidir.')}", status_code=303)
    try:
        assign_kurulum_service(db, user, service_id, int(raw))
    except HTTPException as exc:
        if exc.status_code == 409:
            return RedirectResponse(f"/services/{service_id}?error={quote(str(exc.detail))}", status_code=303)
        if exc.status_code == 404:
            return HTMLResponse(str(exc.detail), status_code=404)
        if exc.status_code == 400:
            return RedirectResponse(f"/services/{service_id}?error={quote(str(exc.detail))}", status_code=303)
        return _forbidden(str(exc.detail))
    return RedirectResponse(f"/services/{service_id}?saved=1", status_code=303)


@router.post("/services/{service_id}")
async def service_update(
    request: Request,
    service_id: int,
    location_id: str = Form(""),
    service_type: str = Form(""),
    status: str = Form(""),
    servis_gosterim_adi: str = Form(""),
    paket_adi: str = Form(""),
    internet_hiz: str = Form(""),
    billing_frequency: str = Form(""),
    taahhut_suresi: str = Form(""),
    fiyat: str = Form(""),
    para_birimi: str = Form("TL"),
    sozlesme_no: str = Form(""),
    siparis_formu_no: str = Form(""),
    sozlesme_baslangic_tarihi: str = Form(""),
    a_ucu: str = Form(""),
    acc_mnger: str = Form(""),
    sales_channel: str = Form(""),
    provider_code: str = Form(""),
    equipment_ownership: str = Form(""),
    pop_id: str = Form(""),
    switch_name: str = Form(""),
    vlan_id: str = Form(""),
    port_id: str = Form(""),
    assigned_ip: str = Form(""),
    ip_source: str = Form(""),
    ip_pool_id: str = Form(""),
    tedarikci_devre_no: str = Form(""),
    p2p_circuit_type: str = Form(""),
    b_ucu: str = Form(""),
    radius_username: str = Form(""),
    notes: str = Form(""),
    status_note: str = Form(""),
    changed_by: str = Form("yonetici"),
    teklif_giris_tarihi: str = Form(""),
    kurulum_baslangic_tarihi: str = Form(""),
    kurulum_tamamlanma_tarihi: str = Form(""),
    handover_kabul_tarihi: str = Form(""),
    faturalama_tarihi: str = Form(""),
    siparis_formu: UploadFile | None = File(None),
    servis_sozlesmesi: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    from data.models.service_sale import COMMITMENT_OPTIONS, SERVICE_STATUSES
    from system.domain.status_flow import next_forward_status

    from system.auth.rbac import (
        TEKNIK,
        assert_service_edit,
        can_edit_installation,
        can_mutate_service,
        is_teknik,
        role_of,
    )

    user = _page_user(request)
    svc_sales = ServiceSaleService(db)
    sale = svc_sales.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    try:
        assert_service_edit(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))

    previous_status = (getattr(sale, "status", None) or "").strip()

    clean_price = None
    if fiyat.strip():
        raw_p = fiyat.strip()
        clean_price = (
            raw_p.replace(".", "").replace(",", ".")
            if "," in raw_p
            else raw_p.replace(",", ".")
        )

    resolved_status = status.strip() or previous_status

    payload = {
        "location_id": int(location_id) if location_id.isdigit() else None,
        "service_type": service_type.strip() or sale.service_type,
        "status": resolved_status,
        "servis_gosterim_adi": servis_gosterim_adi.strip() or None,
        "paket_adi": paket_adi.strip() or None,
        "internet_hiz": internet_hiz.strip() or None,
        "billing_frequency": billing_frequency.strip() or None,
        "taahhut_suresi": taahhut_suresi.strip() or None,
        "fiyat": clean_price,
        "para_birimi": (para_birimi or "TL").strip(),
        "sozlesme_no": sozlesme_no.strip() or None,
        "siparis_formu_no": siparis_formu_no.strip() or None,
        "sozlesme_baslangic_tarihi": sozlesme_baslangic_tarihi.strip() or None,
        "a_ucu": a_ucu.strip() or None,
        "acc_mnger": acc_mnger.strip() or None,
        "sales_channel": sales_channel.strip() or None,
        "provider_code": provider_code.strip() or None,
        "equipment_ownership": equipment_ownership.strip() or None,
        "pop_id": int(pop_id) if pop_id.isdigit() else None,
        "switch_name": switch_name.strip() or None,
        "vlan_id": vlan_id.strip() or None,
        "port_id": port_id.strip() or None,
        "assigned_ip": assigned_ip.strip() or None,
        "ip_source": ip_source.strip() or None,
        "ip_pool_id": int(ip_pool_id) if ip_pool_id.isdigit() else None,
        "tedarikci_devre_no": tedarikci_devre_no.strip() or None,
        "p2p_circuit_type": p2p_circuit_type.strip() or None,
        "b_ucu": b_ucu.strip() or None,
        "radius_username": radius_username.strip() or None,
        "notes": notes.strip() or None,
        "status_note": status_note.strip() or None,
        "changed_by": changed_by.strip() or "yonetici",
        "teklif_giris_tarihi": teklif_giris_tarihi.strip() or None,
        "kurulum_baslangic_tarihi": kurulum_baslangic_tarihi.strip() or None,
        "kurulum_tamamlanma_tarihi": kurulum_tamamlanma_tarihi.strip() or None,
        "handover_kabul_tarihi": handover_kabul_tarihi.strip() or None,
        "faturalama_tarihi": faturalama_tarihi.strip() or None,
    }
    if is_teknik(user):
        payload = {
            "equipment_ownership": payload["equipment_ownership"],
            "vlan_id": payload["vlan_id"],
            "port_id": payload["port_id"],
            "assigned_ip": payload["assigned_ip"],
            "ip_source": payload["ip_source"],
            "ip_pool_id": payload["ip_pool_id"],
            "switch_name": payload["switch_name"],
            "pop_id": payload["pop_id"],
            "radius_username": payload["radius_username"],
            "tedarikci_devre_no": payload["tedarikci_devre_no"],
            "p2p_circuit_type": payload["p2p_circuit_type"],
            "b_ucu": payload["b_ucu"],
            "notes": payload["notes"],
            "changed_by": "teknik_ekip",
        }
    from system.auth.rbac import actor_snapshot

    payload.update(actor_snapshot(user))

    try:
        updated_sale = svc_sales.update_service(service_id, payload) or sale
        target_location_id = getattr(updated_sale, "location_id", None)

        await save_uploaded_document(
            db,
            upload=siparis_formu,
            customer_id=updated_sale.customer_id,
            doc_type="siparis_formu",
            scope="service",
            service_sale_id=updated_sale.id,
            location_id=target_location_id,
        )
        await save_uploaded_document(
            db,
            upload=servis_sozlesmesi,
            customer_id=updated_sale.customer_id,
            doc_type="servis_sozlesmesi",
            scope="service",
            service_sale_id=updated_sale.id,
            location_id=target_location_id,
        )
        db.commit()

        new_status = (getattr(updated_sale, "status", None) or resolved_status).strip()
        if new_status and new_status != previous_status:
            _notify_service_status_change(
                db=db,
                sale=updated_sale,
                old_status=previous_status,
                new_status=new_status,
                is_new=False,
            )

        return RedirectResponse(f"/services/{service_id}?saved=1", status_code=303)
    except ValueError as exc:
        db.rollback()
        customer = CustomerService(db).get(sale.customer_id)
        row = sale_dict(sale)
        row["customer_name"] = customer.otel_adi if customer else f"#{sale.customer_id}"
        row["musteri_no"] = (
            (customer.musteri_no or f"MST{customer.id:03d}")
            if customer
            else f"MST{sale.customer_id:03d}"
        )
        from system.domain.service_hierarchy import l1_capabilities

        return templates.TemplateResponse(
            request,
            "services/detail.html",
            {
                "sale": sale,
                "row": row,
                "customer": customer,
                "locations": svc_sales.list_locations_for_customer(sale.customer_id),
                "pops": PopRepository(db).list(only_active=True),
                "statuses": SERVICE_STATUSES,
                "next_status": next_forward_status(sale.status),
                "next_action": _next_lifecycle_action(sale, []),
                "catalog_options": _catalog_change_options(db, sale),
                "l1_caps": l1_capabilities(sale.l1_servis_adi),
                "commitments": COMMITMENT_OPTIONS,
                "saved": False,
                "error": str(exc),
                "can_mutate": can_mutate_service(user, sale),
                "can_edit": can_edit_installation(user, sale),
                "is_teknik": is_teknik(user),
                **_status_history_context(db, request, service_id),
                "title": f"Servis Detayı · #{service_id}",
            },
            status_code=400,
        )


@router.post("/services/{service_id}/transition")
def service_transition(
    request: Request,
    service_id: int,
    action: str = Form("status"),
    status: str = Form(""),
    changed_by: str = Form("acc_mnger"),
    status_note: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.auth.rbac import assert_lifecycle_actor, assert_service_mutate, actor_for_user, is_admin

    user = _page_user(request)
    svc_sales = ServiceSaleService(db)
    sale = svc_sales.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    try:
        assert_service_mutate(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    next_action = _next_lifecycle_action(sale, [])
    expected = (next_action or {}).get("actor") or "acc_mnger"
    try:
        assert_lifecycle_actor(user, str(expected))
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    actor = changed_by.strip() or actor_for_user(user)
    if not is_admin(user):
        actor = actor_for_user(user)
    try:
        kind = action.strip() or "status"
        if kind == "commercial_confirm":
            svc_sales.confirm_commercial_technical(service_id, changed_by=actor, actor=user)
        elif kind == "cancel_release":
            svc_sales.release_cancel_ips(service_id, changed_by=actor, actor=user)
        elif kind == "cancel_finalize":
            svc_sales.finalize_cancel(service_id, changed_by=actor, actor=user)
        else:
            from system.auth.rbac import actor_snapshot

            payload = {
                "status": status.strip(),
                "changed_by": actor,
                "status_note": status_note.strip() or None,
            }
            payload.update(actor_snapshot(user))
            svc_sales.update_service(service_id, payload)
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(f"/services/{service_id}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/services/{service_id}?saved=1", status_code=303)


@router.post("/services/{service_id}/commercial-change")
async def service_commercial_change(
    request: Request,
    service_id: int,
    kind: str = Form(...),
    new_speed: str = Form(...),
    new_price: str = Form(...),
    transition_date: str = Form(""),
    support_doc: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    from system.auth.rbac import assert_service_access, can_view_commercial
    from system.services.document_upload import save_uploaded_document

    user = _page_user(request)
    if not can_view_commercial(user):
        return _forbidden("Ticari değişiklik bu rol için kapalı.")
    svc = ServiceSaleService(db)
    sale = svc.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    try:
        assert_service_access(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    when = date.today()
    if transition_date.strip():
        try:
            when = date.fromisoformat(transition_date.strip()[:10])
        except ValueError:
            return RedirectResponse(f"/services/{service_id}?error={quote('Geçersiz tarih')}", status_code=303)
    try:
        if support_doc is not None and (support_doc.filename or "").strip():
            await save_uploaded_document(
                db,
                upload=support_doc,
                customer_id=sale.customer_id,
                doc_type=f"{kind.strip().lower()}_belgesi",
                scope="service",
                service_sale_id=sale.id,
                location_id=sale.location_id,
            )
        svc.apply_commercial_change(
            service_id,
            kind=kind.strip().lower(),
            new_speed=new_speed,
            new_price=new_price,
            transition_date=when,
            actor=user,
        )
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(f"/services/{service_id}?error={quote(str(exc))}", status_code=303)
    except Exception:
        db.rollback()
        return RedirectResponse(
            f"/services/{service_id}?error={quote('Ticari değişiklik kaydedilemedi')}",
            status_code=303,
        )
    return RedirectResponse(f"/services/{service_id}?saved=1#commercial-actions", status_code=303)


@router.post("/services/{service_id}/commercial-revert")
def service_commercial_revert(
    request: Request,
    service_id: int,
    db: Session = Depends(get_db),
):
    from system.auth.rbac import assert_service_access, can_view_commercial

    user = _page_user(request)
    if not can_view_commercial(user):
        return _forbidden("Ticari değişiklik bu rol için kapalı.")
    svc = ServiceSaleService(db)
    sale = svc.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    try:
        assert_service_access(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    try:
        svc.revert_commercial_change(service_id, actor=user)
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(f"/services/{service_id}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/services/{service_id}?saved=1#commercial-actions", status_code=303)


@router.post("/services/{service_id}/cancel")
async def service_cancel(
    request: Request,
    service_id: int,
    reason: str = Form(...),
    cancel_date: str = Form(""),
    support_doc: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    from system.auth.rbac import assert_service_access, can_view_commercial
    from system.services.document_upload import save_uploaded_document

    user = _page_user(request)
    if not can_view_commercial(user):
        return _forbidden("İptal işlemi bu rol için kapalı.")
    svc = ServiceSaleService(db)
    sale = svc.get(service_id)
    if not sale:
        return HTMLResponse("Hizmet bulunamadı", status_code=404)
    try:
        assert_service_access(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    when = date.today()
    if cancel_date.strip():
        try:
            when = date.fromisoformat(cancel_date.strip()[:10])
        except ValueError:
            return RedirectResponse(f"/services/{service_id}?error={quote('Geçersiz tarih')}", status_code=303)
    try:
        if support_doc is not None and (support_doc.filename or "").strip():
            await save_uploaded_document(
                db,
                upload=support_doc,
                customer_id=sale.customer_id,
                doc_type="iptal_belgesi",
                scope="service",
                service_sale_id=sale.id,
                location_id=sale.location_id,
            )
        svc.cancel_service(service_id, reason=reason, cancel_on=when, actor=user)
    except ValueError as exc:
        db.rollback()
        return RedirectResponse(f"/services/{service_id}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/services/{service_id}?saved=1#commercial-actions", status_code=303)

    
@router.post("/services/{service_id}/radius")
def service_radius_save(
    request: Request,
    service_id: int,
    radius_username: str = Form(""),
    pop_id: str = Form(""),
    hat_no: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.services.radius_service import RadiusService
    from system.auth.rbac import assert_service_mutate

    user = _page_user(request)
    sale = ServiceSaleService(db).get(service_id)
    try:
        assert_service_mutate(db, user, sale)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))

    try:
        svc = RadiusService(db)
        svc.attach_to_service(service_id, radius_username or None, int(pop_id) if pop_id else None)
        if hat_no:
            ServiceSaleService(db).update_service(service_id, {"hat_no": hat_no})
        svc.sync_aaa(service_id)
        sale = ServiceSaleService(db).get(service_id)
        customer = CustomerService(db).get(sale.customer_id)
        return RedirectResponse(_customer_page_url(customer) if customer else "/customers", status_code=303)
    except ValueError as exc:
        sale = ServiceSaleService(db).get(service_id)
        return templates.TemplateResponse(
            request,
            "services/radius.html",
            {
                "sale": sale,
                "users": [],
                "pops": PopRepository(db).list(only_active=True),
                "title": f"RADIUS · Hizmet #{service_id}",
                "error": str(exc),
            },
            status_code=400,
        )


@router.get("/finance", response_class=HTMLResponse)
def finance_home(request: Request, db: Session = Depends(get_db)):
    from system.services.finance_service import FinanceService

    names = _customer_name_map(db)
    codes = _customer_code_map(db)
    sales_rows = _enrich_rows(_all_sales(db, _page_user(request)), names, codes)

    try:
        svc = FinanceService(db)
        ServiceSaleService(db).ensure_billing_invoices()
        balances, invoices, products = svc.balances(), svc.list_invoices()[:50], svc.list_products()
        public_ids = _customer_public_map(db)
        for row in balances:
            row["customer_public_id"] = public_ids.get(row.get("customer_id"))
    except Exception:
        balances, invoices, products = [], [], []

    return templates.TemplateResponse(
        request,
        "finance/index.html",
        {
            "balances": balances,
            "invoices": invoices,
            "products": products,
            "sales": sales_rows,
            "title": "Finans",
        },
    )


from sqlalchemy import text
@router.post("/finance/invoices/{invoice_id}/pay")
def mark_invoice_as_paid(invoice_id: int, db: Session = Depends(get_db)):
    try:
        # 1. Fetch the invoice details to get customer_id, amount, and currency
        invoice_query = text("SELECT id, customer_id, amount, currency, description FROM financial_invoices WHERE id = :id")
        invoice = db.execute(invoice_query, {"id": invoice_id}).mappings().first()

        if invoice:
            # 2. Update the invoice status to ONAYLANDI
            db.execute(
                text("UPDATE financial_invoices SET status = :status WHERE id = :id"),
                {"status": "ONAYLANDI", "id": invoice_id}
            )

            # 3. Insert into financial_transactions with all required columns matching your table schema
            db.execute(
                text("""
                    INSERT INTO financial_transactions 
                    (type, customer_id, invoice_id, amount, currency, transaction_date, payment_method, description, created_at)
                    VALUES 
                    (:type, :customer_id, :invoice_id, :amount, :currency, NOW(), :payment_method, :description, NOW())
                """),
                {
                    "type": "INCOME",  # Adjust if your app uses 'COLLECTION' or 'TAHSILAT'
                    "customer_id": invoice["customer_id"],
                    "invoice_id": invoice["id"],
                    "amount": invoice["amount"],
                    "currency": invoice["currency"] or "TRY",
                    "payment_method": "CASH",
                    "description": f"Fatura #{invoice_id} Tahsilatı"
                }
            )
            
            db.commit()
            print(f"--- ÖDENDİ VE KASA KAYDI BAŞARILI: ID {invoice_id} ---")
            
    except Exception as e:
        db.rollback()
        print(f"Ödeme onay ve kasa kayıt hatası: {e}")
        
    return RedirectResponse(url="/finance/invoices", status_code=303)


@router.post("/finance/invoices/{invoice_id}/cancel")
def cancel_invoice(invoice_id: int, db: Session = Depends(get_db)):
    try:
        result = db.execute(
            text("UPDATE financial_invoices SET status = :status WHERE id = :id"),
            {"status": "İPTAL EDİLDİ", "id": invoice_id}
        )
        db.commit()
        print(f"--- İPTAL GÜNCELLEMESİ: {result.rowcount} satır güncellendi (ID: {invoice_id}) ---")
    except Exception as e:
        db.rollback()
        print(f"İptal hatası: {e}")
        
    return RedirectResponse(url="/finance/invoices", status_code=303)



@router.get("/finance/invoices", response_class=HTMLResponse)
def finance_invoices(request: Request, db: Session = Depends(get_db)):
    from system.services.finance_service import FinanceService

    names = _customer_name_map(db)
    codes = _customer_code_map(db)
    sales_rows = _enrich_rows(_all_sales(db, _page_user(request)), names, codes)

    try:
        ServiceSaleService(db).ensure_billing_invoices()
        invoices = FinanceService(db).list_invoices()
    except Exception:
        invoices = []

    return templates.TemplateResponse(
        request,
        "finance/invoices.html",
        {
            "invoices": invoices,
            "sales": sales_rows,
            "title": "Faturalar",
        },
    )


@router.get("/finance/invoices/new", response_class=HTMLResponse)
def finance_invoice_new(request: Request, db: Session = Depends(get_db)):
    from system.services.finance_service import FinanceService

    try:
        svc = FinanceService(db)
        products = svc.list_products()
        saved_prices = svc.get_catalog_prices() # Katalog fiyatlarını çekiyoruz
    except Exception:
        products = []
        saved_prices = {}

    return templates.TemplateResponse(
        request,
        "finance/invoice_form.html",
        {
            "customers": CustomerService(db).list_customers(),
            "products": products,
            "prices": saved_prices, # Şablona aktarıyoruz
            "error": None,
            "title": "Yeni Fatura",
        },
    )

@router.post("/finance/invoices/new")
def finance_invoice_create(
    request: Request,
    customer_id: int = Form(...),
    issue_date: str = Form(...),
    due_date: str = Form(...),
    product_name: str = Form(...),
    unit_price: str = Form(...),
    quantity: str = Form("1"),
    vat_rate: str = Form("20"),
    description: str = Form(""),
    service_type: str = Form("hotspot"),
    sozlesme_suresi: str = Form("1 Yıl"),
    sozlesme_no: str = Form(""),
    contract_durum: str = Form("onaylandı"),
    db: Session = Depends(get_db),
):
    from system.services.finance_service import FinanceService

    try:
        raw_price = str(unit_price or "").strip()
        if "," in raw_price and "." in raw_price:
            raw_price = raw_price.replace(".", "").replace(",", ".")
        elif "," in raw_price:
            raw_price = raw_price.replace(",", ".")
        clean_price = float(raw_price)
        clean_qty = float(quantity or 1)

        FinanceService(db).create_invoice(
            {
                "customer_id": customer_id,
                "issue_date": issue_date,
                "due_date": due_date,
                "description": description or None,
                "items": [
                    {
                        "product_name": product_name,
                        "unit_price": clean_price,
                        "quantity": clean_qty,
                        "vat_rate": int(vat_rate or 20),
                    }
                ],
            }
        )

        return RedirectResponse("/finance/invoices", status_code=303)
    except ValueError as exc:
        from system.services.finance_service import FinanceService

        try:
            svc = FinanceService(db)
            products = svc.list_products()
            saved_prices = svc.get_catalog_prices()
        except Exception:
            products = []
            saved_prices = {}

        return templates.TemplateResponse(
            request,
            "finance/invoice_form.html",
            {
                "customers": CustomerService(db).list_customers(),
                "products": products,
                "prices": saved_prices,
                "error": str(exc),
                "title": "Yeni Fatura",
            },
            status_code=400,
        )

    
@router.get("/finance/products", response_class=HTMLResponse)
def finance_catalog(request: Request, db: Session = Depends(get_db)):
    from system.services.finance_service import FinanceService
    
    try:
        saved_prices = FinanceService(db).get_catalog_prices()
    except Exception:
        saved_prices = {}

    from system.auth.rbac import can_manage_catalog

    return templates.TemplateResponse(
        request,
        "finance/products.html", # <-- Match your actual HTML file name here (e.g., products.html)
        {
            "prices": saved_prices,
            "catalog_readonly": not can_manage_catalog(_page_user(request)),
            "title": "Ürün ve Fiyat Kataloğu",
            "error": None
        },
    )


@router.post("/finance/products")
def finance_product_create(
    name: str = Form(...),
    price: str = Form(...),
    currency: str = Form("TRY"),
    vat_rate: str = Form("20"),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.services.finance_service import FinanceService

    FinanceService(db).create_product(
        {
            "name": name,
            "price": float(price),
            "currency": currency,
            "vat_rate": int(vat_rate or 20),
            "description": description or None,
        }
    )
    return RedirectResponse("/finance/products", status_code=303)


@router.get("/finance/kasa", response_class=HTMLResponse)
def finance_kasa(request: Request, db: Session = Depends(get_db)):
    from system.services.finance_service import FinanceService

    try:
        transactions = FinanceService(db).list_transactions()[:100]
    except Exception:
        transactions = []
    return templates.TemplateResponse(
        request,
        "finance/kasa.html",
        {
            "transactions": transactions,
            "customers": CustomerService(db).list_customers(),
            "title": "Kasa / Tahsilat",
            "error": None,
        },
    )


@router.post("/finance/kasa")
def finance_collection(
    customer_id: int = Form(...),
    amount: str = Form(...),
    payment_method: str = Form("CASH"),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    from system.services.finance_service import FinanceService

    FinanceService(db).create_collection(
        {
            "customer_id": customer_id,
            "amount": float(amount),
            "payment_method": payment_method,
            "description": description or None,
        }
    )
    return RedirectResponse("/finance/kasa", status_code=303)


@router.get("/iss", response_class=HTMLResponse)
def iss_page(request: Request, view: str | None = None):
    return RedirectResponse("/btk?tab=abone" + ("&view=ozet" if view == "ozet" else ""), status_code=303)

@router.post("/finance/catalog/save")
async def save_catalog_prices(request: Request, db: Session = Depends(get_db)):
    form_data = await request.form()
    from system.services.finance_service import FinanceService
    
    try:
        FinanceService(db).save_catalog_prices(dict(form_data))
        return RedirectResponse("/finance/products", status_code=303)
    except Exception as exc:
        print(f"Kayıt hatası: {exc}")
        return RedirectResponse("/finance/products", status_code=303)

    

@router.get("/btk", response_class=HTMLResponse)
def btk_page(
    request: Request,
    tab: str | None = None,
    q: str | None = None,
    log_type: str | None = None,
    db: Session = Depends(get_db),
):
    from data.models.ip_block import IpBlock
    from system.services.btk_directory_service import list_abone_rows
    from system.services.btk_log_service import BtkLogService

    active = (tab or "abone").strip().lower()
    if active not in {"abone", "oturum", "logs", "ipblok"}:
        active = "abone"

    svc = BtkLogService()
    try:
        operations = svc.list_operations(80)
    except Exception:
        operations = []
    if log_type:
        operations = [o for o in operations if (o.get("log_type") or "") == log_type]
    if q and active == "logs":
        ql = q.casefold()
        operations = [o for o in operations if ql in str(o.get("file_name") or "").casefold()]

    try:
        abone_rows = list_abone_rows(db, q if active == "abone" else None)
    except Exception:
        abone_rows = []

    range_label = (request.query_params.get("range") or "Son 1 saat").strip()
    hours_map = {
        "Son 1 saat": 1,
        "Son 2 saat": 2,
        "Son 6 saat": 6,
        "Son 12 saat": 12,
        "Son 24 saat": 24,
    }
    session_status = request.query_params.get("session_status")
    session_user = request.query_params.get("user")
    try:
        oturum_rows = svc.list_oturum_rows(
            hours_map.get(range_label, 1),
            session_status=session_status,
            user=session_user,
            q=q if active == "oturum" else None,
        )
    except Exception:
        oturum_rows = []

    ip_blocks = []
    try:
        ip_blocks = list(db.scalars(select(IpBlock).order_by(IpBlock.id.desc())).all())
        if q and active == "ipblok":
            ql = q.casefold()
            ip_blocks = [
                block
                for block in ip_blocks
                if ql
                in " ".join(
                    str(getattr(block, field) or "")
                    for field in ("operator", "ip_start", "ip_end", "usage_location")
                ).casefold()
            ]
    except Exception:
        ip_blocks = []

    return templates.TemplateResponse(
        request,
        "btk/index.html",
        {
            "tab": active,
            "q": q or "",
            "log_type": log_type or "",
            "operations": operations,
            "abone_rows": abone_rows,
            "oturum_rows": oturum_rows,
            "ip_blocks": ip_blocks,
            "range_label": range_label,
            "session_status": session_status or "Tümü",
            "title": "BTK İşlemleri",
        },
    )


@router.post("/btk/ip-blocks")
async def btk_ip_block_create(request: Request, db: Session = Depends(get_db)):
    from datetime import datetime

    from data.models.ip_block import IpBlock

    form = await request.form()
    start = str(form.get("allocation_start_date") or "").strip()
    end = str(form.get("allocation_end_date") or "").strip()
    block = IpBlock(
        operator=str(form.get("operator") or "").strip() or None,
        ip_start=str(form.get("ip_start") or "").strip() or None,
        ip_end=str(form.get("ip_end") or "").strip() or None,
        service_type=int(form.get("service_type") or 0),
        nat_application=int(form.get("nat_application") or 0),
        allocation_start_date=datetime.fromisoformat(start) if start else datetime.now(),
        allocation_end_date=datetime.fromisoformat(end) if end else None,
        ip_block_type=str(form.get("ip_block_type") or "S").strip() or "S",
        usage_location=str(form.get("usage_location") or "").strip() or None,
    )
    db.add(block)
    db.commit()
    from system.services.master_data_service import MasterDataService

    MasterDataService(db).sync_ip_pool_with_btk_blocks()
    return RedirectResponse("/btk?tab=ipblok", status_code=303)


@router.get("/btk/logs/{operation_id}/download")
def btk_log_download(operation_id: int, db: Session = Depends(get_db)):
    from pathlib import Path

    from fastapi.responses import FileResponse
    from system.services.btk_log_service import BtkLogService

    rows = BtkLogService().list_operations(500)
    match = next((row for row in rows if int(row.get("id") or 0) == operation_id), None)
    path = Path(str((match or {}).get("file_path") or ""))
    if not match or not path.is_file():
        return HTMLResponse("Log dosyası bulunamadı", status_code=404)
    return FileResponse(path, filename=path.name)


@router.get("/btk/export/ip-block")
def btk_ip_block_export():
    from fastapi.responses import Response
    from system.workers.btk_ipblock import generate_ip_block_log

    generated = generate_ip_block_log()
    return Response(
        content=generated["content"],
        media_type="application/gzip",
        headers={"Content-Disposition": f"attachment; filename={generated['fileName']}"},
    )


@router.get("/admin/users", response_class=HTMLResponse)
def admin_users(request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import require_admin
    from system.services.master_data_service import MasterDataService
    from system.services.user_service import UserService

    user = _page_user(request)
    try:
        require_admin(user)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    users = UserService(db)
    users.ensure_schema()
    master = MasterDataService(db)
    master.ensure_schema()
    sales = _all_sales(db)
    all_users = users.list_users()
    tab = (request.query_params.get("tab") or "all").strip().lower()
    pending_count = sum(1 for row in all_users if not row.get("is_active"))
    filtered = all_users
    if tab == "admin":
        filtered = [row for row in all_users if row.get("role_code") == "admin" or row.get("role_id") == 1]
    elif tab == "manager":
        filtered = [row for row in all_users if row.get("role_code") == "acc_mnger" or row.get("role_id") == 3]
    elif tab == "partners":
        filtered = [row for row in all_users if row.get("role_code") == "partner" or row.get("role_id") == 2]
    elif tab == "teknik":
        filtered = [row for row in all_users if row.get("role_code") == "teknik_ekip" or row.get("role_id") == 4]
    elif tab == "pending":
        filtered = [row for row in all_users if not row.get("is_active")]
    from data.models.user import UserRole
    from sqlalchemy import select

    roles = list(db.scalars(select(UserRole).order_by(UserRole.id)).all())
    return templates.TemplateResponse(
        request,
        "admin/users.html",
        {
            "title": "Kullanıcılar",
            "users": filtered,
            "all_users": all_users,
            "tab": tab,
            "pending_count": pending_count,
            "roles": roles,
            "partners": master.list_partners(),
            "account_managers": master.list_account_managers(),
            "services": sales,
            "error": request.query_params.get("error"),
            "saved": request.query_params.get("saved") == "1",
        },
    )


@router.post("/admin/users")
async def admin_users_save(request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import require_admin
    from system.services.user_service import UserService

    actor = _page_user(request)
    try:
        require_admin(actor)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    form = await request.form()
    record_raw = str(form.get("record_id") or "").strip()
    record_id = int(record_raw) if record_raw.isdigit() else None
    partner_raw = str(form.get("partner_id") or "").strip()
    manager_raw = str(form.get("account_manager_id") or "").strip()
    role_raw = str(form.get("role_id") or "").strip()
    service_ids = [int(value) for value in form.getlist("teknik_service_ids") if str(value).isdigit()]
    role_code = str(form.get("role_code") or "")
    try:
        UserService(db).save_user(
            actor=actor,
            record_id=record_id,
            username=str(form.get("username") or ""),
            full_name=str(form.get("full_name") or ""),
            email=str(form.get("email") or ""),
            role_code=role_code,
            role_id=int(role_raw) if role_raw.isdigit() else None,
            partner_id=int(partner_raw) if partner_raw.isdigit() else None,
            account_manager_id=int(manager_raw) if manager_raw.isdigit() else None,
            password=str(form.get("password") or ""),
            is_active="is_active" in form,
            teknik_service_ids=service_ids if role_code == "teknik_ekip" or role_raw == "4" else None,
        )
    except ValueError as exc:
        tab = str(form.get("tab") or "all")
        return RedirectResponse(f"/admin/users?tab={quote(tab)}&error={quote(str(exc))}", status_code=303)
    tab = str(form.get("tab") or "all")
    return RedirectResponse(f"/admin/users?tab={quote(tab)}&saved=1", status_code=303)


@router.post("/admin/users/{user_id}/password")
async def admin_users_password(user_id: int, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import require_admin
    from system.services.user_service import UserService

    actor = _page_user(request)
    try:
        require_admin(actor)
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    form = await request.form()
    try:
        UserService(db).reset_password(
            actor=actor,
            user_id=user_id,
            password=str(form.get("password") or ""),
            email=str(form.get("email") or ""),
        )
    except ValueError as exc:
        return RedirectResponse(f"/admin/users?error={quote(str(exc))}", status_code=303)
    return RedirectResponse("/admin/users?saved=1", status_code=303)


@router.get("/admin/masters", response_class=HTMLResponse)
def admin_masters(request: Request, db: Session = Depends(get_db)):
    from data.repositories.pop_repo import PopRepository
    from system.auth.rbac import require_admin
    from system.services.master_data_service import MasterDataService

    try:
        require_admin(_page_user(request))
    except HTTPException as exc:
        return _forbidden(str(exc.detail))
    master = MasterDataService(db)
    master.ensure_schema()
    pool = master.split_ip_pool()
    return templates.TemplateResponse(
        request,
        "admin/masters.html",
        {
            "title": "Yönetim",
            "account_managers": master.list_account_managers(),
            "partners": master.list_partners(),
            "providers": master.list_providers(),
            "pops": PopRepository(db).list(),
            "ip_pool": master.list_ip_pool(),
            "ip_pool_open": pool["open"],
            "ip_pool_closed": pool["closed"],
            "error": request.query_params.get("error"),
        },
    )


@router.post("/admin/masters")
async def admin_masters_save(request: Request, db: Session = Depends(get_db)):
    from data.repositories.pop_repo import PopRepository
    from system.services.master_data_service import MasterDataService

    form = await request.form()
    kind = (form.get("kind") or "").strip()
    record_raw = (form.get("record_id") or "").strip()
    record_id = int(record_raw) if record_raw.isdigit() else None
    active = "active" in form
    master = MasterDataService(db)
    master.ensure_schema()
    try:
        if kind == "account_manager":
            master.save_account_manager(
                record_id=record_id,
                full_name=str(form.get("full_name") or ""),
                email=str(form.get("email") or ""),
                active=active if "active" in form else True,
            )
        elif kind == "partner":
            master.save_partner(
                record_id=record_id,
                name=str(form.get("name") or ""),
                active=active if "active" in form else True,
            )
        elif kind == "provider":
            master.save_provider(
                record_id=record_id,
                code=str(form.get("code") or ""),
                name=str(form.get("name") or ""),
                active=active if "active" in form else True,
            )
        elif kind == "pop":
            payload = {
                "pop_kodu": (form.get("pop_kodu") or "").strip(),
                "pop_adi": (form.get("pop_adi") or "").strip(),
                "il": (form.get("il") or "").strip() or None,
                "durum": (form.get("durum") or "aktif").strip() or "aktif",
            }
            repo = PopRepository(db)
            if record_id:
                repo.update(record_id, payload)
            else:
                repo.create(payload)
        elif kind == "ip_pool":
            master.save_ip_pool(
                record_id=record_id,
                address=str(form.get("address") or ""),
                status=str(form.get("status") or "available"),
                notes=str(form.get("notes") or ""),
            )
        else:
            raise ValueError("Bilinmeyen kayıt türü.")
    except ValueError as exc:
        return RedirectResponse(f"/admin/masters?error={quote(str(exc))}", status_code=303)
    anchor = "#ip" if kind == "ip_pool" else f"#{kind or 'ip'}"
    return RedirectResponse(f"/admin/masters{anchor}", status_code=303)


@router.post("/admin/ip-pool/{pool_id}/status")
async def ip_pool_set_status(pool_id: int, request: Request, db: Session = Depends(get_db)):
    from system.services.master_data_service import MasterDataService

    if "application/json" in (request.headers.get("content-type") or ""):
        body = await request.json()
    else:
        body = dict(await request.form())
    try:
        row = MasterDataService(db).set_ip_status(pool_id, str(body.get("status") or ""))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse(
        {
            "ok": True,
            "id": row.id,
            "status": row.status,
            "service_sale_id": row.service_sale_id,
        }
    )


@router.get("/contracts", response_class=HTMLResponse)
def contracts_page(
    request: Request,
    q: str = "",
    type: str = "",
    status: str = "",
    page: int = 1,
    db: Session = Depends(get_db),
):
    from visuals.helpers import money

    names = _customer_name_map(db)
    rows = _enrich_rows(_all_sales(db, _page_user(request)), names)
    today = date.today()
    prepared = []
    for row in rows:
        end = row.get("sozlesme_bitis_tarihi")
        if hasattr(end, "toordinal"):
            row["days_left"] = (end - today).days
        else:
            row["days_left"] = None
        start = row.get("sozlesme_baslangic_tarihi")
        row["baslangic_label"] = start.isoformat() if hasattr(start, "isoformat") else (start or "—")
        row["money"] = money(row.get("fiyat"), row.get("para_birimi") or "TL")
        prepared.append(row)

    query = q.strip().casefold()
    type_key = type.strip().casefold()
    status_key = status.strip().casefold()
    filtered = []
    for row in prepared:
        if type_key and type_key not in (row.get("service_type") or "").casefold():
            continue
        if status_key and status_key not in (row.get("status") or "").casefold():
            continue
        if query:
            blob = " ".join(
                str(row.get(key) or "")
                for key in ("customer_name", "sozlesme_no", "internet_hiz", "paket_adi", "musteri_no", "id")
            ).casefold()
            if query not in blob:
                continue
        filtered.append(row)

    page_size = 40
    page = max(1, page)
    total = len(filtered)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start_i = (page - 1) * page_size
    return templates.TemplateResponse(
        request,
        "contracts/list.html",
        {
            "rows": filtered[start_i : start_i + page_size],
            "q": q,
            "type": type,
            "status": status,
            "page": page,
            "pages": pages,
            "total": total,
            "title": "Sözleşmeler",
        },
    )


@router.get("/kilavuz", response_class=HTMLResponse)
def usage_guide(request: Request):
    from system.auth.rbac import is_admin, is_manager, is_teknik

    user = _page_user(request)
    if not (is_admin(user) or is_manager(user) or is_teknik(user)):
        return _forbidden("Kullanım kılavuzu bu rol için kapalı.")
    if is_admin(user):
        guide_role = "admin"
    elif is_manager(user):
        guide_role = "manager"
    else:
        guide_role = "teknik"
    return templates.TemplateResponse(
        request,
        "guide/index.html",
        {
            "title": "Kullanım Kılavuzu",
            "guide_role": guide_role,
        },
    )

