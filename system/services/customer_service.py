from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from data.models.customer import Customer
from data.models.customer_address import CustomerAddress
from data.models.customer_document import CustomerDocument, REQUIRED_CUSTOMER_DOCS
from data.models.service_sale import ServiceLocation
from data.repositories.customer_repo import CustomerRepository
from system.domain.service_hierarchy import (
    assert_if_customer_code,
    assert_if_location_code,
    next_if_customer_code,
    next_if_location_code,
)

UPLOAD_ROOT = Path(__file__).resolve().parents[2] / "uploads"

ADDRESS_FIELDS = {
    "label",
    "otel_adres",
    "il",
    "ilce",
    "mahalle",
    "sokak_cadde",
    "dis_kapi_no",
    "ic_kapi_no",
    "adres_kodu",
    "lokasyon_kodu",
    "posta_kodu",
    "is_primary",
}

REQUIRED_FAZ0_FIELDS: list[tuple[str, str]] = [
    ("otel_adi", "Müşteri / İşletme Adı"),
    ("firma_unvan", "Firma Ünvanı"),
    ("yetkili_adi", "Yetkili Adı"),
    ("yetkili_soyadi", "Yetkili Soyadı"),
    ("tc_kimlik_no", "TC Kimlik No"),
    ("vergi_no", "Vergi No"),
    ("irtibat_yetkili_telefon", "İrtibat Telefonu"),
    ("irtibat_yetkili_email", "İrtibat E-posta"),
    ("il", "İl"),
    ("ilce", "İlçe"),
    ("otel_adres", "Açık Adres"),
]


def _format_phone(value: str | None) -> str | None:
    if not value:
        return value
    cleaned = re.sub(r"\D", "", value)
    if cleaned and not cleaned.startswith("0") and len(cleaned) == 10:
        cleaned = "0" + cleaned
    return cleaned[:11] if cleaned else value


def _format_email(value: str | None) -> str | None:
    return value.lower().strip() if value else value


def _title_case(value: str | None) -> str | None:
    if not value:
        return value
    return " ".join(w[:1].upper() + w[1:].lower() for w in value.split())


