from __future__ import annotations

import json
import logging
from datetime import date, datetime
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
    assert_if_customer_code,
    assert_service_under_customer,
    canonical_l1_name,
    format_service_display_name,
    get_l1_rule,
    next_if_location_code,
    normalize_service_type,
    rule_flag,
)
from system.services.status_email_service import StatusEmailService

logger = logging.getLogger(__name__)
VALID_STATUS_KEYS = {k for k, _ in SERVICE_STATUSES}
_PRODUCT_KNOWN_COLUMNS = {
    "id",
    "product_id",
    "product_name",
    "description",
    "price",
    "currency",
    "vat_rate",
    "image_url",
    "created_at",
    "billing_type",
    "speed_or_capacity_option",
    "table_reference",
    "l1_servis_adi",
    "requires_pop",
    "requires_p2p_link",
    "requires_b_ucu",
    "requires_circuit_type",
    "full_form",
}


def _legacy_product_label_column(columns: set[str]) -> str | None:
    extras = [
        col
        for col in columns
        if col not in _PRODUCT_KNOWN_COLUMNS and col.replace("_", "").isalnum()
    ]
    if len(extras) == 1:
        return extras[0]
    return None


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
        "ip_source": getattr(s, "ip_source", None),
        "tedarikci_devre_no": getattr(s, "tedarikci_devre_no", None),
        "p2p_circuit_type": getattr(s, "p2p_circuit_type", None),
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
        "siparis_formu_no": getattr(s, "siparis_formu_no", None),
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
            from system.services.master_data_service import MasterDataService

            MasterDataService(self.db).ensure_schema()
        except Exception as exc:
            logger.warning("master schema skipped: %s", exc)
            self.db.rollback()
        try:
            ServiceLocation.__table__.create(bind=self.db.get_bind(), checkfirst=True)
            ServiceStatusLog.__table__.create(bind=self.db.get_bind(), checkfirst=True)
            statements = [
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_user_id INTEGER",
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_name VARCHAR(160)",
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(50)",
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_id INTEGER",
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_name VARCHAR(160)",
                "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS action_kind VARCHAR(40)",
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
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS commercial_stage VARCHAR(30)",
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS siparis_formu_no VARCHAR(100)",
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
        cust_code = f"IF{int(customer_id):04d}" if customer_id else None
        if customer_id:
            cust = self.customers.get(customer_id, include_services=False)
            raw_code = (getattr(cust, "musteri_no", None) or "").strip() if cust else ""
            if raw_code:
                cust_code = assert_if_customer_code(raw_code)
        existing_codes = set(self.db.execute(select(ServiceLocation.lokasyon_kodu)).scalars().all())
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
        actor_user_id: int | None = None,
        actor_name: str | None = None,
        actor_role: str | None = None,
        target_user_id: int | None = None,
        target_user_name: str | None = None,
        action_kind: str | None = None,
        before_snapshot: str | None = None,
        after_snapshot: str | None = None,
    ) -> ServiceStatusLog:
        entry = ServiceStatusLog(
            service_sale_id=service_sale_id,
            old_status=old_status,
            new_status=new_status,
            changed_by=changed_by or actor_role or "acc_mnger",
            actor_user_id=actor_user_id,
            actor_name=actor_name,
            actor_role=actor_role or changed_by,
            target_user_id=target_user_id,
            target_user_name=target_user_name,
            action_kind=action_kind,
            before_snapshot=before_snapshot,
            after_snapshot=after_snapshot,
            note=note,
            changed_at=datetime.now(),
        )
        self.db.add(entry)
        self.db.commit()
        self.db.refresh(entry)
        return entry

    def _actor_fields(self, payload: dict[str, Any] | None = None, actor: dict[str, Any] | None = None) -> dict[str, Any]:
        source: dict[str, Any] = {}
        if actor:
            if actor.get("actor_user_id") is not None or actor.get("actor_name") is not None or actor.get("actor_role") is not None:
                source.update(actor)
            else:
                from system.auth.rbac import actor_snapshot

                source.update(actor_snapshot(actor))
        if payload:
            for key in ("actor_user_id", "actor_name", "actor_role", "changed_by", "action_kind"):
                if payload.get(key) is not None:
                    source[key] = payload.get(key)
        return {
            "changed_by": source.get("changed_by") or source.get("actor_role"),
            "actor_user_id": source.get("actor_user_id"),
            "actor_name": source.get("actor_name"),
            "actor_role": source.get("actor_role") or source.get("changed_by"),
            "action_kind": source.get("action_kind"),
        }

    def _sale_snapshot(self, sale: ServiceSale) -> str:
        payload = {
            "status": sale.status,
            "contract_durum": sale.contract_durum,
            "internet_hiz": sale.internet_hiz,
            "fiyat": str(sale.fiyat) if sale.fiyat is not None else None,
            "paket_adi": sale.paket_adi,
            "servis_gosterim_adi": sale.servis_gosterim_adi,
            "product_id": sale.product_id,
            "catalog_price_key": sale.catalog_price_key,
            "commercial_change_type": sale.commercial_change_type,
            "commercial_stage": sale.commercial_stage,
            "commercial_change_date": sale.commercial_change_date.isoformat() if sale.commercial_change_date else None,
            "previous_fiyat": str(sale.previous_fiyat) if sale.previous_fiyat is not None else None,
            "previous_hiz": sale.previous_hiz,
            "prorated_amount": str(sale.prorated_amount) if sale.prorated_amount is not None else None,
            "billing_proration_note": sale.billing_proration_note,
            "iptal_nedeni": sale.iptal_nedeni,
            "assigned_ip": sale.assigned_ip,
            "pop_id": sale.pop_id,
            "teklif_giris_tarihi": sale.teklif_giris_tarihi.isoformat() if sale.teklif_giris_tarihi else None,
            "kurulum_baslangic_tarihi": sale.kurulum_baslangic_tarihi.isoformat() if sale.kurulum_baslangic_tarihi else None,
            "kurulum_tamamlanma_tarihi": sale.kurulum_tamamlanma_tarihi.isoformat() if sale.kurulum_tamamlanma_tarihi else None,
            "handover_kabul_tarihi": sale.handover_kabul_tarihi.isoformat() if sale.handover_kabul_tarihi else None,
            "faturalama_tarihi": sale.faturalama_tarihi.isoformat() if sale.faturalama_tarihi else None,
        }
        return json.dumps(payload, ensure_ascii=False, default=str)

    def list_for_customer(self, customer_id: int) -> list[ServiceSale]:
        return self.repo.list_by_customer(customer_id)

    def get(self, service_id: int) -> ServiceSale | None:
        return self.repo.get(service_id)

    def _internet_l1_names(self) -> set[str]:
        return {
            "ME RS Internet Hizmeti",
            "ME RS Internet",
            "ME IF Internet Hizmeti",
            "ME IF Internet",
            "WIFI Internet Hizmeti",
            "WIFI Internet",
            "P2P Kapasite Hizmeti",
            "P2P Kapasite",
        }

    def _normalize_ip_source(self, l1_name: str, payload: dict[str, Any]) -> str | None:
        raw = (payload.get("ip_source") or "").strip().casefold().replace("ç", "c").replace("ı", "i")
        if raw in {"tedarikçi", "tedarikci"}:
            raw = "tedarikci"
        if canonical_l1_name(l1_name) not in {
            "ME RS Internet Hizmeti",
            "ME IF Internet Hizmeti",
            "WIFI Internet Hizmeti",
            "P2P Kapasite Hizmeti",
        }:
            return None
        if not raw:
            return None
        if raw not in {"verme", "if", "tedarikci"}:
            raise ValueError("İnternet servisinde IP kaynağı verme, IF veya tedarikçi olmalıdır.")
        if raw == "tedarikci" and not (payload.get("provider_code") or "").strip():
            raise ValueError("Tedarikçi IP için sağlayıcı şirket seçilmelidir.")
        if raw == "if":
            from system.services.master_data_service import MasterDataService

            pool_raw = payload.get("ip_pool_id")
            pool_id = int(pool_raw) if str(pool_raw or "").isdigit() else None
            available = MasterDataService(self.db).list_ip_pool(status="available")
            if pool_id and not any(row.id == pool_id for row in available):
                raise ValueError("Seçilen IF IP adresi müsait değil.")
            if not available:
                raise ValueError("IF IP havuzunda müsait adres yok. Yönetim panelinden havuza IP ekleyin.")
        return raw

    def _normalize_p2p_circuit(self, l1_name: str, raw_value: Any) -> str | None:
        if l1_name != "P2P Kapasite Hizmeti":
            text = (str(raw_value or "")).strip()
            return text or None
        token = (str(raw_value or "")).strip().upper().replace("İ", "I").replace("Ş", "S")
        if token == "SI":
            return "Şİ"
        if token == "SA":
            return "ŞA"
        raise ValueError("P2P Kapasite Hizmeti için devre tipi Şİ veya ŞA olmalıdır.")

    def _validate_l1_requirements(
        self,
        l1_name: str,
        payload: dict[str, Any],
        b_loc: ServiceLocation | None,
        prior_service: ServiceSale | None,
    ) -> None:
        canonical = canonical_l1_name(l1_name)
        rule = get_l1_rule(canonical) or {}
        has_b = b_loc is not None or bool((payload.get("b_ucu") or "").strip())
        if rule_flag(rule, "requires_b_ucu") and not has_b:
            raise ValueError(f"{canonical} için B ucu zorunludur.")
        if rule_flag(rule, "requires_p2p_link"):
            prior_l1 = canonical_l1_name((prior_service.l1_servis_adi if prior_service else "") or "")
            if prior_service is None or prior_l1 != "P2P Kapasite Hizmeti":
                raise ValueError("ME IF Internet Hizmeti ilişkili bir P2P Kapasite servisine bağlanmalıdır.")
        if rule_flag(rule, "requires_circuit_type"):
            circuit = str(payload.get("p2p_circuit_type") or "").strip()
            if circuit not in {"Şİ", "ŞA", "SI", "SA"}:
                raise ValueError("P2P Kapasite Hizmeti için Devre Tipi Şİ veya ŞA olmalıdır.")

    def _customer_code_for_sale(self, sale: ServiceSale) -> str:
        customer = self.customers.get(sale.customer_id, include_services=False)
        raw = (getattr(customer, "musteri_no", None) or "").strip() if customer else ""
        try:
            return assert_if_customer_code(raw) if raw else f"IF{int(sale.customer_id):04d}"
        except ValueError:
            return f"IF{int(sale.customer_id):04d}"

    def _contract_no(self, sale: ServiceSale) -> str:
        return f"{self._customer_code_for_sale(sale)}-SZ{int(sale.id):04d}"

    def _order_form_no(self, sale: ServiceSale) -> str:
        return f"{self._customer_code_for_sale(sale)}-SF{int(sale.id):04d}"

    def _ensure_circuit_number(self, incoming: object) -> str:
        from system.domain.circuit_number import assert_circuit_number, next_circuit_number

        raw = str(incoming or "").strip()
        if raw:
            return assert_circuit_number(raw)
        existing = self.repo.existing_hat_nos()
        try:
            from data.repositories.iss_repo import IssRepository

            existing |= IssRepository(self.db).existing_hat_nos()
        except Exception:
            pass
        return next_circuit_number(existing)

    def _ensure_service_numbers(
        self,
        sale: ServiceSale,
        *,
        incoming_sozlesme: str | None = None,
        incoming_siparis: str | None = None,
    ) -> None:
        existing_sozlesme = (sale.sozlesme_no or "").strip()
        existing_siparis = (getattr(sale, "siparis_formu_no", None) or "").strip()
        if existing_sozlesme:
            sale.sozlesme_no = existing_sozlesme
        else:
            sale.sozlesme_no = (incoming_sozlesme or "").strip() or self._contract_no(sale)
        if existing_siparis:
            sale.siparis_formu_no = existing_siparis
        else:
            sale.siparis_formu_no = (incoming_siparis or "").strip() or self._order_form_no(sale)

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

        l1_name = canonical_l1_name((payload.get("l1_servis_adi") or "").strip())
        l1_rule = get_l1_rule(l1_name)
        if l1_rule:
            service_type = l1_rule["service_type"]
        else:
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
        if service_type == "p2p" and not b_loc and not (payload.get("b_ucu") or "").strip():
            raise ValueError("P2P servisi için B ucu girilmelidir.")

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

        rule = get_l1_rule(l1_name) or L1_CATALOG_RULES.get(l1_name, {})
        default_billing = rule.get("billing") or ("Tek Seferlik" if service_type in {"one_time"} else "Aylık")
        billing_frequency = default_billing if rule else (payload.get("billing_frequency") or default_billing).strip()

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

        self._validate_l1_requirements(l1_name, payload, b_loc, prior_service)
        from system.domain.service_hierarchy import l1_capabilities

        caps = l1_capabilities(l1_name)
        if not caps["requires_pop"]:
            payload["pop_id"] = None
        if not caps["requires_ip"]:
            payload["assigned_ip"] = None
            payload["ip_source"] = None
        if not caps["requires_b_ucu"]:
            payload["b_ucu"] = None
            b_ucu = ""
        if not caps["requires_circuit_type"]:
            payload["p2p_circuit_type"] = None
        if not caps["requires_p2p_link"]:
            payload["related_service_id"] = None
            payload["is_related_service"] = False
            prior_service = None
            is_related_service = False
        ip_source = self._normalize_ip_source(l1_name, payload)
        chosen_status = "teklif"

        taahhut_suresi = (payload.get("taahhut_suresi") or "taahhutsuz").strip()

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
            "sozlesme_no": (payload.get("sozlesme_no") or payload.get("sozlesme_numarasi") or "").strip() or None,
            "siparis_formu_no": (payload.get("siparis_formu_no") or "").strip() or None,
            "sozlesme_suresi": payload.get("sozlesme_suresi") or taahhut_suresi,
            "sozlesme_baslangic_tarihi": _to_date(
                payload.get("sozlesme_baslangic_tarihi") or payload.get("sozlesme_tarihi")
            ),
            "contract_durum": chosen_status,
            "acc_mnger": (payload.get("acc_mnger") or "").strip() or None,
            "sales_channel": (payload.get("sales_channel") or "").strip() or None,
            "provider_code": (payload.get("provider_code") or "").strip() or None,
            "equipment_ownership": ((payload.get("equipment_ownership") or "").strip() or None) if caps["full_form"] else None,
            "switch_name": ((payload.get("switch_name") or "").strip() or None) if caps["full_form"] else None,
            "vlan_id": ((payload.get("vlan_id") or "").strip() or None) if caps["full_form"] else None,
            "port_id": ((payload.get("port_id") or "").strip() or None) if caps["full_form"] else None,
            "assigned_ip": ((payload.get("assigned_ip") or "").strip() or None) if caps["requires_ip"] else None,
            "ip_source": ip_source if caps["requires_ip"] else None,
            "tedarikci_devre_no": (payload.get("tedarikci_devre_no") or "").strip() or None,
            "p2p_circuit_type": self._normalize_p2p_circuit(l1_name, payload.get("p2p_circuit_type")) if caps["requires_circuit_type"] else None,
            "pop_id": payload.get("pop_id") if caps["requires_pop"] else None,
            "radius_username": payload.get("radius_username"),
            "hat_no": self._ensure_circuit_number(payload.get("hat_no")),
            "hizmet_tipi": payload.get("hizmet_tipi"),
            "abone_baslangic": _to_date(payload.get("abone_baslangic")),
            "abone_bitis": _to_date(payload.get("abone_bitis")),
            "notes": payload.get("notes"),
        }

        sale = self.repo.create(data)
        self._stamp_status_date(sale)
        if not (sale.hat_no or "").strip():
            sale.hat_no = self._ensure_circuit_number(None)
        self._ensure_service_numbers(
            sale,
            incoming_sozlesme=payload.get("sozlesme_no") or payload.get("sozlesme_numarasi"),
            incoming_siparis=payload.get("siparis_formu_no"),
        )
        self.db.commit()
        if ip_source == "if":
            from system.services.master_data_service import MasterDataService

            pool_raw = payload.get("ip_pool_id")
            pool_id = int(pool_raw) if str(pool_raw or "").isdigit() else None
            allocated = MasterDataService(self.db).allocate(sale.id, pool_id)
            sale.assigned_ip = allocated.address
            self.db.commit()

        if prior_service is not None and not prior_service.is_related_service:
            prior_service.is_related_service = True
            self.db.flush()

        initial_note = self._audit_note(sale, payload.get("status_note") or "İlk sipariş girişi")
        actor = self._actor_fields(payload)
        changed_by = actor.get("changed_by") or payload.get("changed_by") or "acc_mnger"
        self.log_status_change(
            sale.id,
            old_status=None,
            new_status=chosen_status,
            changed_by=changed_by,
            note=initial_note,
            actor_user_id=actor.get("actor_user_id"),
            actor_name=actor.get("actor_name"),
            actor_role=actor.get("actor_role") or changed_by,
            action_kind=actor.get("action_kind") or "create",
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
        actor_role = str(payload.get("actor_role") or payload.get("changed_by") or "").strip().lower()
        if actor_role in {"teknik_ekip", "teknik", "tech"}:
            status_key = (old_status or "").strip()
            if status_key not in {"kurulum", "kurulumda", "installation"}:
                raise ValueError("Kurulum bilgileri yalnızca kurulum aşamasında düzenlenebilir.")
        before_fields = self._installation_field_values(existing)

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
            "siparis_formu_no",
            "sozlesme_suresi",
            "sozlesme_baslangic_tarihi",
            "teklif_giris_tarihi",
            "kurulum_baslangic_tarihi",
            "kurulum_tamamlanma_tarihi",
            "handover_kabul_tarihi",
            "faturalama_tarihi",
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
            "ip_source",
            "tedarikci_devre_no",
            "p2p_circuit_type",
            "pop_id",
            "radius_username",
            "hat_no",
            "hizmet_tipi",
            "notes",
        }
        data = {k: v for k, v in payload.items() if k in allowed}
        l1_for_type = (payload.get("l1_servis_adi") or existing.l1_servis_adi or "").strip()
        l1_rule = get_l1_rule(l1_for_type)
        if l1_rule:
            data["service_type"] = l1_rule["service_type"]
            if l1_rule.get("billing"):
                data["billing_frequency"] = l1_rule["billing"]
            if not rule_flag(l1_rule, "requires_pop"):
                data["pop_id"] = None
            if not rule_flag(l1_rule, "requires_ip"):
                data["assigned_ip"] = None
                data["ip_source"] = None
            if not rule_flag(l1_rule, "requires_b_ucu"):
                data["b_ucu"] = None
            if not rule_flag(l1_rule, "requires_circuit_type"):
                data["p2p_circuit_type"] = None
            if not rule_flag(l1_rule, "requires_p2p_link"):
                data["related_service_id"] = None
                data["is_related_service"] = False
            if not rule_flag(l1_rule, "full_form"):
                data["switch_name"] = None
                data["vlan_id"] = None
                data["port_id"] = None
                data["equipment_ownership"] = None
        elif "service_type" in data and data["service_type"]:
            raw_type = data["service_type"].strip().lower()
            data["service_type"] = "p2p" if raw_type == "p2p" else normalize_service_type(raw_type)
        if "hat_no" in data:
            data["hat_no"] = self._ensure_circuit_number(data.get("hat_no"))
        if "fiyat" in data:
            data["fiyat"] = _to_decimal(data["fiyat"])
        if "sozlesme_baslangic_tarihi" in data:
            data["sozlesme_baslangic_tarihi"] = _to_date(data["sozlesme_baslangic_tarihi"])

        lifecycle_dates = (
            "teklif_giris_tarihi",
            "kurulum_baslangic_tarihi",
            "kurulum_tamamlanma_tarihi",
            "handover_kabul_tarihi",
            "faturalama_tarihi",
        )
        for dk in lifecycle_dates:
            parsed = _to_date(payload.get(dk)) if dk in payload else None
            if parsed is not None:
                data[dk] = parsed
            else:
                data.pop(dk, None)

        if "status" in data and data["status"]:
            from system.domain.status_flow import assert_forward_transition, canonical_status

            if not payload.get("_cancel_flow"):
                stage = (existing.commercial_stage or "").strip()
                next_status = canonical_status(str(data["status"]))
                current_status = canonical_status(existing.status)
                if stage in {"pending_teknik", "pending_release"}:
                    if current_status == "satis_onay" or next_status not in {"kurulum", "handover", "satis_onay"}:
                        raise ValueError("Bekleyen upgrade, downgrade veya iptal adımı tamamlanmadan durum değiştirilemez.")
                if stage == "pending_finalize":
                    raise ValueError("Bekleyen iptal kesinleşmeden durum değiştirilemez.")
                if stage == "pending_faturalama" and next_status != "faturalama":
                    raise ValueError("Bekleyen değişiklik yalnızca faturalamaya geçebilir.")
                data["status"] = assert_forward_transition(existing.status, str(data["status"]))
                if canonical_status(existing.status) != data["status"]:
                    missing = self.transition_blockers(existing, data["status"])
                    if missing:
                        raise ValueError("Eksik gereksinim: " + "; ".join(missing))
            data["contract_durum"] = data["status"]
        elif "contract_durum" in data and data["contract_durum"]:
            data["status"] = data["contract_durum"]

        existing_sozlesme = (existing.sozlesme_no or "").strip()
        existing_siparis = (getattr(existing, "siparis_formu_no", None) or "").strip()
        if existing_sozlesme:
            data.pop("sozlesme_no", None)
        if existing_siparis:
            data.pop("siparis_formu_no", None)

        ip_source = (payload.get("ip_source") or data.get("ip_source") or "").strip().casefold()
        if ip_source == "tedarikçi":
            ip_source = "tedarikci"
            data["ip_source"] = ip_source
        l1_for_ip = (payload.get("l1_servis_adi") or existing.l1_servis_adi or "").strip()
        if "ip_source" in payload or "ip_source" in data:
            already_assigned = bool((existing.assigned_ip or "").strip()) and (existing.ip_source or "").strip().casefold() == "if"
            if already_assigned and (ip_source or "").strip().casefold() == "if":
                ip_source = "if"
                data["ip_source"] = "if"
            else:
                normalized_ip = self._normalize_ip_source(
                    l1_for_ip,
                    {**payload, **data, "ip_source": ip_source or payload.get("ip_source")},
                )
                if normalized_ip:
                    ip_source = normalized_ip
                    data["ip_source"] = normalized_ip
        previous_source = (existing.ip_source or "").strip().casefold()

        sale = self.repo.update(service_id, data)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        self._ensure_service_numbers(
            sale,
            incoming_sozlesme=payload.get("sozlesme_no"),
            incoming_siparis=payload.get("siparis_formu_no"),
        )
        self.db.commit()

        if sale.status != old_status:
            from system.domain.status_flow import canonical_status

            self._stamp_status_date(sale)
            if canonical_status(sale.status) == "handover":
                self._ensure_handover_network(sale)
            if canonical_status(sale.status) == "faturalama":
                if (sale.commercial_change_type or "") in {"upgrade", "downgrade"}:
                    sale.faturalama_tarihi = date.today()
                elif not sale.faturalama_tarihi:
                    sale.faturalama_tarihi = date.today()
                sale.commercial_stage = None
                self._finalize_pending_proration(sale)
                if not sale.commercial_change_type:
                    self._invoice_service_billing(sale)
                self.ensure_billing_invoices()
                if not sale.billing_proration_note and not sale.commercial_change_type:
                    sale.billing_proration_note = "Faturalama kaydı oluşturuldu. Bu ay için ek hız değişimi yok."
                self.db.commit()

        from system.services.master_data_service import MasterDataService

        master = MasterDataService(self.db)
        if ip_source == "if" and not (sale.assigned_ip or "").strip():
            pool_raw = payload.get("ip_pool_id")
            pool_id = int(pool_raw) if str(pool_raw or "").isdigit() else None
            allocated = master.allocate(sale.id, pool_id)
            sale.assigned_ip = allocated.address
            sale.ip_source = "if"
            self.db.commit()
        elif previous_source == "if" and ip_source and ip_source != "if":
            master.release_assigned(sale.id)

        if sale.status != old_status:
            status_note = self._audit_note(sale, payload.get("status_note"))
            actor = self._actor_fields(payload)
            changed_by = (actor.get("changed_by") or payload.get("changed_by") or "yonetici").strip() or "yonetici"
            self.log_status_change(
                sale.id,
                old_status=old_status,
                new_status=sale.status,
                changed_by=changed_by,
                note=status_note,
                actor_user_id=actor.get("actor_user_id"),
                actor_name=actor.get("actor_name"),
                actor_role=actor.get("actor_role") or changed_by,
                action_kind=actor.get("action_kind") or "transition",
            )
            self._notify_status_change(
                sale,
                old_status=old_status,
                new_status=sale.status,
                changed_by=changed_by,
                note=status_note,
            )
        change_note = self._installation_change_note(before_fields, sale)
        if change_note:
            actor = self._actor_fields(payload)
            self.log_status_change(
                sale.id,
                old_status=sale.status,
                new_status=sale.status,
                changed_by=actor.get("changed_by") or payload.get("changed_by") or "yonetici",
                note=change_note,
                actor_user_id=actor.get("actor_user_id"),
                actor_name=actor.get("actor_name"),
                actor_role=actor.get("actor_role") or actor.get("changed_by"),
                action_kind="edit",
            )
        return sale

    def _installation_field_values(self, sale: ServiceSale) -> dict[str, Any]:
        return {
            "equipment_ownership": sale.equipment_ownership,
            "pop_id": sale.pop_id,
            "switch_name": sale.switch_name,
            "vlan_id": sale.vlan_id,
            "port_id": sale.port_id,
            "assigned_ip": sale.assigned_ip,
            "ip_source": sale.ip_source,
            "tedarikci_devre_no": sale.tedarikci_devre_no,
            "p2p_circuit_type": sale.p2p_circuit_type,
            "b_ucu": sale.b_ucu,
            "radius_username": sale.radius_username,
            "notes": sale.notes,
        }

    def _installation_change_note(self, before: dict[str, Any], sale: ServiceSale) -> str:
        labels = (
            ("equipment_ownership", "Ekipman Sahipliği"),
            ("pop_id", "POP"),
            ("switch_name", "Switch"),
            ("vlan_id", "VLAN Bilgisi"),
            ("port_id", "Port Bilgisi"),
            ("assigned_ip", "Statik IP / Havuz"),
            ("ip_source", "IP kaynağı"),
            ("tedarikci_devre_no", "Tedarikçi No"),
            ("p2p_circuit_type", "P2P tipi"),
            ("b_ucu", "B Ucu"),
            ("radius_username", "RADIUS Kullanıcı"),
            ("notes", "Notlar"),
        )
        after = self._installation_field_values(sale)
        parts: list[str] = []
        for key, label in labels:
            old = self._display_audit_value(before.get(key))
            new = self._display_audit_value(after.get(key))
            if old != new:
                parts.append(f"{label}: {old} → {new}")
        return " · ".join(parts)

    @staticmethod
    def _display_audit_value(value: Any) -> str:
        if value is None:
            return "—"
        text = str(value).strip()
        return text or "—"

    def transition_blockers(self, sale: ServiceSale, target_status: str) -> list[str]:
        from system.domain.status_flow import canonical_status
        from system.services.document_upload import list_service_documents

        target = canonical_status(target_status)
        docs = list_service_documents(self.db, sale.id, customer_id=sale.customer_id)
        types = {(doc.doc_type or "").strip().lower() for doc in docs}
        missing: list[str] = []
        if target == "kurulum" and "siparis_formu" not in types:
            missing.append("Sipariş formu yüklenmelidir")
        if target == "handover":
            if "servis_sozlesmesi" not in types:
                missing.append("Servis sözleşmesi yüklenmelidir")
            if not sale.kurulum_baslangic_tarihi:
                missing.append("Kurulum başlangıç tarihi girilmelidir")
            from system.domain.service_hierarchy import l1_capabilities

            caps = l1_capabilities(sale.l1_servis_adi)
            if caps["requires_pop"] and not sale.pop_id:
                missing.append("POP seçilmelidir")
            if caps["requires_ip"] and not (sale.assigned_ip or "").strip():
                missing.append("IP seçilmelidir")
        if target == "satis_onay":
            if "servis_sozlesmesi" not in types:
                missing.append("Servis sözleşmesi yüklenmelidir")
            if not sale.kurulum_tamamlanma_tarihi:
                missing.append("Kurulum tamamlanma tarihi girilmelidir")
        if target == "faturalama":
            if "siparis_formu" not in types:
                missing.append("Sipariş formu yüklenmelidir")
            if "servis_sozlesmesi" not in types:
                missing.append("Servis sözleşmesi yüklenmelidir")
            if not sale.handover_kabul_tarihi:
                missing.append("Handover kabul tarihi girilmelidir")
        return missing

    def _ensure_handover_network(self, sale: ServiceSale) -> None:
        from system.services.master_data_service import MasterDataService

        source = (sale.ip_source or "").strip().casefold()
        if source == "if" and not (sale.assigned_ip or "").strip():
            allocated = MasterDataService(self.db).allocate(sale.id, None)
            sale.assigned_ip = allocated.address
        self.db.commit()

    def _stamp_status_date(self, sale: ServiceSale) -> None:
        from system.domain.status_flow import audit_field, canonical_status as canonical_status_safe

        meta = audit_field(sale.status)
        if not meta:
            return
        field, _label, _hint = meta
        if not getattr(sale, field, None):
            setattr(sale, field, date.today())
        self.db.commit()

    def _audit_note(self, sale: ServiceSale, note: object) -> str:
        from system.domain.status_flow import audit_field

        meta = audit_field(sale.status)
        extra = (str(note).strip() if note else "")
        if not meta:
            return extra
        field, label, _hint = meta
        stamped = getattr(sale, field, None)
        when = stamped.isoformat() if hasattr(stamped, "isoformat") else date.today().isoformat()
        base = f"{label}: {when}"
        return f"{base} · {extra}" if extra else base

    def _invoice_exists(self, customer_id: int, marker: str) -> bool:
        existing = self.db.execute(
            text(
                "SELECT id FROM financial_invoices "
                "WHERE customer_id = :cid AND description LIKE :marker LIMIT 1"
            ),
            {"cid": customer_id, "marker": f"%{marker}%"},
        ).first()
        return existing is not None

    def _create_sale_invoice(self, sale: ServiceSale, *, note: str, amount: Decimal, product_name: str) -> None:
        from datetime import timedelta

        from system.services.finance_service import FinanceService

        FinanceService(self.db).create_invoice(
            {
                "customer_id": sale.customer_id,
                "issue_date": date.today(),
                "due_date": date.today() + timedelta(days=15),
                "currency": "TRY" if (sale.para_birimi or "TL") in {"TL", "TRY", "₺"} else sale.para_birimi,
                "description": note,
                "items": [
                    {
                        "product_name": product_name,
                        "quantity": 1,
                        "unit_price": amount,
                        "vat_rate": 20,
                    }
                ],
            }
        )

    def _month_has_proration(self, sale: ServiceSale, today: date) -> bool:
        if sale.prorated_amount is None:
            return False
        stamp = sale.faturalama_tarihi or sale.commercial_change_date
        if stamp is None:
            return True
        return stamp.year == today.year and stamp.month == today.month

    def _invoice_month(self, sale: ServiceSale, today: date | None = None) -> bool:
        today = today or date.today()
        amount = Decimal(str(sale.fiyat or 0))
        if amount <= 0:
            return False
        if self._month_has_proration(sale, today):
            return False
        marker = f"Servis #{sale.id} {today:%Y-%m}"
        if self._invoice_exists(sale.customer_id, marker):
            return False
        kind = "Aylık"
        note = f"{marker}: {kind} {amount} {sale.para_birimi or 'TL'}."
        sale.billing_proration_note = note
        try:
            self._create_sale_invoice(
                sale,
                note=note,
                amount=amount,
                product_name=sale.servis_gosterim_adi or sale.paket_adi or marker,
            )
            return True
        except Exception as exc:
            logger.warning("Aylık fatura yazılamadı service_id=%s: %s", sale.id, exc)
            return False

    def ensure_billing_invoices(self) -> int:
        created = 0
        today = date.today()
        sales = list(self.db.scalars(select(ServiceSale)).all())
        for sale in sales:
            from system.domain.status_flow import canonical_status

            if canonical_status(sale.status) != "faturalama":
                continue
            freq = (sale.billing_frequency or "").strip().casefold()
            if "tek" in freq:
                before = self._invoice_exists(sale.customer_id, f"Servis #{sale.id} faturalama")
                self._invoice_service_billing(sale)
                if not before and self._invoice_exists(sale.customer_id, f"Servis #{sale.id} faturalama"):
                    created += 1
                continue
            if self._invoice_month(sale, today):
                created += 1
        if created:
            self.db.commit()
        return created

    def _invoice_service_billing(self, sale: ServiceSale) -> None:
        amount = Decimal(str(sale.fiyat or 0))
        if amount <= 0:
            return
        freq = (sale.billing_frequency or "").strip().casefold()
        if "tek" not in freq:
            self._invoice_month(sale)
            return
        marker = f"Servis #{sale.id} faturalama"
        if self._invoice_exists(sale.customer_id, marker):
            return
        kind = "Tek seferlik"
        note = f"{marker}: {kind} {amount} {sale.para_birimi or 'TL'}."
        sale.billing_proration_note = note
        try:
            self._create_sale_invoice(
                sale,
                note=note,
                amount=amount,
                product_name=sale.servis_gosterim_adi or sale.paket_adi or marker,
            )
        except Exception as exc:
            logger.warning("Faturalama faturası yazılamadı service_id=%s: %s", sale.id, exc)

    def _finalize_pending_proration(self, sale: ServiceSale) -> None:
        if sale.prorated_amount is not None:
            return
        if (sale.commercial_change_type or "") not in {"upgrade", "downgrade"}:
            return
        if sale.previous_fiyat is None or sale.commercial_change_date is None:
            return
        from system.domain.billing_proration import split_month_amount

        split_on = sale.commercial_change_date or sale.faturalama_tarihi
        result = split_month_amount(
            float(sale.previous_fiyat),
            float(sale.fiyat or 0),
            split_on,
        )
        self._store_proration_invoice(sale, result, kind=sale.commercial_change_type)

    def _store_proration_invoice(self, sale: ServiceSale, result: dict, *, kind: str) -> None:
        from system.domain.billing_proration import format_cancel_billing_note, format_split_billing_note

        total = Decimal(str(result["total"]))
        currency = sale.para_birimi or "TL"
        if kind == "iptal":
            note = format_cancel_billing_note(result, currency=currency)
        else:
            note = format_split_billing_note(result, kind=kind, currency=currency)
        sale.prorated_amount = total
        sale.billing_proration_note = note
        self.db.commit()
        try:
            from datetime import timedelta

            from system.services.finance_service import FinanceService

            FinanceService(self.db).create_invoice(
                {
                    "customer_id": sale.customer_id,
                    "issue_date": date.today(),
                    "due_date": date.today() + timedelta(days=15),
                    "currency": "TRY" if (sale.para_birimi or "TL") in {"TL", "TRY", "₺"} else sale.para_birimi,
                    "description": note,
                    "items": [
                        {
                            "product_name": note[:240],
                            "quantity": 1,
                            "unit_price": total,
                            "vat_rate": 20,
                        }
                    ],
                }
            )
        except Exception as exc:
            logger.warning("Kıst faturası yazılamadı service_id=%s: %s", sale.id, exc)

    def apply_commercial_change(
        self,
        service_id: int,
        *,
        kind: str,
        new_speed: str,
        new_price: str,
        transition_date: date,
        actor: dict[str, Any] | None = None,
    ) -> ServiceSale:
        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        if kind not in {"upgrade", "downgrade"}:
            raise ValueError("İşlem upgrade veya downgrade olmalıdır.")
        if (sale.status or "").strip() == "iptal":
            raise ValueError("İptal edilmiş serviste upgrade veya downgrade yapılamaz.")
        if (sale.commercial_stage or "").strip():
            raise ValueError("Bekleyen upgrade, downgrade veya iptal adımı tamamlanmadan yeni ticari değişiklik başlatılamaz.")
        speed = (new_speed or "").strip()
        if not speed:
            raise ValueError("Yeni hız zorunludur.")
        from system.domain.capacity import capacity_rank

        current_rank = capacity_rank(sale.internet_hiz or sale.paket_adi or sale.servis_gosterim_adi)
        next_rank = capacity_rank(speed)
        if current_rank is not None and next_rank is not None:
            if kind == "upgrade" and next_rank <= current_rank:
                raise ValueError("Upgrade için mevcut hızdan daha yüksek bir hız seçin.")
            if kind == "downgrade" and next_rank >= current_rank:
                raise ValueError("Downgrade için mevcut hızdan daha düşük bir hız seçin.")
        price = _to_decimal(new_price)
        if price is None:
            raise ValueError("Yeni fiyat zorunludur.")
        before = self._sale_snapshot(sale)
        sale.previous_fiyat = sale.fiyat
        sale.previous_hiz = sale.internet_hiz or sale.paket_adi
        sale.internet_hiz = speed
        sale.fiyat = price
        from system.domain.service_hierarchy import format_service_display_name

        display = format_service_display_name(sale.l1_servis_adi or "", speed)
        if display in {speed, (sale.l1_servis_adi or "").strip(), "Servis", ""}:
            display = f"{speed} {(sale.l1_servis_adi or '').strip()}".strip()
        sale.paket_adi = display
        sale.servis_gosterim_adi = display
        product_id = self._match_product_id(display, speed)
        if product_id is not None:
            sale.product_id = product_id
        sale.commercial_change_type = kind
        sale.commercial_change_date = transition_date
        sale.prorated_amount = None
        sale.billing_proration_note = "Faturalama tutarı, faturalama adımında ayın kullanılan ve kalan günlerine göre hesaplanır."
        old_status = sale.status
        sale.status = "teklif"
        sale.contract_durum = "teklif"
        sale.commercial_stage = "pending_teknik"
        sale.teklif_giris_tarihi = transition_date
        sale.kurulum_baslangic_tarihi = None
        sale.kurulum_tamamlanma_tarihi = None
        sale.handover_kabul_tarihi = None
        sale.faturalama_tarihi = None
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        after = self._sale_snapshot(sale)
        self.log_status_change(
            sale.id,
            old_status=old_status,
            new_status="teklif",
            changed_by=actor_fields.get("changed_by") or "acc_mnger",
            note="Upgrade" if kind == "upgrade" else "Downgrade",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or "acc_mnger",
            action_kind=kind,
            before_snapshot=before,
            after_snapshot=after,
        )
        return sale

    def _products_match_sql(self) -> str | None:
        from sqlalchemy import inspect

        inspector = inspect(self.db.get_bind())
        if not inspector.has_table("products"):
            return None
        columns = {col["name"] for col in inspector.get_columns("products")}
        select_parts = ["id"]
        if "product_name" in columns:
            select_parts.append("product_name")
        else:
            legacy = _legacy_product_label_column(columns)
            if legacy:
                select_parts.append(f"{legacy} AS product_name")
            else:
                select_parts.append("NULL AS product_name")
        if "speed_or_capacity_option" in columns:
            select_parts.append("speed_or_capacity_option")
        else:
            select_parts.append("NULL AS speed_or_capacity_option")
        return "SELECT " + ", ".join(select_parts) + " FROM products"

    def _match_product_id(self, display_name: str, speed: str) -> int | None:
        sql = self._products_match_sql()
        if not sql:
            return None
        try:
            rows = self.db.execute(text(sql)).mappings().all()
        except Exception as exc:
            logger.warning("Ürün kataloğu okunamadı: %s", exc)
            self.db.rollback()
            raise ValueError("Ürün kataloğu okunamadı.") from exc
        speed_key = (speed or "").strip().casefold()
        display_key = (display_name or "").strip().casefold()
        for row in rows:
            name = (row.get("product_name") or "").strip().casefold()
            option = (row.get("speed_or_capacity_option") or "").strip().casefold()
            if display_key and name == display_key:
                return int(row["id"])
            if speed_key and option == speed_key:
                return int(row["id"])
            if speed_key and speed_key in name:
                return int(row["id"])
        return None

    def revert_commercial_change(self, service_id: int, *, actor: dict[str, Any] | None = None) -> ServiceSale:
        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        kind = (sale.commercial_change_type or "").strip()
        stage = (sale.commercial_stage or "").strip()
        if kind not in {"upgrade", "downgrade"} or stage not in {"pending_teknik", "pending_faturalama"}:
            raise ValueError("Geri alınacak bekleyen upgrade veya downgrade yok.")
        log = self.db.scalars(
            select(ServiceStatusLog)
            .where(
                ServiceStatusLog.service_sale_id == sale.id,
                ServiceStatusLog.action_kind.in_(("upgrade", "downgrade")),
            )
            .order_by(ServiceStatusLog.id.desc())
        ).first()
        snapshot = {}
        if log and log.before_snapshot:
            try:
                snapshot = json.loads(log.before_snapshot)
            except json.JSONDecodeError:
                snapshot = {}
        before = self._sale_snapshot(sale)
        old_status = sale.status
        restored_speed = snapshot.get("internet_hiz") or sale.previous_hiz
        restored_price = snapshot.get("fiyat") if snapshot.get("fiyat") is not None else sale.previous_fiyat
        if not restored_speed:
            raise ValueError("Önceki hız bulunamadı; değişiklik geri alınamadı.")
        sale.internet_hiz = restored_speed
        if restored_price is not None:
            sale.fiyat = _to_decimal(restored_price)
        sale.paket_adi = snapshot.get("paket_adi") or sale.paket_adi
        sale.servis_gosterim_adi = snapshot.get("servis_gosterim_adi") or sale.servis_gosterim_adi
        if snapshot.get("product_id") is not None:
            sale.product_id = snapshot.get("product_id")
        if "catalog_price_key" in snapshot:
            sale.catalog_price_key = snapshot.get("catalog_price_key")
        sale.status = snapshot.get("status") or "faturalama"
        sale.contract_durum = snapshot.get("contract_durum") or sale.status
        sale.commercial_change_type = snapshot.get("commercial_change_type")
        sale.commercial_stage = snapshot.get("commercial_stage")
        sale.commercial_change_date = _to_date(snapshot.get("commercial_change_date"))
        sale.previous_fiyat = _to_decimal(snapshot.get("previous_fiyat"))
        sale.previous_hiz = snapshot.get("previous_hiz")
        sale.prorated_amount = _to_decimal(snapshot.get("prorated_amount"))
        sale.billing_proration_note = snapshot.get("billing_proration_note")
        sale.iptal_nedeni = snapshot.get("iptal_nedeni")
        for field in (
            "teklif_giris_tarihi",
            "kurulum_baslangic_tarihi",
            "kurulum_tamamlanma_tarihi",
            "handover_kabul_tarihi",
            "faturalama_tarihi",
        ):
            if field in snapshot:
                setattr(sale, field, _to_date(snapshot.get(field)))
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        self.log_status_change(
            sale.id,
            old_status=old_status,
            new_status=sale.status or "faturalama",
            changed_by=actor_fields.get("changed_by") or "acc_mnger",
            note="Yanlış hız seçimi iptal edildi",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or "acc_mnger",
            action_kind="commercial_revert",
            before_snapshot=before,
            after_snapshot=self._sale_snapshot(sale),
        )
        return sale

    def confirm_commercial_technical(self, service_id: int, *, changed_by: str, actor: dict[str, Any] | None = None) -> ServiceSale:
        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        if (sale.commercial_stage or "") != "pending_teknik":
            raise ValueError("Teknik onay için bekleyen upgrade veya downgrade yok.")
        if (sale.status or "").strip() != "satis_onay":
            raise ValueError("Teknik onay için servis satış onayına gelmelidir.")
        sale.commercial_stage = "pending_faturalama"
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        self.log_status_change(
            sale.id,
            old_status=sale.status,
            new_status=sale.status,
            changed_by=changed_by or actor_fields.get("changed_by") or "teknik_ekip",
            note="Teknik onay",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or changed_by or "teknik_ekip",
            action_kind="commercial_confirm",
        )
        return sale

    def cancel_service(self, service_id: int, *, reason: str, cancel_on: date, actor: dict[str, Any] | None = None) -> ServiceSale:
        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise ValueError("İptal nedeni zorunludur.")
        if (sale.status or "").strip() == "iptal":
            raise ValueError("Servis zaten iptal edilmiş.")
        if (sale.commercial_stage or "").strip():
            raise ValueError("Bekleyen upgrade, downgrade veya iptal adımı tamamlanmadan yeni iptal başlatılamaz.")
        from system.domain.billing_proration import cancellation_amount
        from system.domain.status_flow import canonical_status
        from system.services.master_data_service import MasterDataService

        before = self._sale_snapshot(sale)
        old_status = sale.status
        sale.iptal_nedeni = clean_reason
        sale.commercial_change_type = "iptal"
        sale.commercial_change_date = cancel_on
        sale.commercial_stage = "pending_release"
        sale.status = "teklif"
        sale.contract_durum = "teklif"
        sale.teklif_giris_tarihi = cancel_on
        sale.kurulum_baslangic_tarihi = None
        sale.kurulum_tamamlanma_tarihi = None
        sale.handover_kabul_tarihi = None
        sale.faturalama_tarihi = None
        sale.billing_proration_note = "İptal faturalaması, iptal kesinleşince ay başından iptal gününe kadar hesaplanır."
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        self.log_status_change(
            sale.id,
            old_status=old_status,
            new_status="teklif",
            changed_by=actor_fields.get("changed_by") or "acc_mnger",
            note="İptal",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or "acc_mnger",
            action_kind="iptal",
            before_snapshot=before,
            after_snapshot=self._sale_snapshot(sale),
        )
        return sale

    def release_cancel_ips(self, service_id: int, *, changed_by: str, actor: dict[str, Any] | None = None) -> ServiceSale:
        from system.services.master_data_service import MasterDataService

        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        if (sale.commercial_stage or "") != "pending_release":
            raise ValueError("IP iadesi için bekleyen iptal yok.")
        if (sale.status or "").strip() != "satis_onay":
            raise ValueError("IP iadesi için servis satış onayına gelmelidir.")
        MasterDataService(self.db).release_to_available(sale.id)
        sale.assigned_ip = None
        sale.commercial_stage = "pending_finalize"
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        self.log_status_change(
            sale.id,
            old_status=sale.status,
            new_status=sale.status,
            changed_by=changed_by or actor_fields.get("changed_by") or "teknik_ekip",
            note="IP iade",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or changed_by or "teknik_ekip",
            action_kind="cancel_release",
        )
        return sale

    def finalize_cancel(self, service_id: int, *, changed_by: str, actor: dict[str, Any] | None = None) -> ServiceSale:
        from system.domain.billing_proration import cancellation_amount

        sale = self.repo.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        if (sale.commercial_stage or "") != "pending_finalize":
            raise ValueError("İptal kesinleştirmeden önce IP iadesi tamamlanmalıdır.")
        cancel_on = sale.commercial_change_date or date.today()
        result = cancellation_amount(float(sale.fiyat or 0), cancel_on)
        old_status = sale.status
        sale.status = "iptal"
        sale.contract_durum = "iptal"
        sale.commercial_stage = None
        self._store_proration_invoice(sale, result, kind="iptal")
        self.db.commit()
        actor_fields = self._actor_fields(actor=actor)
        self.log_status_change(
            sale.id,
            old_status=old_status,
            new_status="iptal",
            changed_by=changed_by or actor_fields.get("changed_by") or "acc_mnger",
            note="İptal kesinleşti",
            actor_user_id=actor_fields.get("actor_user_id"),
            actor_name=actor_fields.get("actor_name"),
            actor_role=actor_fields.get("actor_role") or changed_by or "acc_mnger",
            action_kind="cancel_finalize",
        )
        self._notify_status_change(
            sale,
            old_status=old_status,
            new_status="iptal",
            changed_by=changed_by or "acc_mnger",
            note=sale.iptal_nedeni or "",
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