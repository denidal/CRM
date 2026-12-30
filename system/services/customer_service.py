from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from data.models.customer import Customer
from data.models.customer_address import CustomerAddress
from data.models.customer_document import CustomerDocument, REQUIRED_CUSTOMER_DOCS
from data.models.service_sale import ServiceLocation
from data.repositories.customer_repo import CustomerRepository
from system.domain.customer_identity import (
    DuplicateCustomerNameError,
    collapse_customer_name,
    is_international_flag,
    normalize_customer_name,
)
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
    ("firma_unvan", "Müşteri Unvanı"),
    ("yetkili_adi", "Yetkili Adı"),
    ("yetkili_soyadi", "Yetkili Soyadı"),
    ("irtibat_yetkili_telefon", "İrtibat Telefonu"),
    ("irtibat_yetkili_email", "İrtibat E-posta"),
    ("il", "İl"),
    ("ilce", "İlçe"),
    ("otel_adres", "Açık Adres"),
    ("faturalama_adresi", "Faturalama Adresi"),
    ("faturalama_para_birimi", "Faturalama Para Birimi"),
    ("odeme_vade_suresi", "Ödeme Vade Süresi"),
]

CONTACT_BLOCKS: list[tuple[str, str, bool]] = [
    ("finans", "Varsayılan Finans Kontak", False),
    ("teknik", "Varsayılan Teknik Kontak", False),
    ("imza", "İmza Sirküleri Yetkilisi", True),
]

DATE_FIELDS = {
    "finans_dogum_tarihi",
    "teknik_dogum_tarihi",
    "imza_dogum_tarihi",
    "imza_evrak_gecerlilik_tarihi",
    "gonderilen_sozlesme_tarihi",
}

BOOL_FIELDS = {
    "is_international",
    "finans_yabanci",
    "teknik_yabanci",
    "imza_yabanci",
}

CARD_TRIGGER_FIELDS = {
    "is_international",
    "faturalama_adresi",
    "faturalama_para_birimi",
    "odeme_vade_suresi",
    "finans_ad_soyad",
    "teknik_ad_soyad",
    "imza_ad_soyad",
}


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


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    return date.fromisoformat(raw[:10])


def _as_bool(value: Any) -> bool:
    return is_international_flag(value) if not isinstance(value, bool) else value


