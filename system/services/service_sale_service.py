from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from data.models.service_sale import (
    SERVICE_STATUSES,
    ServiceLocation,
    ServiceSale,
    ServiceStatusLog,
)
from data.repositories.customer_repo import CustomerRepository
from data.repositories.service_repo import ServiceSaleRepository
from system.domain.service_hierarchy import (
    L1_CATALOG_RULES,
    assert_service_under_customer,
    format_service_display_name,
    next_if_location_code,
    normalize_service_type,
)
from system.services.status_email_service import StatusEmailService

logger = logging.getLogger(__name__)
VALID_STATUS_KEYS = {k for k, _ in SERVICE_STATUSES}


def _parse_estimated_install_date(raw_est_date: Any) -> date | None:
    if isinstance(raw_est_date, date):
        return raw_est_date
    if isinstance(raw_est_date, str) and raw_est_date.strip():
        return date.fromisoformat(raw_est_date.strip()[:10])
    return None


def sale_dict(s: ServiceSale) -> dict[str, Any]:
    """Serialize a ServiceSale ORM instance into a dictionary for templates/APIs."""
    return {
        "id": s.id,
        "customer_id": s.customer_id,
        "location_id": s.location_id,
        "b_location_id": s.b_location_id,
        "product_id": s.product_id,
        "service_type": s.service_type,
        "status": s.status,
        "durum": s.status,
        "contract_durum": s.contract_durum,
        "is_related_service": bool(s.is_related_service),
        "has_related_r": bool(s.is_related_service or s.related_service_id),
        "related_service_id": s.related_service_id,
        "pop_id": s.pop_id,
        "pop_kodu": s.pop_kodu,
        "pop_adi": s.pop_adi,
        "radius_username": s.radius_username,
        "hat_no": s.hat_no,
        "switch_name": s.switch_name,
        "vlan_id": s.vlan_id,
        "port_id": s.port_id,
        "ip_ownership": s.ip_ownership,
        "assigned_ip": s.assigned_ip,
        "l1_servis_adi": s.l1_servis_adi,
        "billing_frequency": s.billing_frequency,
        "servis_gosterim_adi": s.servis_gosterim_adi,
        "a_ucu": s.a_ucu,
        "b_ucu": s.b_ucu,
        "paket_adi": s.paket_adi,
        "internet_hiz": s.internet_hiz,
        "taahhut_suresi": s.taahhut_suresi,
        "catalog_price_key": s.catalog_price_key,
        "fiyat": float(s.fiyat) if s.fiyat is not None else None,
        "para_birimi": s.para_birimi or "TL",
        "sozlesme_no": s.sozlesme_no,
        "sozlesme_suresi": s.sozlesme_suresi,
        "sozlesme_baslangic_tarihi": (
            s.sozlesme_baslangic_tarihi.isoformat()
            if s.sozlesme_baslangic_tarihi
            else None
        ),
        "sozlesme_bitis_tarihi": (
            s.sozlesme_bitis_tarihi.isoformat()
            if s.sozlesme_bitis_tarihi
            else None
        ),
        "tahmini_kurulum_tarihi": (
            s.tahmini_kurulum_tarihi.isoformat()
            if getattr(s, "tahmini_kurulum_tarihi", None)
            else None
        ),
        "orijinal_sozlesme_no": s.orijinal_sozlesme_no,
        "hizmet_tipi": s.hizmet_tipi,
        "abone_baslangic": s.abone_baslangic.isoformat() if s.abone_baslangic else None,
        "abone_bitis": s.abone_bitis.isoformat() if s.abone_bitis else None,
        "lokasyon_kodu": s.lokasyon_kodu,
        "lokasyon_adi": s.lokasyon_adi,
        "b_lokasyon_kodu": s.b_lokasyon_kodu,
        "b_lokasyon_adi": s.b_lokasyon_adi,
        "acc_mnger": s.acc_mnger,
        "sales_channel": s.sales_channel,
        "provider_code": s.provider_code,
        "equipment_ownership": s.equipment_ownership,
        "notes": s.notes,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


class ServiceSaleService:
    def __init__(
        self,
        db: Session,
        email_service: StatusEmailService | None = None,
    ) -> None:
        self.db = db
        self.repo = ServiceSaleRepository(db)
        self.customers = CustomerRepository(db)
        self.email_service = email_service or StatusEmailService()
        self.ensure_schema()


    def ensure_schema(self) -> None:
        """Yeni tablo ve sütunların veritabanında mevcut olmasını sağlar."""
        try:
            ServiceLocation.__table__.create(bind=self.db.get_bind(), checkfirst=True)
            ServiceStatusLog.__table__.create(bind=self.db.get_bind(), checkfirst=True)
            statements = [
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS location_id INTEGER REFERENCES service_locations(id) ON DELETE SET NULL",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS taahhut_suresi VARCHAR(30) DEFAULT 'taahhutsuz'",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS b_location_id INTEGER REFERENCES service_locations(id) ON DELETE SET NULL",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS is_related_service BOOLEAN DEFAULT FALSE",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS related_service_id INTEGER REFERENCES service_sales(id) ON DELETE SET NULL",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS a_ucu TEXT",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS b_ucu TEXT",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS billing_frequency VARCHAR(30) DEFAULT 'Aylık'",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS l1_servis_adi VARCHAR(120)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS servis_gosterim_adi VARCHAR(200)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS acc_mnger VARCHAR(120)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS sales_channel VARCHAR(120)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS provider_code VARCHAR(100)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS equipment_ownership VARCHAR(100)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS tahmini_kurulum_tarihi DATE",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS notes TEXT",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS catalog_price_key VARCHAR(100)",
            ]
            for sql in statements:
                self.db.execute(text(sql))
            self.db.commit()
        except Exception as exc:
            logger.warning("ensure_schema failed: %s", exc)
            self.db.rollback()

    def list_locations_for_customer(self, customer_id: int) -> list[ServiceLocation]:
        stmt = (
            select(ServiceLocation)
            .where(ServiceLocation.customer_id == customer_id)
            .order_by(ServiceLocation.id.asc())
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_or_create_location(
        self,
        customer_id: int,
        *,
        location_id: int | None = None,
        lokasyon_adi: str | None = None,
        il: str | None = None,
        ilce: str | None = None,
        acik_adres: str | None = None,
    ) -> ServiceLocation | None:
        if location_id:
            loc = self.db.get(ServiceLocation, location_id)
            if loc and loc.customer_id == customer_id:
                return loc

            from data.models.customer import CustomerAddress

            addr = self.db.get(CustomerAddress, location_id)
            if addr and addr.customer_id == customer_id:
                resolved_name = (lokasyon_adi or addr.label or f"Lokasyon #{addr.id}").strip()
                existing_by_addr = self.db.execute(
                    select(ServiceLocation).where(
                        ServiceLocation.customer_id == customer_id,
                        ServiceLocation.lokasyon_adi == resolved_name,
                    )
                ).scalar_one_or_none()
                if existing_by_addr:
                    return existing_by_addr

                code = (
                    getattr(addr, "lokasyon_kodu", None)
                    or getattr(addr, "adres_kodu", None)
                    or ""
                ).strip()
                if not code:
                    code = self._generate_location_code(customer_id)
                new_loc = ServiceLocation(
                    customer_id=customer_id,
                    address_id=addr.id,
                    lokasyon_kodu=code,
                    lokasyon_adi=resolved_name,
                    il=(il or addr.il or "").strip() or None,
                    ilce=(ilce or addr.ilce or "").strip() or None,
                    acik_adres=(acik_adres or addr.otel_adres or "").strip() or None,
                )
                self.db.add(new_loc)
                self.db.flush()
                return new_loc

        clean_name = (lokasyon_adi or "").strip()
        if not clean_name:
            return None

        existing = self.db.execute(
            select(ServiceLocation).where(
                ServiceLocation.customer_id == customer_id,
                ServiceLocation.lokasyon_adi == clean_name,
            )
        ).scalar_one_or_none()
        if existing:
            return existing

        code = self._generate_location_code(customer_id)
        loc = ServiceLocation(
            customer_id=customer_id,
            lokasyon_kodu=code,
            lokasyon_adi=clean_name,
            il=(il or "").strip() or None,
            ilce=(ilce or "").strip() or None,
            acik_adres=(acik_adres or "").strip() or None,
        )
        self.db.add(loc)
        self.db.flush()
        return loc

    def _generate_location_code(self, customer_id: int | None = None) -> str:
        """IFxxxxA1..IFxxxxZ9 formatında benzersiz lokasyon kodu üretir."""
        cust_code = None
        if customer_id:
            cust = self.customers.get(customer_id, include_services=False)
            cust_code = getattr(cust, "musteri_no", None) if cust else None
        existing_codes = set(
            self.db.execute(select(ServiceLocation.lokasyon_kodu)).scalars().all()
        )
        return next_if_location_code(cust_code, existing_codes)

    def _notify_status_change(
        self,
        sale: ServiceSale,
        *,
        old_status: str | None,
        new_status: str,
        changed_by: str | None = None,
        note: str | None = None,
    ) -> None:
        if not self.email_service:
            return
        try:
            customer = getattr(sale, "customer", None) or self.customers.get(
                sale.customer_id, include_services=False
            )
            customer_name = (
                getattr(customer, "otel_adi", None)
                or getattr(customer, "firma_unvan", None)
                or getattr(customer, "yetkili_adi", None)
                or (f"Müşteri #{sale.customer_id}" if sale.customer_id else None)
            )
            service_title = (
                sale.servis_gosterim_adi
                or sale.paket_adi
                or sale.l1_servis_adi
                or sale.service_type
            )
            self.email_service.send_status_change(
                new_status=new_status,
                old_status=old_status,
                service_id=sale.id,
                customer_name=customer_name,
                service_title=service_title,
                changed_by=changed_by,
                note=note,
            )
        except Exception as exc:
            logger.warning(
                "Error triggering status change notification for service_id=%s (%r -> %r): %s",
                sale.id,
                old_status,
                new_status,
                exc,
            )

    def log_status_change(
        self,
        service_sale_id: int,
        *,
        old_status: str | None,
        new_status: str,
        changed_by: str | None = None,
        note: str | None = None,
    ) -> ServiceStatusLog:
        entry = ServiceStatusLog(
            service_sale_id=service_sale_id,
            old_status=old_status,
            new_status=new_status,
            changed_by=changed_by or "acc_mnger",
            note=note,
            changed_at=datetime.now(),
        )
        self.db.add(entry)
        self.db.commit()
        self.db.refresh(entry)
        return entry

    def list_for_customer(self, customer_id: int) -> list[ServiceSale]:
        return self.repo.list_by_customer(customer_id)

    def get(self, service_id: int) -> ServiceSale | None:
        return self.repo.get(service_id)

    def add_service(self, customer_id: int, payload: dict[str, Any]) -> ServiceSale:
        assert_service_under_customer(customer_id)
        customer = self.customers.get(customer_id, include_services=False)
        if not customer:
            raise ValueError("Müşteri bulunamadı")

        loc = self.get_or_create_location(
            customer_id,
            location_id=payload.get("location_id"),
            lokasyon_adi=payload.get("lokasyon_adi"),
            il=payload.get("lokasyon_il"),
            ilce=payload.get("lokasyon_ilce"),
            acik_adres=payload.get("lokasyon_adres"),
        )
        if not loc and payload.get("require_location"):
            raise ValueError("Servis için lokasyon seçilmeli veya yeni lokasyon adı girilmelidir.")

        l1_name = (payload.get("l1_servis_adi") or "").strip()
        raw_type = (payload.get("service_type") or l1_name or "").strip().lower()
        service_type = "p2p" if raw_type == "p2p" else normalize_service_type(raw_type)

        b_loc = self.get_or_create_location(
            customer_id,
            location_id=payload.get("b_location_id") or payload.get("b_lokasyon_id"),
            lokasyon_adi=payload.get("b_lokasyon_adi"),
            il=payload.get("b_lokasyon_il"),
            ilce=payload.get("b_lokasyon_ilce"),
            acik_adres=payload.get("b_lokasyon_adres"),
        )
        if service_type == "p2p" and not b_loc:
            raise ValueError("P2P servisi için ikinci (B ucu) lokasyon seçilmeli veya girilmelidir.")

        raw_related_id = payload.get("related_service_id")
        prior_service: ServiceSale | None = None
        if raw_related_id is not None and raw_related_id != "":
            related_id = int(raw_related_id)
            prior_service = self.repo.get(related_id)
            if not prior_service:
                raise ValueError(f"İlişkili servis bulunamadı (id={related_id}).")
            if prior_service.customer_id != customer_id:
                raise ValueError("İlişkili servis aynı müşteriye ait olmalıdır.")
            if loc and prior_service.location_id and prior_service.location_id != loc.id:
                raise ValueError("İlişkili servis aynı lokasyona ait olmalıdır.")

        is_related_service = bool(payload.get("is_related_service")) or (prior_service is not None)

        rule = L1_CATALOG_RULES.get(l1_name, {})
        default_billing = rule.get("billing") or ("Tek Seferlik" if service_type in {"one_time"} else "Aylık")
        billing_frequency = (payload.get("billing_frequency") or default_billing).strip()

        raw_selection = (payload.get("internet_hiz") or payload.get("paket_adi") or "").strip()
        display_name = (
            (payload.get("servis_gosterim_adi") or "").strip()
            or (format_service_display_name(l1_name, raw_selection) if l1_name else (raw_selection or None))
        )

        a_ucu = (payload.get("a_ucu") or "").strip()
        if not a_ucu:
            if loc:
                a_ucu = (loc.acik_adres or loc.lokasyon_adi or "").strip()
            if not a_ucu:
                a_ucu = (getattr(customer, "otel_adres", None) or "").strip()

        b_ucu = (payload.get("b_ucu") or "").strip()
        if not b_ucu and b_loc:
            b_ucu = (b_loc.acik_adres or b_loc.lokasyon_adi or "").strip()

        chosen_status = (
            payload.get("status")
            or payload.get("contract_durum")
            or payload.get("durum")
            or "teklif"
        ).strip()

        taahhut_suresi = (payload.get("taahhut_suresi") or "taahhutsuz").strip()
        est_install_date = _parse_estimated_install_date(payload.get("tahmini_kurulum_tarihi"))

        data: dict[str, Any] = {
            "customer_id": customer_id,
            "location_id": loc.id if loc else None,
            "b_location_id": b_loc.id if b_loc else None,
            "l1_servis_adi": l1_name or None,
            "billing_frequency": billing_frequency,
            "servis_gosterim_adi": display_name,
            "a_ucu": a_ucu or None,
            "b_ucu": b_ucu or None,
            "is_related_service": is_related_service,
            "related_service_id": prior_service.id if prior_service else None,
            "service_type": service_type,
            "status": chosen_status,
            "paket_adi": payload.get("paket_adi"),
            "internet_hiz": payload.get("internet_hiz"),
            "taahhut_suresi": taahhut_suresi,
            "catalog_price_key": payload.get("catalog_price_key") or None,
            "fiyat": _to_decimal(payload.get("fiyat") or payload.get("tutar")),
            "para_birimi": payload.get("para_birimi") or "TL",
            "sozlesme_no": payload.get("sozlesme_no") or payload.get("sozlesme_numarasi"),
            "sozlesme_suresi": payload.get("sozlesme_suresi") or taahhut_suresi,
            "sozlesme_baslangic_tarihi": _to_date(
                payload.get("sozlesme_baslangic_tarihi") or payload.get("sozlesme_tarihi")
            ),
            "sozlesme_bitis_tarihi": _to_date(payload.get("sozlesme_bitis_tarihi")),
            "tahmini_kurulum_tarihi": est_install_date,
            "contract_durum": chosen_status,
            "acc_mnger": (payload.get("acc_mnger") or "").strip() or None,
            "sales_channel": (payload.get("sales_channel") or "").strip() or None,
            "provider_code": (payload.get("provider_code") or "").strip() or None,
            "equipment_ownership": (payload.get("equipment_ownership") or "").strip() or None,
            "switch_name": (payload.get("switch_name") or "").strip() or None,
            "vlan_id": (payload.get("vlan_id") or "").strip() or None,
            "port_id": (payload.get("port_id") or "").strip() or None,
            "assigned_ip": (payload.get("assigned_ip") or "").strip() or None,
            "pop_id": payload.get("pop_id"),
            "radius_username": payload.get("radius_username"),
            "hat_no": payload.get("hat_no"),
            "hizmet_tipi": payload.get("hizmet_tipi"),
            "abone_baslangic": _to_date(payload.get("abone_baslangic")),
            "abone_bitis": _to_date(payload.get("abone_bitis")),
            "notes": payload.get("notes"),
        }

        if service_type == "hotspot" and not data["sozlesme_bitis_tarihi"]:
            start = data["sozlesme_baslangic_tarihi"] or date.today()
            years = 3
            if data.get("sozlesme_suresi") and "1" in str(data["sozlesme_suresi"]):
                years = 1
            data["sozlesme_baslangic_tarihi"] = start
            data["sozlesme_bitis_tarihi"] = start + timedelta(days=365 * years)

        sale = self.repo.create(data)
        sale.tahmini_kurulum_tarihi = est_install_date

        if prior_service is not None and not prior_service.is_related_service:
            prior_service.is_related_service = True
            self.db.flush()

        initial_note = (payload.get("status_note") or "İlk sipariş girişi").strip()
        changed_by = payload.get("changed_by") or "acc_mnger"
        self.log_status_change(
            sale.id,
            old_status=None,
            new_status=chosen_status,
            changed_by=changed_by,
            note=initial_note,
        )
        if chosen_status is not None:
            self._notify_status_change(
                sale,
                old_status=None,
                new_status=chosen_status,
                changed_by=changed_by,
                note=initial_note,
            )
        return sale

    def update_service(self, service_id: int, payload: dict[str, Any]) -> ServiceSale:
        existing = self.repo.get(service_id)
        if not existing:
            raise ValueError("Hizmet bulunamadı")

        old_status = existing.status

        allowed = {
            "status",
            "location_id",
            "b_location_id",
            "service_type",
            "billing_frequency",
            "servis_gosterim_adi",
            "a_ucu",
            "b_ucu",
            "is_related_service",
            "related_service_id",
            "paket_adi",
            "internet_hiz",
            "taahhut_suresi",
            "catalog_price_key",
            "fiyat",
            "para_birimi",
            "sozlesme_no",
            "sozlesme_suresi",
            "sozlesme_baslangic_tarihi",
            "sozlesme_bitis_tarihi",
            "tahmini_kurulum_tarihi",
            "orijinal_sozlesme_no",
            "contract_durum",
            "acc_mnger",
            "sales_channel",
            "provider_code",
            "equipment_ownership",
            "switch_name",
            "vlan_id",
            "port_id",
            "assigned_ip",
            "pop_id",
            "radius_username",
            "hat_no",
            "hizmet_tipi",
            "notes",
        }
        data = {k: v for k, v in payload.items() if k in allowed}
        if "service_type" in data and data["service_type"]:
            raw_type = data["service_type"].strip().lower()
            data["service_type"] = "p2p" if raw_type == "p2p" else normalize_service_type(raw_type)
        if "fiyat" in data:
            data["fiyat"] = _to_decimal(data["fiyat"])
        for dk in ("sozlesme_baslangic_tarihi", "sozlesme_bitis_tarihi"):
            if dk in data:
                data[dk] = _to_date(data[dk])

        has_est_date = "tahmini_kurulum_tarihi" in payload
        est_install_date = (
            _parse_estimated_install_date(payload.get("tahmini_kurulum_tarihi"))
            if has_est_date
            else existing.tahmini_kurulum_tarihi
        )
        if has_est_date:
            data["tahmini_kurulum_tarihi"] = est_install_date

        if "status" in data and data["status"]:
            data["contract_durum"] = data["status"]
        elif "contract_durum" in data and data["contract_durum"]:
            data["status"] = data["contract_durum"]

        sale = self.repo.update(service_id, data)
        if not sale:
            raise ValueError("Hizmet bulunamadı")

        if has_est_date:
            sale.tahmini_kurulum_tarihi = est_install_date

        if sale.status != old_status:
            status_note = payload.get("status_note")
            changed_by = payload.get("changed_by") or "acc_mnger"
            self.log_status_change(
                sale.id,
                old_status=old_status,
                new_status=sale.status,
                changed_by=changed_by,
                note=status_note,
            )
            self._notify_status_change(
                sale,
                old_status=old_status,
                new_status=sale.status,
                changed_by=changed_by,
                note=status_note,
            )
        return sale

    def attach_pop(self, service_id: int, pop_id: int | None) -> ServiceSale:
        sale = self.repo.attach_pop(service_id, pop_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        return sale

    def attach_radius(self, service_id: int, username: str | None) -> ServiceSale:
        sale = self.repo.attach_radius(service_id, username)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        return sale

    def remove(self, service_id: int, *, hard: bool = False) -> bool:
        if hard:
            return self.repo.delete(service_id)
        return self.repo.soft_cancel(service_id) is not None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])