class CustomerService:
    IDENTITY_FIELDS = {
        "musteri_no",
        "otel_adi",
        "firma_unvan",
        "otel_adres",
        "il",
        "ilce",
        "mahalle",
        "sokak_cadde",
        "dis_kapi_no",
        "ic_kapi_no",
        "adres_kodu",
        "posta_kodu",
        "irtibat_yetkili_email",
        "irtibat_yetkili_telefon",
        "abone_email",
        "tesis_telefon",
        "yetkili_kisi",
        "yetkili_adi",
        "yetkili_soyadi",
        "tc_kimlik_no",
        "kimlik_seri_no",
        "musteri_tipi",
        "abone_uyruk",
        "abone_kimlik_tipi",
        "abone_kimlik_aidiyeti",
        "vergi_dairesi",
        "vergi_no",
        "durum",
    }

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = CustomerRepository(db)
        CustomerDocument.__table__.create(bind=self.db.get_bind(), checkfirst=True)

    def list_customers(self, q: str | None = None, durum: str | None = "aktif") -> list[Customer]:
        return self.repo.list(q=q, durum=durum)

    def get(self, customer_id: int) -> Customer | None:
        return self.repo.get(customer_id)

    def _normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = {k: v for k, v in payload.items() if k in self.IDENTITY_FIELDS}
        if "otel_adi" in data:
            data["otel_adi"] = _title_case(data["otel_adi"])
        if "firma_unvan" in data:
            data["firma_unvan"] = _title_case(data["firma_unvan"])
        for name_field in ("yetkili_adi", "yetkili_soyadi", "yetkili_kisi"):
            if name_field in data:
                data[name_field] = _title_case(data[name_field])
        for phone in ("irtibat_yetkili_telefon", "tesis_telefon"):
            if phone in data:
                data[phone] = _format_phone(data[phone])
        for email in ("irtibat_yetkili_email", "abone_email"):
            if email in data:
                data[email] = _format_email(data[email])
        if "tc_kimlik_no" in data and data["tc_kimlik_no"]:
            data["tc_kimlik_no"] = re.sub(r"\D", "", str(data["tc_kimlik_no"]))[:11]
        if "vergi_no" in data and data["vergi_no"]:
            data["vergi_no"] = re.sub(r"\D", "", str(data["vergi_no"]))
        return data

    def _normalize_address(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = {k: v for k, v in payload.items() if k in ADDRESS_FIELDS}
        if "label" in data and data["label"]:
            data["label"] = _title_case(str(data["label"]))
        if "is_primary" in data:
            data["is_primary"] = bool(data["is_primary"])
        return data

    def _validate_faz0_fields(self, data: dict[str, Any]) -> None:
        missing = [label for field, label in REQUIRED_FAZ0_FIELDS if not (str(data.get(field) or "").strip())]
        if missing:
            raise ValueError(f"Faz 0 yerli müşteri kaydı için zorunlu alanlar eksik: {', '.join(missing)}")
        tckn = data.get("tc_kimlik_no") or ""
        if len(tckn) != 11:
            raise ValueError("TC Kimlik No 11 haneli olmalıdır.")
        vkn = data.get("vergi_no") or ""
        if len(vkn) not in {10, 11}:
            raise ValueError("Vergi No 10 veya 11 haneli olmalıdır.")

    def _validate_required_documents(self, documents: dict[str, dict[str, Any]] | None) -> None:
        docs = documents or {}
        missing_docs = [
            label
            for doc_key, label in REQUIRED_CUSTOMER_DOCS
            if not docs.get(doc_key) or not docs[doc_key].get("content")
        ]
        if missing_docs:
            raise ValueError(
                f"Müşteri kaydı tamamlanamadı. Zorunlu şirket belgeleri yüklenmelidir: {', '.join(missing_docs)}"
            )

    def _save_customer_documents(
        self, customer_id: int, documents: dict[str, dict[str, Any]]
    ) -> list[CustomerDocument]:
        customer_dir = UPLOAD_ROOT / "customers" / str(customer_id)
        customer_dir.mkdir(parents=True, exist_ok=True)
        saved_records: list[CustomerDocument] = []

        for doc_type, item in documents.items():
            content: bytes = item.get("content") or b""
            if not content:
                continue
            orig_name = Path(item.get("filename") or f"{doc_type}.bin").name
            ext = Path(orig_name).suffix.lower()
            safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(orig_name).stem)[:40] or doc_type
            unique_name = f"{doc_type}_{safe_stem}_{uuid.uuid4().hex[:8]}{ext}"
            full_path = customer_dir / unique_name
            full_path.write_bytes(content)

            rel_path = str(full_path.relative_to(Path(__file__).resolve().parents[2])).replace("\\", "/")
            rec = CustomerDocument(
                customer_id=customer_id,
                scope="customer",
                doc_type=doc_type,
                original_filename=orig_name,
                stored_path=rel_path,
                content_type=item.get("content_type"),
                file_size=len(content),
            )
            self.db.add(rec)
            saved_records.append(rec)

        self.db.commit()
        return saved_records

    def list_documents(self, customer_id: int) -> list[CustomerDocument]:
        stmt = (
            select(CustomerDocument)
            .where(CustomerDocument.customer_id == customer_id)
            .order_by(CustomerDocument.id.asc())
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_document(self, customer_id: int, doc_id: int) -> CustomerDocument | None:
        stmt = select(CustomerDocument).where(
            CustomerDocument.id == doc_id,
            CustomerDocument.customer_id == customer_id,
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def generate_unique_location_code(self, customer_id: int) -> str:
        from system.services.master_data_service import MasterDataService

        MasterDataService(self.db).ensure_schema()
        customer = self.repo.get(customer_id, include_services=False)
        cust_code = customer.musteri_no if customer and customer.musteri_no else f"IF{customer_id:04d}"
        try:
            cust_code = assert_if_customer_code(cust_code)
        except ValueError:
            cust_code = f"IF{int(customer_id):04d}"
        existing = set(self.db.execute(select(ServiceLocation.lokasyon_kodu)).scalars().all())
        existing.update(
            code
            for code in self.db.execute(select(CustomerAddress.lokasyon_kodu)).scalars().all()
            if code
        )
        existing.update(
            code
            for code in self.db.execute(select(CustomerAddress.adres_kodu)).scalars().all()
            if code
        )
        return next_if_location_code(cust_code, existing)

    def _sync_primary_flat(self, customer_id: int) -> None:
        customer = self.repo.get(customer_id)
        if not customer:
            return
        primary = next((a for a in (customer.addresses or []) if a.is_primary), None)
        if primary is None and customer.addresses:
            primary = customer.addresses[0]
        if not primary:
            return
        self.repo.update(
            customer_id,
            {
                "otel_adres": primary.otel_adres,
                "il": primary.il,
                "ilce": primary.ilce,
                "mahalle": primary.mahalle,
                "sokak_cadde": primary.sokak_cadde,
                "dis_kapi_no": primary.dis_kapi_no,
                "ic_kapi_no": primary.ic_kapi_no,
                "adres_kodu": primary.adres_kodu,
                "posta_kodu": primary.posta_kodu,
            },
        )
    def list_service_documents(
        self, service_sale_id: int, *, customer_id: int | None = None
    ) -> list[CustomerDocument]:
        stmt = select(CustomerDocument).where(CustomerDocument.service_sale_id == service_sale_id)
        if customer_id is not None:
            stmt = stmt.where(CustomerDocument.customer_id == customer_id)
        stmt = stmt.order_by(CustomerDocument.uploaded_at.desc(), CustomerDocument.id.desc())
        return list(self.db.execute(stmt).scalars().all())

    def get_customer_documents_grouped(
        self, customer_id: int
    ) -> dict[str, list[CustomerDocument]]:
        docs = self.list_documents(customer_id)
        master_types = {"msa", "cerceve_sozlesmesi", "genel_sozlesme"}
        addendum_types = {"servis_sozlesmesi", "ek_sozlesme"}

        return {
            "all": docs,
            "master_contracts": [
                d for d in docs if d.service_sale_id is None and d.doc_type in master_types
            ],
            "service_contracts": [
                d for d in docs if d.doc_type in addendum_types
            ],
            "order_forms": [
                d for d in docs if d.doc_type == "siparis_formu"
            ],
            "general_files": [
                d
                for d in docs
                if d.service_sale_id is None
                and d.doc_type not in master_types
                and d.doc_type not in addendum_types
                and d.doc_type != "siparis_formu"
            ],
        }

    def _ensure_primary_from_flat(self, customer: Customer) -> None:
        if customer.addresses:
            return
        has_any = any(
            [
                customer.otel_adres,
                customer.il,
                customer.ilce,
                customer.mahalle,
                customer.sokak_cadde,
                customer.adres_kodu,
            ]
        )
        if not has_any:
            return
        self.repo.add_address(
            customer.id,
            {
                "label": "Ana Adres",
                "otel_adres": customer.otel_adres,
                "il": customer.il,
                "ilce": customer.ilce,
                "mahalle": customer.mahalle,
                "sokak_cadde": customer.sokak_cadde,
                "dis_kapi_no": customer.dis_kapi_no,
                "ic_kapi_no": customer.ic_kapi_no,
                "adres_kodu": customer.adres_kodu,
                "posta_kodu": customer.posta_kodu,
                "is_primary": True,
            },
        )

    def _ensure_service_location_for_address(
        self, customer_id: int, addr: CustomerAddress
    ) -> ServiceLocation:
        existing = self.db.execute(
            select(ServiceLocation).where(
                ServiceLocation.customer_id == customer_id,
                ServiceLocation.address_id == addr.id,
            )
        ).scalar_one_or_none()
        if existing:
            return existing

        label = (addr.label or f"Lokasyon #{addr.id}").strip()
        by_name = self.db.execute(
            select(ServiceLocation).where(
                ServiceLocation.customer_id == customer_id,
                ServiceLocation.lokasyon_adi == label,
            )
        ).scalar_one_or_none()
        if by_name:
            if by_name.address_id is None:
                by_name.address_id = addr.id
                self.db.flush()
            return by_name

        preferred = (getattr(addr, "lokasyon_kodu", None) or addr.adres_kodu or "").strip()
        try:
            code = assert_if_location_code(preferred) if preferred else ""
        except ValueError:
            code = ""
        if not code:
            code = self.generate_unique_location_code(customer_id)[:30]
        if not addr.lokasyon_kodu:
            addr.lokasyon_kodu = code
            self.db.flush()

        loc = ServiceLocation(
            customer_id=customer_id,
            address_id=addr.id,
            lokasyon_kodu=code,
            lokasyon_adi=label[:255],
            il=(addr.il or "").strip()[:100] or None,
            ilce=(addr.ilce or "").strip()[:100] or None,
            acik_adres=(addr.otel_adres or "").strip() or None,
        )
        self.db.add(loc)
        self.db.commit()
        self.db.refresh(loc)
        return loc
    def create(
        self,
        payload: dict[str, Any],
        addresses: list[dict[str, Any]] | None = None,
        documents: dict[str, dict[str, Any]] | None = None,
    ) -> Customer:
        data = self._normalize(payload)
        self._validate_faz0_fields(data)
        self._validate_required_documents(documents)
        if not data.get("yetkili_kisi"):
            full_name = f"{data.get('yetkili_adi') or ''} {data.get('yetkili_soyadi') or ''}".strip()
            if full_name:
                data["yetkili_kisi"] = full_name
        supplied_code = (data.get("musteri_no") or "").strip()
        if supplied_code:
            data["musteri_no"] = assert_if_customer_code(supplied_code)
        else:
            existing_nos = set(self.db.execute(select(Customer.musteri_no)).scalars().all())
            data["musteri_no"] = next_if_customer_code(existing_nos)

        data.setdefault("durum", "aktif")
        customer = self.repo.create(data)

        self._save_customer_documents(customer.id, documents or {})

        addr_list = list(addresses or [])
        if not addr_list and any(data.get(k) for k in ("otel_adres", "il", "ilce", "adres_kodu")):
            addr_list = [
                {
                    "label": "Ana Adres",
                    "otel_adres": data.get("otel_adres"),
                    "il": data.get("il"),
                    "ilce": data.get("ilce"),
                    "mahalle": data.get("mahalle"),
                    "sokak_cadde": data.get("sokak_cadde"),
                    "dis_kapi_no": data.get("dis_kapi_no"),
                    "ic_kapi_no": data.get("ic_kapi_no"),
                    "adres_kodu": data.get("adres_kodu"),
                    "posta_kodu": data.get("posta_kodu"),
                    "is_primary": True,
                }
            ]
        for i, raw in enumerate(addr_list):
            a = self._normalize_address(raw)
            if i == 0 and "is_primary" not in a:
                a["is_primary"] = True
            code = self.generate_unique_location_code(customer.id)
            a["lokasyon_kodu"] = code
            a["adres_kodu"] = code
            self.repo.add_address(customer.id, a)
        if addr_list:
            self._sync_primary_flat(customer.id)
        return self.repo.get(customer.id) or customer

    def update(self, customer_id: int, payload: dict[str, Any]) -> Customer:
        data = self._normalize(payload)
        if (data.get("musteri_no") or "").strip():
            data["musteri_no"] = assert_if_customer_code(data["musteri_no"])
        customer = self.repo.update(customer_id, data)
        if not customer:
            raise ValueError("Müşteri bulunamadı")
        return customer

    def add_address(self, customer_id: int, payload: dict[str, Any]) -> CustomerAddress:
        if not self.repo.get(customer_id, include_services=False):
            raise ValueError("Müşteri bulunamadı")
        normalized = self._normalize_address(payload)
        customer = self.repo.get(customer_id, include_services=False)
        customer_code = getattr(customer, "musteri_no", None) if customer else None
        supplied = (normalized.get("lokasyon_kodu") or normalized.get("adres_kodu") or "").strip()
        if supplied:
            code = assert_if_location_code(supplied, customer_code)
        else:
            code = self.generate_unique_location_code(customer_id)
        normalized["lokasyon_kodu"] = code
        normalized["adres_kodu"] = code
        addr = self.repo.add_address(customer_id, normalized)
        self._ensure_service_location_for_address(customer_id, addr)
        if addr.is_primary:
            self._sync_primary_flat(customer_id)
        return addr

    def update_address(self, address_id: int, payload: dict[str, Any]) -> CustomerAddress:
        addr = self.repo.update_address(address_id, self._normalize_address(payload))
        if not addr:
            raise ValueError("Adres bulunamadı")
        if addr.is_primary:
            self._sync_primary_flat(addr.customer_id)
        return addr

    def delete_address(self, address_id: int) -> None:
        addr = self.db.get(CustomerAddress, address_id)
        if not addr:
            raise ValueError("Adres bulunamadı")
        customer_id = addr.customer_id
        self.repo.delete_address(address_id)
        remaining = self.repo.get(customer_id)
        if remaining and remaining.addresses and not any(a.is_primary for a in remaining.addresses):
            remaining.addresses[0].is_primary = True
            self.db.commit()
            self._sync_primary_flat(customer_id)

    def ensure_addresses(self, customer_id: int) -> Customer:
        customer = self.repo.get(customer_id)
        if not customer:
            raise ValueError("Müşteri bulunamadı")
        self._ensure_primary_from_flat(customer)
        return self.repo.get(customer_id) or customer

    def get_customer_with_locations_and_services(self, customer_id: int) -> Customer | None:
        customer = self.repo.get(customer_id)
        if not customer:
            return None
        self._ensure_primary_from_flat(customer)
        return self.repo.get(customer_id)