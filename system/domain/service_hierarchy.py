"""Domain rule: Customer (top) -> N ServiceSale (under). POP is never parent."""

from __future__ import annotations

import re

SERVICE_TYPES = frozenset({"metro", "wifi", "p2p"})
SERVICE_STATUSES = frozenset({"active", "inactive", "cancelled"})

_TYPE_ALIASES: dict[str, str] = {
    "metro": "metro",
    "metro_internet": "metro",
    "metro internet": "metro",
    "me rs internet": "metro",
    "me if internet": "metro",
    "mpls vpn": "metro",
    "vpn": "metro",
    "ddos": "metro",
    "sunucu barındırma hizmeti": "metro",
    "sunucu barindirma hizmeti": "metro",
    "ip satınalma": "metro",
    "ip satinalma": "metro",
    "ip kiralama hizmeti": "metro",
    "kurulum aktivasyon": "metro",
    "fatura altı indirim": "metro",
    "fatura alti indirim": "metro",
    "damga vergisi": "metro",
    "taahhüt iptal bedeli": "metro",
    "taahhut iptal bedeli": "metro",
    "donanım satışı": "metro",
    "donanim satisi": "metro",
    "internet": "metro",
    "wifi": "wifi",
    "wi-fi": "wifi",
    "wifi internet": "wifi",
    "hotspot": "wifi",
    "p2p": "p2p",
    "p2p_kapasite": "p2p",
    "p2p kapasite": "p2p",
    "interfiber": "p2p",
}

L1_CATALOG_RULES: dict[str, dict[str, str]] = {
    "ME RS Internet": {"source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "ME Internet Hizmeti"},
    "ME IF Internet": {"source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "ME Internet Hizmeti"},
    "WIFI Internet": {"source": "tablo_1", "service_type": "wifi", "billing": "Aylık", "suffix": "WiFi Hizmeti"},
    "P2P Kapasite": {"source": "tablo_1", "service_type": "p2p", "billing": "Aylık", "suffix": "P2P Kapasite Hizmeti"},
    "MPLS VPN": {"source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "MPLS VPN Hizmeti"},
    "VPN": {"source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "VPN Hizmeti"},
    "DDOS": {"source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "DDOS Koruma Hizmeti"},
    "Sunucu Barındırma Hizmeti": {"source": "tablo_2", "service_type": "metro", "billing": "Aylık", "suffix": "Sunucu Barındırma Hizmeti"},
    "IP Satınalma": {"source": "tablo_3", "service_type": "metro", "billing": "Aylık", "suffix": "IP"},
    "IP Kiralama Hizmeti": {"source": "tablo_3", "service_type": "metro", "billing": "Aylık", "suffix": "IP"},
    "Kurulum Aktivasyon": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Fatura Altı İndirim": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Damga Vergisi": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Taahhüt İptal Bedeli": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Donanım Satışı": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
}


def assert_service_under_customer(customer_id: int | None) -> None:
    if not customer_id:
        raise ValueError("Hizmet müşteri altına eklenmelidir (customer_id zorunlu)")


def normalize_service_type(value: str) -> str:
    raw = (value or "").strip().lower()
    if raw in L1_CATALOG_RULES:
        return L1_CATALOG_RULES[raw]["service_type"]
    for k, rule in L1_CATALOG_RULES.items():
        if k.lower() == raw:
            return rule["service_type"]
    key = _TYPE_ALIASES.get(raw, raw)
    if key not in SERVICE_TYPES:
        raise ValueError(f"Geçersiz service_type: {value!r}")
    return key


def format_service_display_name(l1_name: str, selection_label: str | None = None) -> str:
    clean_l1 = (l1_name or "").strip()
    clean_sel = (selection_label or "").strip()
    rule = L1_CATALOG_RULES.get(clean_l1)

    if not rule:
        return clean_sel or clean_l1 or "Servis"

    source = rule["source"]
    if source == "one_time":
        return f"{clean_l1} ({clean_sel})" if clean_sel else clean_l1
    if source == "tablo_3":
        subnet = clean_sel if clean_sel.startswith("/") else (f"/{clean_sel}" if clean_sel else "")
        return f"{subnet} IP".strip()
    if source == "tablo_2":
        u_val = clean_sel.upper() if clean_sel else ""
        if u_val and not u_val.endswith("U"):
            u_val = f"{u_val}U"
        return f"{u_val} Sunucu Barındırma Hizmeti".strip()

    # Tablo-1 (speed / bandwidth)
    speed_part = clean_sel or ""
    suffix = rule["suffix"]
    if speed_part and suffix:
        return f"{speed_part} {suffix}"
    return clean_sel or clean_l1


def next_if_customer_code(existing_codes: set[str]) -> str:
    pattern = re.compile(r"^IF(\d{4})$")
    used_nums = set()
    for code in existing_codes or set():
        m = pattern.match((code or "").strip().upper())
        if m:
            used_nums.add(int(m.group(1)))
    for n in range(1, 10000):
        if n not in used_nums:
            return f"IF{n:04d}"
    raise ValueError("IF0001-IF9999 müşteri kodu kapasitesi doldu.")


def next_if_location_code(customer_code: str | None, existing_codes: set[str]) -> str:
    base = (customer_code or "").strip().upper()
    if not re.match(r"^IF\d{4}$", base):
        base = "IF0001"
    existing_upper = {(c or "").strip().upper() for c in (existing_codes or set())}
    for letter_idx in range(26):
        letter = chr(ord("A") + letter_idx)
        for digit in range(1, 10):
            candidate = f"{base}{letter}{digit}"
            if candidate not in existing_upper:
                return candidate
    raise ValueError(f"{base} için IFxxxxA1-IFxxxxZ9 lokasyon kodu kapasitesi doldu.")