"""Shared UI helpers for visuals (kalan süre, paket listeleri)."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

STATUS_LOG_PAGE_SIZE = 5


def hotspot_paketleri() -> list[str]:
    return [
        f"Hotspot&5651 Loglama - {mbps}Mbps Throughput"
        for mbps in range(50, 1001, 50)
    ]


def internet_hizleri() -> list[str]:
    return [f"{mbps}/{mbps}" for mbps in range(50, 1001, 50)]


def sozlesme_sureleri() -> list[str]:
    return ["1 Yıl", "2 Yıl", "3 Yıl", "4 Yıl", "5 Yıl"]


def remaining_days(end: date | datetime | str | None, today: date | None = None) -> int | None:
    if not end:
        return None
    if isinstance(end, datetime):
        end_d = end.date()
    elif isinstance(end, date):
        end_d = end
    else:
        try:
            end_d = date.fromisoformat(str(end)[:10])
        except ValueError:
            return None
    base = today or date.today()
    return (end_d - base).days


def remaining_label(end: date | datetime | str | None) -> str:
    days = remaining_days(end)
    if days is None:
        return "—"
    if days < 0:
        return f"{abs(days)} gün geçti"
    if days == 0:
        return "Bugün bitiyor"
    return f"{days} gün kaldı"


def remaining_tone(end: date | datetime | str | None) -> str:
    days = remaining_days(end)
    if days is None:
        return "muted"
    if days < 0:
        return "danger"
    if days < 60:
        return "warn"
    return "ok"


def _norm_currency(currency: str | None) -> str:
    cur = (currency or "TL").strip().upper()
    if cur in {"TL", "TRY", "₺"}:
        return "₺"
    if cur in {"USD", "$", "US$"}:
        return "USD"
    return currency or "TL"


def money(value: Any, currency: str | None = "TL") -> str:
    if value is None or value == "":
        return "—"
    try:
        amount = float(Decimal(str(value)))
    except Exception:
        return str(value)
    cur = _norm_currency(currency)
    # Hotspot-style USD often shown without trailing zeros noise
    if cur == "USD":
        formatted = f"{amount:,.3f}".replace(",", "X").replace(".", ",").replace("X", ".")
        if formatted.endswith(",000"):
            formatted = formatted[:-4]
        elif "," in formatted:
            formatted = formatted.rstrip("0").rstrip(",")
        return f"{formatted} USD"
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if formatted.endswith(",00"):
        formatted = formatted[:-3]
    elif formatted.endswith("0") and "," in formatted:
        formatted = formatted[:-1]
    if cur == "₺":
        return f"{formatted} ₺"
    return f"{formatted} {cur}"


def format_tr_date(value: date | datetime | str | None) -> str:
    if not value:
        return "—"
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        try:
            d = date.fromisoformat(str(value)[:10])
        except ValueError:
            return str(value)
    return d.strftime("%d.%m.%Y")


def is_ready_status(durum: str | None) -> bool:
    if not durum:
        return False
    return durum.strip().casefold() in {"hazır", "hazir", "aktif", "ready"}


from typing import Any


def _location_attr(sale: Any, rel_name: str, attr: str) -> Any:
    location = getattr(sale, rel_name, None)
    if location is not None:
        value = getattr(location, attr, None)
        if value is not None:
            return value
    if rel_name == "location" and attr == "lokasyon_adi":
        return getattr(sale, "lokasyon_adi", None)
    if rel_name == "location" and attr == "lokasyon_kodu":
        return getattr(sale, "lokasyon_kodu", None)
    if rel_name == "b_location" and attr == "lokasyon_adi":
        return getattr(sale, "b_lokasyon_adi", None)
    if rel_name == "b_location" and attr == "lokasyon_kodu":
        return getattr(sale, "b_lokasyon_kodu", None)
    return None


def sale_dict(s: Any) -> dict[str, Any]:
    """Serialize a ServiceSale ORM instance (or mapping) for template rendering."""
    if isinstance(s, dict):
        is_rel = bool(s.get("is_related") if "is_related" in s else s.get("is_related_service", False))
        return {
            **s,
            "is_related": is_rel,
            "is_related_service": is_rel,
            "related_service_id": s.get("related_service_id"),
            "b_location_id": s.get("b_location_id"),
            "b_ucu": s.get("b_ucu"),
        }

    is_rel = bool(getattr(s, "is_related_service", False) or getattr(s, "is_related", False))
    return {
        "id": getattr(s, "id", None),
        "customer_id": getattr(s, "customer_id", None),
        "customer_public_id": getattr(getattr(s, "customer", None), "public_id", None),
        "location_id": getattr(s, "location_id", None),
        "b_location_id": getattr(s, "b_location_id", None),
        "product_id": getattr(s, "product_id", None),
        "product_name": getattr(s, "product_name", None),
        "service_type": getattr(s, "service_type", None),
        "status": getattr(s, "status", None),
        "durum": getattr(s, "status", None),
        "contract_durum": getattr(s, "contract_durum", None),
        "is_related": is_rel,
        "is_related_service": is_rel,
        "related_service_id": getattr(s, "related_service_id", None),
        "l1_servis_adi": getattr(s, "l1_servis_adi", None),
        "billing_frequency": getattr(s, "billing_frequency", None),
        "servis_gosterim_adi": getattr(s, "servis_gosterim_adi", None),
        "a_ucu": getattr(s, "a_ucu", None),
        "b_ucu": getattr(s, "b_ucu", None),
        "paket_adi": getattr(s, "paket_adi", None),
        "internet_hiz": getattr(s, "internet_hiz", None),
        "taahhut_suresi": getattr(s, "taahhut_suresi", None),
        "catalog_price_key": getattr(s, "catalog_price_key", None),
        "fiyat": getattr(s, "fiyat", None),
        "para_birimi": getattr(s, "para_birimi", None),
        "sozlesme_no": getattr(s, "sozlesme_no", None),
        "siparis_formu_no": getattr(s, "siparis_formu_no", None),
        "sozlesme_suresi": getattr(s, "sozlesme_suresi", None),
        "sozlesme_baslangic_tarihi": getattr(s, "sozlesme_baslangic_tarihi", None),
        "sozlesme_bitis_tarihi": getattr(s, "sozlesme_bitis_tarihi", None),
        "tahmini_kurulum_tarihi": getattr(s, "tahmini_kurulum_tarihi", None),
        "teklif_giris_tarihi": getattr(s, "teklif_giris_tarihi", None),
        "kurulum_baslangic_tarihi": getattr(s, "kurulum_baslangic_tarihi", None),
        "kurulum_tamamlanma_tarihi": getattr(s, "kurulum_tamamlanma_tarihi", None),
        "handover_kabul_tarihi": getattr(s, "handover_kabul_tarihi", None),
        "faturalama_tarihi": getattr(s, "faturalama_tarihi", None),
        "commercial_change_type": getattr(s, "commercial_change_type", None),
        "commercial_stage": getattr(s, "commercial_stage", None),
        "commercial_change_date": getattr(s, "commercial_change_date", None),
        "previous_fiyat": getattr(s, "previous_fiyat", None),
        "previous_hiz": getattr(s, "previous_hiz", None),
        "prorated_amount": getattr(s, "prorated_amount", None),
        "billing_proration_note": getattr(s, "billing_proration_note", None),
        "iptal_nedeni": getattr(s, "iptal_nedeni", None),
        "orijinal_sozlesme_no": getattr(s, "orijinal_sozlesme_no", None),
        "acc_mnger": getattr(s, "acc_mnger", None),
        "sales_channel": getattr(s, "sales_channel", None),
        "provider_code": getattr(s, "provider_code", None),
        "equipment_ownership": getattr(s, "equipment_ownership", None),
        "pop_id": getattr(s, "pop_id", None),
        "pop_kodu": getattr(s, "pop_kodu", None),
        "pop_adi": getattr(s, "pop_adi", None),
        "lokasyon_kodu": _location_attr(s, "location", "lokasyon_kodu"),
        "lokasyon_adi": _location_attr(s, "location", "lokasyon_adi"),
        "b_lokasyon_kodu": _location_attr(s, "b_location", "lokasyon_kodu"),
        "b_lokasyon_adi": _location_attr(s, "b_location", "lokasyon_adi"),
        "switch_name": getattr(s, "switch_name", None),
        "vlan_id": getattr(s, "vlan_id", None),
        "port_id": getattr(s, "port_id", None),
        "ip_ownership": getattr(s, "ip_ownership", None),
        "assigned_ip": getattr(s, "assigned_ip", None),
        "ip_source": getattr(s, "ip_source", None),
        "tedarikci_devre_no": getattr(s, "tedarikci_devre_no", None),
        "p2p_circuit_type": getattr(s, "p2p_circuit_type", None),
        "radius_username": getattr(s, "radius_username", None),
        "hat_no": getattr(s, "hat_no", None),
        "teknik_user_id": getattr(s, "teknik_user_id", None),
        "notes": getattr(s, "notes", None),
        "created_at": getattr(s, "created_at", None),
        "updated_at": getattr(s, "updated_at", None),
    }


def _clip_status_text(value: str, limit: int = 80) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _snapshot_field(raw: object, key: str) -> str | None:
    if not raw:
        return None
    try:
        payload = json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get(key)
    if value is None or value == "":
        return None
    return str(value)


def short_status_note(log: Any) -> str:
    kind = (getattr(log, "action_kind", None) or "").strip().lower()
    note = (getattr(log, "note", None) or "").strip()
    if kind == "upgrade":
        old_hiz = _snapshot_field(getattr(log, "before_snapshot", None), "internet_hiz")
        new_hiz = _snapshot_field(getattr(log, "after_snapshot", None), "internet_hiz")
        if old_hiz and new_hiz and old_hiz != new_hiz:
            return f"Upgrade · {old_hiz} → {new_hiz}"
        return "Upgrade"
    if kind == "downgrade":
        old_hiz = _snapshot_field(getattr(log, "before_snapshot", None), "internet_hiz")
        new_hiz = _snapshot_field(getattr(log, "after_snapshot", None), "internet_hiz")
        if old_hiz and new_hiz and old_hiz != new_hiz:
            return f"Downgrade · {old_hiz} → {new_hiz}"
        return "Downgrade"
    if kind == "iptal":
        return "İptal"
    if kind == "commercial_confirm":
        return "Teknik onay"
    if kind == "cancel_release":
        return "IP iade"
    if kind == "cancel_finalize":
        return "İptal kesinleşti"
    if kind in {"claim", "assign", "reassign"}:
        return "Atama"
    if kind == "edit":
        return _clip_status_text(note, 90)
    text = note
    for marker in ("Sonraki adım", "Akış teklif", "Önce/sonra", "Satış onayında"):
        if marker in text:
            text = text.split(marker, 1)[0]
    text = text.strip(" .·")
    if ". " in text:
        text = text.split(". ", 1)[0]
    return _clip_status_text(text, 80)