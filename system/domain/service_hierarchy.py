"""Domain rule: Customer (top) -> N ServiceSale (under). POP is never parent."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import re
from typing import Any

SERVICE_TYPES = frozenset({"metro", "wifi", "p2p", "ip"})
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
    "ip": "ip",
    "ip satınalma": "ip",
    "ip satinalma": "ip",
    "ip kiralama": "ip",
    "ip kiralama hizmeti": "ip",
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
    "ME RS Internet Hizmeti": {
        "source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "ME Internet Hizmeti",
        "commercial_form": "true", "requires_ip": "true", "full_form": "true",
        "default_selection": "100 Mbps",
    },
    "ME IF Internet Hizmeti": {
        "source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "ME Internet Hizmeti",
        "commercial_form": "true", "requires_ip": "true",
        "requires_p2p_link": "true", "requires_b_ucu": "true", "full_form": "true",
        "default_selection": "100 Mbps",
    },
    "WIFI Internet Hizmeti": {
        "source": "tablo_1", "service_type": "wifi", "billing": "Aylık", "suffix": "WIFI Internet Hizmeti",
        "commercial_form": "true", "requires_pop": "true", "requires_ip": "true", "full_form": "true",
        "default_selection": "150 Mbps",
    },
    "P2P Kapasite Hizmeti": {
        "source": "tablo_1", "service_type": "p2p", "billing": "Aylık", "suffix": "P2P Kapasite Hizmeti",
        "commercial_form": "true", "requires_ip": "true", "requires_b_ucu": "true",
        "requires_circuit_type": "true", "full_form": "true",
        "default_selection": "100 Mbps",
    },
    "MPLS VPN Hizmeti": {
        "source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "MPLS VPN Hizmeti",
        "default_selection": "250 Mbps",
    },
    "VPN Hizmeti": {
        "source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "VPN Hizmeti",
        "default_selection": "250 Mbps",
    },
    "DDOS Hizmeti": {
        "source": "tablo_1", "service_type": "metro", "billing": "Aylık", "suffix": "DDOS Hizmeti",
        "default_selection": "300 Mbps",
    },
    "Sunucu Barındırma Hizmeti": {
        "source": "tablo_2", "service_type": "metro", "billing": "Aylık", "suffix": "Sunucu Barındırma Hizmeti",
        "default_selection": "8U",
    },
    "IP Satınalma": {
        "source": "tablo_3", "service_type": "ip", "billing": "Tek Seferlik", "suffix": "IP",
        "default_selection": "/26",
    },
    "IP Kiralama Hizmeti": {
        "source": "tablo_3", "service_type": "ip", "billing": "Aylık", "suffix": "IP",
        "default_selection": "/26",
    },
    "Kurulum Aktivasyon Hizmeti": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Fatura Altı İndirim": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Damga Vergisi": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Taahhüt İptal Bedeli": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
    "Donanım satışı": {"source": "one_time", "service_type": "metro", "billing": "Tek Seferlik", "suffix": ""},
}

L1_NAME_ALIASES: dict[str, str] = {
    "me rs internet": "ME RS Internet Hizmeti",
    "me if internet": "ME IF Internet Hizmeti",
    "wifi internet": "WIFI Internet Hizmeti",
    "p2p kapasite": "P2P Kapasite Hizmeti",
    "mpls vpn": "MPLS VPN Hizmeti",
    "vpn": "VPN Hizmeti",
    "ddos": "DDOS Hizmeti",
    "kurulum aktivasyon": "Kurulum Aktivasyon Hizmeti",
    "donanım satışı": "Donanım satışı",
    "donanim satisi": "Donanım satışı",
    "donanım satışı": "Donanım satışı",
}


def assert_service_under_customer(customer_id: int | None) -> None:
    if not customer_id:
        raise ValueError("Hizmet müşteri altına eklenmelidir (customer_id zorunlu)")


def get_l1_rule(l1_name: str | None) -> dict[str, str] | None:
    """Return the catalog rule for an L1 service name (case-insensitive fallback)."""
    clean = (l1_name or "").strip()
    if not clean:
        return None
    if clean in L1_CATALOG_RULES:
        return L1_CATALOG_RULES[clean]
    lower = clean.lower()
    alias = L1_NAME_ALIASES.get(lower)
    if alias:
        return L1_CATALOG_RULES[alias]
    for key, rule in L1_CATALOG_RULES.items():
        if key.lower() == lower:
            return rule
    return None


def canonical_l1_name(l1_name: str | None) -> str:
    """Return the canonical L1_CATALOG_RULES key if matched, else trimmed input."""
    clean = (l1_name or "").strip()
    if not clean:
        return ""
    if clean in L1_CATALOG_RULES:
        return clean
    lower = clean.lower()
    alias = L1_NAME_ALIASES.get(lower)
    if alias:
        return alias
    for key in L1_CATALOG_RULES:
        if key.lower() == lower:
            return key
    return clean


def list_l1_services(
    *,
    service_type: str | None = None,
    extra_rules: Mapping[str, Mapping[str, str]] | None = None,
) -> list[str]:
    """List available L1 service names dynamically from L1_CATALOG_RULES and optional overrides."""
    merged: dict[str, dict[str, str]] = {k: dict(v) for k, v in L1_CATALOG_RULES.items()}
    if extra_rules:
        for k, v in extra_rules.items():
            clean_k = (k or "").strip()
            if clean_k:
                existing = merged.get(clean_k, {})
                merged[clean_k] = {**existing, **dict(v)}

    target_type = service_type.strip().lower() if service_type else None
    if not target_type:
        return list(merged.keys())

    return [
        name
        for name, rule in merged.items()
        if rule.get("service_type", "").lower() == target_type
    ]


def is_p2p_service(service_type: str | None = None, l1_name: str | None = None) -> bool:
    """Check whether a service represents a P2P link from its type or L1 rule."""
    if (service_type or "").strip().lower() == "p2p":
        return True
    rule = get_l1_rule(l1_name)
    if rule and rule.get("service_type", "").lower() == "p2p":
        return True
    return False


def normalize_service_type(value: str) -> str:
    raw = (value or "").strip().lower()
    rule = get_l1_rule(raw)
    if rule:
        return rule["service_type"]
    key = _TYPE_ALIASES.get(raw, raw)
    if key not in SERVICE_TYPES:
        raise ValueError(f"Geçersiz service_type: {value!r}")
    return key


def parse_catalog_price_key(catalog_key: str | None) -> tuple[str, str]:
    """Split a catalog price key into (l1_name, selection_label) when structured."""
    raw = (catalog_key or "").strip()
    if not raw:
        return ("", "")
    for sep in ("::", "|", ":"):
        if sep in raw:
            left, right = raw.split(sep, 1)
            return (canonical_l1_name(left), right.strip())
    canonical = canonical_l1_name(raw)
    if canonical in L1_CATALOG_RULES:
        return (canonical, "")
    return ("", raw)


def format_service_display_name(
    l1_name: str,
    selection_label: str | None = None,
    *,
    catalog_price_key: str | None = None,
) -> str:
    parsed_l1, parsed_sel = parse_catalog_price_key(catalog_price_key)
    clean_l1 = canonical_l1_name(l1_name) or parsed_l1
    clean_sel = (selection_label or "").strip() or parsed_sel
    rule = get_l1_rule(clean_l1)

    if not rule:
        return clean_sel or clean_l1 or "Servis"

    source = rule.get("source", "tablo_1")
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
    suffix = rule.get("suffix", "")
    if speed_part and suffix:
        return f"{speed_part} {suffix}"
    return clean_sel or clean_l1


def build_catalog_options_from_prices(
    price_entries: Iterable[Mapping[str, Any] | tuple[str, Any]] | Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Build UI/service option descriptors dynamically from FinanceService / price catalog entries."""
    items: list[tuple[str, dict[str, Any]]] = []

    if isinstance(price_entries, Mapping):
        for key, val in price_entries.items():
            if isinstance(val, Mapping):
                items.append((str(key), dict(val)))
            else:
                items.append((str(key), {"fiyat": val}))
    else:
        for entry in price_entries:
            if isinstance(entry, tuple) and len(entry) == 2:
                key, val = entry
                meta = dict(val) if isinstance(val, Mapping) else {"fiyat": val}
                items.append((str(key), meta))
            elif isinstance(entry, Mapping):
                key = str(entry.get("catalog_price_key") or entry.get("key") or entry.get("code") or "")
                items.append((key, dict(entry)))

    options: list[dict[str, Any]] = []
    for raw_key, meta in items:
        parsed_l1, parsed_sel = parse_catalog_price_key(raw_key)
        l1_name = canonical_l1_name(str(meta.get("l1_servis_adi") or meta.get("l1_name") or parsed_l1))
        selection = str(meta.get("selection_label") or meta.get("paket_adi") or meta.get("internet_hiz") or parsed_sel).strip()
        rule = get_l1_rule(l1_name) or {}

        service_type = str(meta.get("service_type") or rule.get("service_type") or "metro").strip().lower()
        billing_frequency = str(meta.get("billing_frequency") or rule.get("billing") or "Aylık").strip()
        display_name = str(
            meta.get("servis_gosterim_adi")
            or meta.get("label")
            or format_service_display_name(l1_name, selection, catalog_price_key=raw_key)
        ).strip()

        options.append(
            {
                "catalog_price_key": raw_key,
                "label": display_name,
                "l1_servis_adi": l1_name or None,
                "service_type": service_type,
                "billing_frequency": billing_frequency,
                "selection_label": selection or None,
                "fiyat": meta.get("fiyat", meta.get("price")),
                "para_birimi": meta.get("para_birimi") or meta.get("currency") or "TL",
            }
        )
    return options