class CustomerService:
    IDENTITY_FIELDS = {
        "musteri_no",
        "otel_adi",
        "otel_adi_key",
        "firma_unvan",
        "is_international",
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
        "faturalama_adresi",
        "faturalama_para_birimi",
        "odeme_vade_suresi",
        "finans_ad_soyad",
        "finans_kimlik_no",
        "finans_kimlik_tipi",
        "finans_kimlik_belge_no",
        "finans_dogum_tarihi",
        "finans_email",
        "finans_telefon",
        "finans_yabanci",
        "teknik_ad_soyad",
        "teknik_kimlik_no",
        "teknik_kimlik_tipi",
        "teknik_kimlik_belge_no",
        "teknik_dogum_tarihi",
        "teknik_email",
        "teknik_telefon",
        "teknik_yabanci",
        "imza_ad_soyad",
        "imza_kimlik_no",
        "imza_kimlik_tipi",
        "imza_kimlik_belge_no",
        "imza_dogum_tarihi",
        "imza_email",
        "imza_telefon",
        "imza_yabanci",
        "imza_evrak_gecerlilik_tarihi",
        "gonderilen_sozlesme_adi",
        "gonderilen_sozlesme_tarihi",
        "gonderilen_sozlesme_notu",
        "durum",
    }

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = CustomerRepository(db)
        CustomerDocument.__table__.create(bind=self.db.get_bind(), checkfirst=True)

    def list_customers(self, q: str | None = None, durum: str | None = "aktif") -> list[Customer]:
        return self.repo.list(q=q, durum=durum)

    def get_by_public_id(self, public_id: str) -> Customer | None:
        from system.domain.customer_public import is_public_customer_id

        if not is_public_customer_id(public_id):
            return None
        return self.repo.get_by_public_id(public_id)

    def get(self, customer_id: int) -> Customer | None:
        return self.repo.get(customer_id)

    def _normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = {k: v for k, v in payload.items() if k in self.IDENTITY_FIELDS}
        if "otel_adi" in data:
            data["otel_adi"] = collapse_customer_name(_title_case(data["otel_adi"]) or "")
            data["otel_adi_key"] = normalize_customer_name(data["otel_adi"])
        if "firma_unvan" in data:
            data["firma_unvan"] = _title_case(data["firma_unvan"])
        for name_field in ("yetkili_adi", "yetkili_soyadi", "yetkili_kisi"):
            if name_field in data:
                data[name_field] = _title_case(data[name_field])
        for phone in (
            "irtibat_yetkili_telefon",
            "tesis_telefon",
            "finans_telefon",
            "teknik_telefon",
            "imza_telefon",
        ):
            if phone in data:
                data[phone] = _format_phone(data[phone])
        for email in (
            "irtibat_yetkili_email",
            "abone_email",
            "finans_email",
            "teknik_email",
            "imza_email",
        ):
            if email in data:
                data[email] = _format_email(data[email])
        if "tc_kimlik_no" in data and data["tc_kimlik_no"]:
            data["tc_kimlik_no"] = re.sub(r"\D", "", str(data["tc_kimlik_no"]))[:11]
        for kimlik in ("finans_kimlik_no", "teknik_kimlik_no", "imza_kimlik_no"):
            if kimlik in data and data[kimlik]:
                raw = str(data[kimlik]).strip()
                digits = re.sub(r"\D", "", raw)
                data[kimlik] = digits[:11] if digits and len(digits) >= 11 else raw
        if "vergi_no" in data and data["vergi_no"]:
            data["vergi_no"] = re.sub(r"\D", "", str(data["vergi_no"]))
        if "faturalama_para_birimi" in data:
            currency = str(data.get("faturalama_para_birimi") or "TL").strip().upper() or "TL"
            data["faturalama_para_birimi"] = currency[:10]
        for field in DATE_FIELDS:
            if field in data:
                data[field] = _parse_date(data[field])
        for field in BOOL_FIELDS:
            if field in data:
                data[field] = _as_bool(data[field])
        return data

    def _normalize_address(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = {k: v for k, v in payload.items() if k in ADDRESS_FIELDS}
        if "label" in data and data["label"]:
            data["label"] = _title_case(str(data["label"]))
        if "is_primary" in data:
            data["is_primary"] = bool(data["is_primary"])
        return data

    def _assert_unique_name(self, otel_adi: str | None, exclude_id: int | None = None) -> None:
        key = normalize_customer_name(otel_adi)
        if not key:
            raise ValueError("Müşteri / İşletme Adı zorunludur.")
        stmt = select(Customer).where(Customer.otel_adi_key == key)
        if exclude_id is not None:
            stmt = stmt.where(Customer.id != exclude_id)
        existing = self.db.execute(stmt).scalars().first()
        if existing:
            raise DuplicateCustomerNameError(existing.otel_adi or otel_adi or key)
        rows = self.db.execute(select(Customer.id, Customer.otel_adi, Customer.otel_adi_key)).all()
        for row_id, name, stored_key in rows:
            if exclude_id is not None and int(row_id) == int(exclude_id):
                continue
            if normalize_customer_name(name) == key or (stored_key or "") == key:
                raise DuplicateCustomerNameError(name or otel_adi or key)

    def _validate_contact(self, data: dict[str, Any], prefix: str, label: str, extra_date: bool) -> None:
        required = [
            (f"{prefix}_ad_soyad", f"{label} Ad Soyad"),
            (f"{prefix}_dogum_tarihi", f"{label} Doğum Tarihi"),
            (f"{prefix}_email", f"{label} E-posta"),
            (f"{prefix}_telefon", f"{label} Telefon"),
        ]
        missing = [item_label for field, item_label in required if not str(data.get(field) or "").strip()]
        if extra_date and not data.get("imza_evrak_gecerlilik_tarihi"):
            missing.append("İmza Sirküleri Evrak Geçerlilik Tarihi")
        if missing:
            raise ValueError(f"{label} için zorunlu alanlar eksik: {', '.join(missing)}")

        foreign = bool(data.get(f"{prefix}_yabanci"))
        kimlik_no = str(data.get(f"{prefix}_kimlik_no") or "").strip()
        kimlik_tipi = str(data.get(f"{prefix}_kimlik_tipi") or "").strip()
        belge_no = str(data.get(f"{prefix}_kimlik_belge_no") or "").strip()
        if foreign:
            if not kimlik_tipi or not belge_no:
                raise ValueError(f"{label}: yabancı kontak için Kimlik Tipi ve Kimlik Belge No zorunludur.")
        else:
            digits = re.sub(r"\D", "", kimlik_no)
            if len(digits) != 11:
                raise ValueError(f"{label}: ulusal kontak için T.C. Kimlik No 11 haneli olmalıdır.")

    def _validate_faz0_fields(self, data: dict[str, Any], *, require_card: bool = True) -> None:
        missing = [label for field, label in REQUIRED_FAZ0_FIELDS if not (str(data.get(field) or "").strip())]
        international = bool(data.get("is_international"))
        if not international:
            if not str(data.get("vergi_dairesi") or "").strip():
                missing.append("Vergi Dairesi")
            if not str(data.get("vergi_no") or "").strip():
                missing.append("Vergi No")
            tckn = data.get("tc_kimlik_no") or ""
            if len(str(tckn)) != 11:
                raise ValueError("Ulusal müşteri için TC Kimlik No 11 haneli olmalıdır.")
        else:
            if not str(data.get("abone_kimlik_tipi") or data.get("kimlik_seri_no") or "").strip():
                missing.append("Kimlik Tipi")
            if not str(data.get("kimlik_seri_no") or "").strip():
                missing.append("Kimlik Belge No")
        if missing:
            scope = "Yurtdışı" if international else "Ulusal"
            raise ValueError(f"{scope} müşteri kaydı için zorunlu alanlar eksik: {', '.join(missing)}")
        vkn = data.get("vergi_no") or ""
        if vkn and len(str(vkn)) not in {10, 11}:
            raise ValueError("Vergi No 10 veya 11 haneli olmalıdır.")
        if require_card:
            for prefix, label, extra in CONTACT_BLOCKS:
                self._validate_contact(data, prefix, label, extra)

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
        master_types = {"msa", "cerceve_sozlesmesi", "genel_sozlesme", "gonderilen_sozlesme"}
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
        data.pop("musteri_no", None)
        data.setdefault("is_international", False)
        data.setdefault("faturalama_para_birimi", "TL")
        self._validate_faz0_fields(data, require_card=True)
        self._assert_unique_name(data.get("otel_adi"))
        self._validate_required_documents(documents)
        if not data.get("yetkili_kisi"):
            full_name = f"{data.get('yetkili_adi') or ''} {data.get('yetkili_soyadi') or ''}".strip()
            if full_name:
                data["yetkili_kisi"] = full_name
        existing_nos = set(self.db.execute(select(Customer.musteri_no)).scalars().all())
        data["musteri_no"] = next_if_customer_code(existing_nos)
        from system.domain.customer_public import new_customer_public_id

        data["public_id"] = new_customer_public_id()

        data.setdefault("durum", "aktif")
        try:
            customer = self.repo.create(data)
        except IntegrityError as exc:
            self.db.rollback()
            raise DuplicateCustomerNameError(data.get("otel_adi") or "") from exc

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
        existing = self.repo.get(customer_id, include_services=False, include_addresses=False)
        if not existing:
            raise ValueError("Müşteri bulunamadı")
        data = self._normalize(payload)
        data.pop("musteri_no", None)
        if "otel_adi" in data:
            self._assert_unique_name(data.get("otel_adi"), exclude_id=customer_id)
        require_card = any(key in payload for key in CARD_TRIGGER_FIELDS)
        if require_card:
            merged = {
                field: getattr(existing, field, None)
                for field in self.IDENTITY_FIELDS
                if field != "otel_adi_key"
            }
            merged.update(data)
            self._validate_faz0_fields(merged, require_card=True)
        try:
            customer = self.repo.update(customer_id, data)
        except IntegrityError as exc:
            self.db.rollback()
            raise DuplicateCustomerNameError(data.get("otel_adi") or existing.otel_adi) from exc
        if not customer:
            raise ValueError("Müşteri bulunamadı")
        if any(key in payload for key in ("il", "ilce", "otel_adres")):
            full = self.repo.get(customer_id)
            primary = next((a for a in (getattr(full, "addresses", None) or []) if a.is_primary), None)
            if primary is None and getattr(full, "addresses", None):
                primary = full.addresses[0]
            if primary is not None:
                if payload.get("otel_adres"):
                    primary.otel_adres = str(payload.get("otel_adres")).strip() or primary.otel_adres
                if payload.get("il"):
                    primary.il = str(payload.get("il")).strip() or primary.il
                if payload.get("ilce"):
                    primary.ilce = str(payload.get("ilce")).strip() or primary.ilce
                self.db.commit()
        return self.repo.get(customer_id) or customer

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
        return self.repo.get(customer_id)

    def get_customer_with_locations_and_services(self, customer_id: int) -> Customer | None:
        customer = self.repo.get(customer_id)
        if not customer:
            return None
        self._ensure_primary_from_flat(customer)
        return self.repo.get(customer_id)
