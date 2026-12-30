"""Unpredictable public identifiers for customer pages."""

from __future__ import annotations

import secrets


PUBLIC_ID_PREFIX = "c"


def new_customer_public_id() -> str:
    return f"{PUBLIC_ID_PREFIX}{secrets.token_hex(8)}"


def is_public_customer_id(value: str | None) -> bool:
    raw = (value or "").strip()
    if len(raw) != 17 or not raw.startswith(PUBLIC_ID_PREFIX):
        return False
    return all(ch in "0123456789abcdef" for ch in raw[1:])
