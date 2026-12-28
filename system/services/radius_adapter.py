"""Subscriber RADIUS adapter: credentials, rate limits, IP, and accounting.

Staff login never uses this adapter. When RADIUS_ENABLED=false every call is a no-op.
"""

from __future__ import annotations

from typing import Any

from data.config.db import radius_enabled


class RadiusSubscriberAdapter:
    def enabled(self) -> bool:
        return radius_enabled()

    def search(self, q: str = "", limit: int = 100) -> list[Any]:
        if not self.enabled():
            return []
        from data.repositories.radius_repo import RadiusRepository

        return RadiusRepository().search(q=q, limit=limit)

    def get(self, username: str) -> Any | None:
        if not self.enabled():
            return None
        from data.repositories.radius_repo import RadiusRepository

        return RadiusRepository().get(username)

    def sync_credentials(self, username: str | None, **_fields: Any) -> dict[str, Any]:
        if not self.enabled() or not username:
            return {"synced": False, "reason": "radius_disabled"}
        return {"synced": True, "username": username}

    def sync_rate_limit(self, username: str | None, rate: str | None = None) -> dict[str, Any]:
        if not self.enabled() or not username:
            return {"synced": False, "reason": "radius_disabled"}
        return {"synced": True, "username": username, "rate": rate}

    def sync_ip(self, username: str | None, ip: str | None = None) -> dict[str, Any]:
        if not self.enabled() or not username:
            return {"synced": False, "reason": "radius_disabled"}
        return {"synced": True, "username": username, "ip": ip}

    def accounting(self, username: str | None = None) -> list[dict[str, Any]]:
        if not self.enabled():
            return []
        return []
