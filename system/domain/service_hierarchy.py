"""Domain rule: Customer (top) → N ServiceSale (under). POP is never parent."""

from __future__ import annotations

SERVICE_TYPES = frozenset({"metro", "wifi", "p2p"})
SERVICE_STATUSES = frozenset({"active", "inactive", "cancelled"})

_TYPE_ALIASES: dict[str, str] = {
    "metro": "metro",
    "metro_internet": "metro",
    "metro internet": "metro",
    "internet": "metro",
    "wifi": "wifi",
    "wi-fi": "wifi",
    "hotspot": "wifi",
    "p2p": "p2p",
    "p2p_kapasite": "p2p",
    "p2p kapasite": "p2p",
    "interfiber": "p2p",
}


def assert_service_under_customer(customer_id: int | None) -> None:
    if not customer_id:
        raise ValueError("Hizmet müşteri altına eklenmelidir (customer_id zorunlu)")


def normalize_service_type(value: str) -> str:
    raw = (value or "").strip().lower()
    key = _TYPE_ALIASES.get(raw, raw)
    if key not in SERVICE_TYPES:
        raise ValueError(f"Geçersiz service_type: {value!r}")
    return key