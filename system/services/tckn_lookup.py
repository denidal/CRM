"""TCKN lookup hook. Uses TCKN_LOOKUP_URL when configured; otherwise a safe stub."""

from __future__ import annotations

import os
import re
from typing import Any

import httpx


def lookup_tckn(tckn: str | None) -> dict[str, Any]:
    digits = re.sub(r"\D", "", str(tckn or ""))
    if len(digits) != 11:
        return {
            "configured": bool((os.getenv("TCKN_LOOKUP_URL") or "").strip()),
            "ok": False,
            "message": "TCKN 11 haneli olmalıdır.",
        }

    url = (os.getenv("TCKN_LOOKUP_URL") or "").strip()
    if not url:
        return {
            "configured": False,
            "ok": False,
            "tckn": digits,
            "message": "TCKN sorgusu yapılandırılmadı. Alanlar elle doldurulabilir.",
        }

    timeout = float(os.getenv("TCKN_LOOKUP_TIMEOUT") or "5")
    token = (os.getenv("TCKN_LOOKUP_TOKEN") or "").strip()
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = httpx.get(url, params={"tckn": digits}, headers=headers, timeout=timeout)
        response.raise_for_status()
        payload = response.json() if response.content else {}
    except Exception as exc:  # noqa: BLE001
        return {
            "configured": True,
            "ok": False,
            "tckn": digits,
            "message": f"TCKN sorgusu başarısız: {exc}",
        }

    data = payload.get("data") if isinstance(payload, dict) else None
    source = data if isinstance(data, dict) else (payload if isinstance(payload, dict) else {})
    return {
        "configured": True,
        "ok": True,
        "tckn": digits,
        "ad": source.get("ad") or source.get("first_name") or "",
        "soyad": source.get("soyad") or source.get("last_name") or "",
        "ad_soyad": source.get("ad_soyad") or source.get("full_name") or "",
        "dogum_tarihi": source.get("dogum_tarihi") or source.get("birth_date") or "",
        "message": "TCKN kaydı bulundu.",
    }