def resolve_catalog_entry(
    catalog_price_key: str | None,
    price_entries: Iterable[Mapping[str, Any] | tuple[str, Any]] | Mapping[str, Any],
) -> dict[str, Any] | None:
    """Look up a single catalog option metadata record by catalog_price_key."""
    target = (catalog_price_key or "").strip()
    if not target:
        return None
    for opt in build_catalog_options_from_prices(price_entries):
        if opt["catalog_price_key"] == target:
            return opt
    return None


def assert_if_customer_code(code: str) -> str:
    raw = (code or "").strip().upper()
    match = re.match(r"^IF(\d{4})$", raw)
    if not match or int(match.group(1)) < 1:
        raise ValueError("Müşteri kodu IF0001–IF9999 aralığında olmalıdır.")
    return raw


def assert_if_location_code(code: str, customer_code: str | None = None) -> str:
    raw = (code or "").strip().upper()
    match = re.match(r"^IF(\d{4})([A-Z])([1-9])$", raw)
    if not match or int(match.group(1)) < 1:
        raise ValueError("Lokasyon kodu IF0001A1–IF9999Z9 aralığında olmalıdır.")
    if customer_code:
        base = assert_if_customer_code(customer_code)
        if not raw.startswith(base):
            raise ValueError(f"Lokasyon kodu {base} müşteri kodu ile başlamalıdır (ör. {base}A1).")
    return raw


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


def rule_flag(rule: dict[str, str] | None, key: str) -> bool:
    return str((rule or {}).get(key) or "").strip().lower() in {"1", "true", "yes"}


def l1_capabilities(l1_name: str | None) -> dict[str, bool]:
    rule = get_l1_rule(l1_name) or {}
    return {
        "commercial_form": rule_flag(rule, "commercial_form"),
        "requires_pop": rule_flag(rule, "requires_pop"),
        "requires_ip": rule_flag(rule, "requires_ip"),
        "requires_p2p_link": rule_flag(rule, "requires_p2p_link"),
        "requires_b_ucu": rule_flag(rule, "requires_b_ucu"),
        "requires_circuit_type": rule_flag(rule, "requires_circuit_type"),
        "full_form": rule_flag(rule, "full_form"),
    }