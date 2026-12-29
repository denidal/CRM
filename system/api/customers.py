from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from data.config.db import get_db
from system.domain.customer_identity import DuplicateCustomerNameError
from system.services.customer_service import CustomerService
from system.services.service_sale_service import ServiceSaleService
from system.services.tckn_lookup import lookup_tckn

router = APIRouter()


class CustomerBody(BaseModel):
    otel_adi: str
    firma_unvan: str | None = None
    is_international: bool | None = False
    otel_adres: str | None = None
    il: str | None = None
    ilce: str | None = None
    mahalle: str | None = None
    sokak_cadde: str | None = None
    dis_kapi_no: str | None = None
    ic_kapi_no: str | None = None
    adres_kodu: str | None = None
    irtibat_yetkili_email: str | None = None
    irtibat_yetkili_telefon: str | None = None
    abone_email: str | None = None
    tesis_telefon: str | None = None
    yetkili_kisi: str | None = None
    yetkili_adi: str | None = None
    yetkili_soyadi: str | None = None
    tc_kimlik_no: str | None = None
    kimlik_seri_no: str | None = None
    musteri_tipi: str | None = None
    abone_uyruk: str | None = None
    abone_kimlik_tipi: str | None = None
    abone_kimlik_aidiyeti: str | None = None
    vergi_dairesi: str | None = None
    vergi_no: str | None = None
    faturalama_adresi: str | None = None
    faturalama_para_birimi: str | None = "TL"
    odeme_vade_suresi: str | None = None
    finans_ad_soyad: str | None = None
    finans_kimlik_no: str | None = None
    finans_kimlik_tipi: str | None = None
    finans_kimlik_belge_no: str | None = None
    finans_dogum_tarihi: str | None = None
    finans_email: str | None = None
    finans_telefon: str | None = None
    finans_yabanci: bool | None = False
    teknik_ad_soyad: str | None = None
    teknik_kimlik_no: str | None = None
    teknik_kimlik_tipi: str | None = None
    teknik_kimlik_belge_no: str | None = None
    teknik_dogum_tarihi: str | None = None
    teknik_email: str | None = None
    teknik_telefon: str | None = None
    teknik_yabanci: bool | None = False
    imza_ad_soyad: str | None = None
    imza_kimlik_no: str | None = None
    imza_kimlik_tipi: str | None = None
    imza_kimlik_belge_no: str | None = None
    imza_dogum_tarihi: str | None = None
    imza_email: str | None = None
    imza_telefon: str | None = None
    imza_yabanci: bool | None = False
    imza_evrak_gecerlilik_tarihi: str | None = None
    gonderilen_sozlesme_adi: str | None = None
    gonderilen_sozlesme_tarihi: str | None = None
    gonderilen_sozlesme_notu: str | None = None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _customer_dict(c) -> dict[str, Any]:
    services = getattr(c, "service_sales", []) or []
    addresses = getattr(c, "addresses", []) or []
    return {
        "id": c.id,
        "musteri_no": c.musteri_no,
        "otel_adi": c.otel_adi,
        "firma_unvan": c.firma_unvan,
        "is_international": bool(getattr(c, "is_international", False)),
        "otel_adres": c.otel_adres,
        "il": c.il,
        "ilce": c.ilce,
        "mahalle": c.mahalle,
        "sokak_cadde": c.sokak_cadde,
        "dis_kapi_no": c.dis_kapi_no,
        "ic_kapi_no": c.ic_kapi_no,
        "adres_kodu": c.adres_kodu,
        "posta_kodu": c.posta_kodu,
        "irtibat_yetkili_email": c.irtibat_yetkili_email,
        "irtibat_yetkili_telefon": c.irtibat_yetkili_telefon,
        "abone_email": c.abone_email,
        "tesis_telefon": c.tesis_telefon,
        "yetkili_kisi": c.yetkili_kisi,
        "yetkili_adi": c.yetkili_adi,
        "yetkili_soyadi": c.yetkili_soyadi,
        "tc_kimlik_no": c.tc_kimlik_no,
        "kimlik_seri_no": c.kimlik_seri_no,
        "musteri_tipi": c.musteri_tipi,
        "abone_uyruk": c.abone_uyruk,
        "abone_kimlik_tipi": c.abone_kimlik_tipi,
        "abone_kimlik_aidiyeti": c.abone_kimlik_aidiyeti,
        "vergi_dairesi": c.vergi_dairesi,
        "vergi_no": c.vergi_no,
        "faturalama_adresi": getattr(c, "faturalama_adresi", None),
        "faturalama_para_birimi": getattr(c, "faturalama_para_birimi", None) or "TL",
        "odeme_vade_suresi": getattr(c, "odeme_vade_suresi", None),
        "finans_ad_soyad": getattr(c, "finans_ad_soyad", None),
        "finans_kimlik_no": getattr(c, "finans_kimlik_no", None),
        "finans_kimlik_tipi": getattr(c, "finans_kimlik_tipi", None),
        "finans_kimlik_belge_no": getattr(c, "finans_kimlik_belge_no", None),
        "finans_dogum_tarihi": _iso(getattr(c, "finans_dogum_tarihi", None)),
        "finans_email": getattr(c, "finans_email", None),
        "finans_telefon": getattr(c, "finans_telefon", None),
        "finans_yabanci": bool(getattr(c, "finans_yabanci", False)),
        "teknik_ad_soyad": getattr(c, "teknik_ad_soyad", None),
        "teknik_kimlik_no": getattr(c, "teknik_kimlik_no", None),
        "teknik_kimlik_tipi": getattr(c, "teknik_kimlik_tipi", None),
        "teknik_kimlik_belge_no": getattr(c, "teknik_kimlik_belge_no", None),
        "teknik_dogum_tarihi": _iso(getattr(c, "teknik_dogum_tarihi", None)),
        "teknik_email": getattr(c, "teknik_email", None),
        "teknik_telefon": getattr(c, "teknik_telefon", None),
        "teknik_yabanci": bool(getattr(c, "teknik_yabanci", False)),
        "imza_ad_soyad": getattr(c, "imza_ad_soyad", None),
        "imza_kimlik_no": getattr(c, "imza_kimlik_no", None),
        "imza_kimlik_tipi": getattr(c, "imza_kimlik_tipi", None),
        "imza_kimlik_belge_no": getattr(c, "imza_kimlik_belge_no", None),
        "imza_dogum_tarihi": _iso(getattr(c, "imza_dogum_tarihi", None)),
        "imza_email": getattr(c, "imza_email", None),
        "imza_telefon": getattr(c, "imza_telefon", None),
        "imza_yabanci": bool(getattr(c, "imza_yabanci", False)),
        "imza_evrak_gecerlilik_tarihi": _iso(getattr(c, "imza_evrak_gecerlilik_tarihi", None)),
        "gonderilen_sozlesme_adi": getattr(c, "gonderilen_sozlesme_adi", None),
        "gonderilen_sozlesme_tarihi": _iso(getattr(c, "gonderilen_sozlesme_tarihi", None)),
        "gonderilen_sozlesme_notu": getattr(c, "gonderilen_sozlesme_notu", None),
        "durum": c.durum,
        "address_count": len(addresses),
        "addresses": [
            {
                "id": a.id,
                "label": a.label,
                "otel_adres": a.otel_adres,
                "il": a.il,
                "ilce": a.ilce,
                "mahalle": a.mahalle,
                "sokak_cadde": a.sokak_cadde,
                "dis_kapi_no": a.dis_kapi_no,
                "ic_kapi_no": a.ic_kapi_no,
                "adres_kodu": a.adres_kodu,
                "posta_kodu": a.posta_kodu,
                "is_primary": a.is_primary,
            }
            for a in addresses
        ],
        "service_count": len(services),
        "services": [
            {
                "id": s.id,
                "service_type": s.service_type,
                "status": s.status,
                "pop_kodu": s.pop_kodu,
                "radius_username": s.radius_username,
                "hat_no": s.hat_no,
                "paket_adi": s.paket_adi,
                "internet_hiz": s.internet_hiz,
                "fiyat": float(s.fiyat) if s.fiyat is not None else None,
                "para_birimi": s.para_birimi,
                "sozlesme_no": s.sozlesme_no,
            }
            for s in services
        ],
    }


