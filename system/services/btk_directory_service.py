"""Keep BTK abone rehber / hareket rows aligned with CRM services."""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from data.models.btk import BtkAboneHareket, BtkAboneRehber
from data.models.customer import Customer
from data.models.service_sale import ServiceSale
from data.repositories.iss_repo import IssRepository
from data.repositories.service_repo import ServiceSaleRepository
from system.domain.circuit_number import luhn_is_valid, next_circuit_number
from system.domain.status_flow import canonical_status

OPERATOR_KOD = os.getenv("OPERATOR_KOD", "810")


def _hat_status(sale: ServiceSale) -> tuple[str, str]:
    status = canonical_status(sale.status)
    if status == "iptal":
        return "I", "IPTAL"
    if status == "faturalama":
        return "A", "AKTIF"
    return "A", "AKTIF"


def ensure_sale_circuit(db: Session, sale: ServiceSale) -> str:
    current = (sale.hat_no or "").strip()
    if current and luhn_is_valid(current):
        return current
    existing = ServiceSaleRepository(db).existing_hat_nos() | IssRepository(db).existing_hat_nos()
    sale.hat_no = next_circuit_number(existing)
    db.add(sale)
    db.flush()
    return sale.hat_no


def _rehber_payload(customer: Customer, sale: ServiceSale, hat_no: str) -> dict[str, Any]:
    hat_durum, hat_kod = _hat_status(sale)
    return {
        "OPERATOR_KOD": OPERATOR_KOD,
        "MUSTERI_ID": customer.id,
        "HAT_NO": hat_no,
        "HAT_DURUM": hat_durum,
        "HAT_DURUM_KODU": hat_kod,
        "HIZMET_TIPI": (sale.hizmet_tipi or sale.service_type or "")[:10] or None,
        "MUSTERI_TIPI": customer.musteri_tipi,
        "ABONE_BASLANGIC": sale.abone_baslangic or sale.sozlesme_baslangic_tarihi or sale.teklif_giris_tarihi,
        "ABONE_BITIS": sale.abone_bitis,
        "ABONE_ADI": customer.yetkili_adi,
        "ABONE_SOYADI": customer.yetkili_soyadi,
        "ABONE_TC_KIMLIK_NO": customer.tc_kimlik_no,
        "ABONE_UNVAN": customer.firma_unvan or customer.otel_adi,
        "ABONE_VERGI_NUMARASI": customer.vergi_no,
        "ABONE_UYRUK": customer.abone_uyruk or "TUR",
        "ABONE_TARIFE": sale.servis_gosterim_adi or sale.paket_adi or sale.internet_hiz,
        "STATIK_IP": sale.assigned_ip,
        "ISS_HIZ_PROFILI": sale.internet_hiz,
        "ISS_KULLANICI_ADI": sale.radius_username,
        "service_sale_id": sale.id,
    }


def sync_abone_directory(db: Session) -> int:
    sales = list(db.scalars(select(ServiceSale).order_by(ServiceSale.id)).all())
    changed = 0
    for sale in sales:
        customer = db.get(Customer, sale.customer_id)
        if customer is None:
            continue
        hat_no = ensure_sale_circuit(db, sale)
        row = db.scalars(
            select(BtkAboneRehber).where(
                (BtkAboneRehber.service_sale_id == sale.id) | (BtkAboneRehber.HAT_NO == hat_no)
            )
        ).first()
        payload = _rehber_payload(customer, sale, hat_no)
        if row is None:
            db.add(BtkAboneRehber(**payload))
            db.add(
                BtkAboneHareket(
                    OPERATOR_KOD=OPERATOR_KOD,
                    MUSTERI_ID=customer.id,
                    HAT_NO=hat_no,
                    HAT_DURUM=payload["HAT_DURUM"],
                    HAT_DURUM_KODU=payload["HAT_DURUM_KODU"],
                    MUSTERI_HAREKET_KODU="1",
                    MUSTERI_HAREKET_ACIKLAMA="Yeni Abonelik",
                    MUSTERI_HAREKET_ZAMANI=datetime.now(),
                    HIZMET_TIPI=payload["HIZMET_TIPI"],
                    MUSTERI_TIPI=payload["MUSTERI_TIPI"],
                    ABONE_BASLANGIC=payload["ABONE_BASLANGIC"] or date.today(),
                    ABONE_BITIS=payload["ABONE_BITIS"],
                    ABONE_ADI=payload["ABONE_ADI"],
                    ABONE_SOYADI=payload["ABONE_SOYADI"],
                    ABONE_UNVAN=payload["ABONE_UNVAN"],
                    ABONE_TC_KIMLIK_NO=payload["ABONE_TC_KIMLIK_NO"],
                    ABONE_VERGI_NUMARASI=payload["ABONE_VERGI_NUMARASI"],
                    STATIK_IP=payload["STATIK_IP"],
                    ISS_KULLANICI_ADI=payload["ISS_KULLANICI_ADI"],
                    service_sale_id=sale.id,
                )
            )
            changed += 1
            continue
        dirty = False
        for key, value in payload.items():
            if getattr(row, key, None) != value:
                setattr(row, key, value)
                dirty = True
        if dirty:
            db.add(row)
            changed += 1
    db.commit()
    return changed


def list_abone_rows(db: Session, q: str | None = None) -> list[dict[str, Any]]:
    sync_abone_directory(db)
    rows = list(db.scalars(select(BtkAboneRehber).order_by(BtkAboneRehber.id.desc())).all())
    customers = {
        c.id: c
        for c in db.scalars(select(Customer)).all()
    }
    needle = (q or "").strip().casefold()
    result = []
    for row in rows:
        customer = customers.get(row.MUSTERI_ID) if row.MUSTERI_ID is not None else None
        item = {
            "hat_no": row.HAT_NO,
            "customer_id": row.MUSTERI_ID,
            "customer_public_id": getattr(customer, "public_id", None) if customer else None,
            "customer_name": (customer.otel_adi if customer else None) or row.ABONE_UNVAN,
            "subscriber": " ".join(part for part in [row.ABONE_ADI, row.ABONE_SOYADI] if part) or row.ABONE_UNVAN,
            "tc_vergi": row.ABONE_TC_KIMLIK_NO or row.ABONE_VERGI_NUMARASI,
            "line_status": row.HAT_DURUM_KODU or row.HAT_DURUM,
            "start": row.ABONE_BASLANGIC,
            "end": row.ABONE_BITIS,
            "service_id": row.service_sale_id,
        }
        blob = " ".join(str(item.get(key) or "") for key in item).casefold()
        if needle and needle not in blob:
            continue
        result.append(item)
    return result