def _raise_customer_error(exc: Exception) -> None:
    if isinstance(exc, DuplicateCustomerNameError):
        raise HTTPException(409, str(exc)) from exc
    raise HTTPException(400, str(exc)) from exc


@router.get("/customers")
def list_customers(request: Request, q: str | None = None, db: Session = Depends(get_db)):
    from system.auth.rbac import session_user, visible_customer_ids

    user = session_user(request)
    rows = CustomerService(db).list_customers(q=q)
    allowed = visible_customer_ids(db, user)
    if allowed is not None:
        rows = [c for c in rows if c.id in allowed]
    return {"success": True, "data": [_customer_dict(c) for c in rows]}


@router.get("/customers/tckn-lookup")
def tckn_lookup(request: Request, tckn: str = Query("")):
    from system.auth.rbac import session_user

    session_user(request)
    return {"success": True, "data": lookup_tckn(tckn)}


@router.get("/customers/{customer_id}")
def get_customer(customer_id: int, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_customer_access, session_user

    assert_customer_access(db, session_user(request), customer_id)
    c = CustomerService(db).get(customer_id)
    if not c:
        raise HTTPException(404, "Müşteri bulunamadı")
    return {"success": True, "customer": _customer_dict(c)}


@router.post("/customers")
def create_customer(body: CustomerBody, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import apply_created_customer_scope, can_create_customer, session_user

    user = session_user(request)
    if not can_create_customer(user):
        raise HTTPException(403, "Müşteri oluşturma bu rol için kapalı.")
    try:
        c = CustomerService(db).create(body.model_dump())
        apply_created_customer_scope(db, user, c)
        return {"success": True, "customer": _customer_dict(c)}
    except (DuplicateCustomerNameError, ValueError) as exc:
        _raise_customer_error(exc)


@router.put("/customers/{customer_id}")
def update_customer(customer_id: int, body: CustomerBody, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_customer_access, session_user

    assert_customer_access(db, session_user(request), customer_id)
    try:
        c = CustomerService(db).update(customer_id, body.model_dump())
        return {"success": True, "customer": _customer_dict(c)}
    except (DuplicateCustomerNameError, ValueError) as exc:
        _raise_customer_error(exc)


@router.get("/customers/{customer_id}/services")
def list_customer_services(customer_id: int, db: Session = Depends(get_db)):
    rows = ServiceSaleService(db).list_for_customer(customer_id)
    return {
        "success": True,
        "data": [
            {
                "id": s.id,
                "customer_id": s.customer_id,
                "service_type": s.service_type,
                "status": s.status,
                "pop_id": s.pop_id,
                "pop_kodu": s.pop_kodu,
                "radius_username": s.radius_username,
                "hat_no": s.hat_no,
                "paket_adi": s.paket_adi,
                "internet_hiz": s.internet_hiz,
                "fiyat": float(s.fiyat) if s.fiyat is not None else None,
                "para_birimi": s.para_birimi,
                "sozlesme_no": s.sozlesme_no,
            }
            for s in rows
        ],
    }
