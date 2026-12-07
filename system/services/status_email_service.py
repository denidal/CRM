from __future__ import annotations

import logging
import os
import re
import smtplib
from email.message import EmailMessage
from typing import Any

logger = logging.getLogger(__name__)

_STATUS_KEY_ALIASES: dict[str, str] = {
    "teklif": "teklif",
    "kurulum": "kurulum",
    "upgrade/downgrade": "upgrade_downgrade",
    "upgrade_downgrade": "upgrade_downgrade",
    "upgrade-downgrade": "upgrade_downgrade",
    "handover": "handover",
    "acc_mnger_onay": "acc_mnger_onay",
    "acc-mnger-onay": "acc_mnger_onay",
    "onaylandı": "onaylandi",
    "onaylandi": "onaylandi",
    "faturalanan": "onaylandi",
    "iptal": "iptal",
    "deaktif": "deaktif",
}

KNOWN_STATUS_KEYS: tuple[str, ...] = (
    "teklif",
    "kurulum",
    "upgrade_downgrade",
    "handover",
    "acc_mnger_onay",
    "onaylandi",
    "iptal",
    "deaktif",
)


def _normalize_status_key(status: str | None) -> str:
    raw = (status or "").strip().lower()
    if raw in _STATUS_KEY_ALIASES:
        return _STATUS_KEY_ALIASES[raw]
    return re.sub(r"[^a-z0-9]+", "_", raw).strip("_")


def _split_csv_env(env_name: str) -> list[str]:
    raw = os.getenv(env_name, "")
    if not raw.strip():
        return []
    return [part.strip() for part in re.split(r"[,;]+", raw) if part.strip()]


class StatusEmailService:
    """Sends status-change notifications based on environment configuration."""

    def __init__(
        self,
        *,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
        smtp_user: str | None = None,
        smtp_password: str | None = None,
        smtp_from: str | None = None,
        use_tls: bool | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.smtp_host = (
            smtp_host if smtp_host is not None else os.getenv("SMTP_HOST", "")
        ).strip()
        raw_port = smtp_port if smtp_port is not None else os.getenv("SMTP_PORT", "587")
        try:
            self.smtp_port = int(str(raw_port).strip() or "587")
        except ValueError:
            logger.warning("Invalid SMTP_PORT=%r; falling back to 587.", raw_port)
            self.smtp_port = 587

        self.smtp_user = (
            smtp_user if smtp_user is not None else os.getenv("SMTP_USER", "")
        ).strip()
        self.smtp_password = (
            smtp_password if smtp_password is not None else os.getenv("SMTP_PASSWORD", "")
        )
        self.smtp_from = (
            smtp_from if smtp_from is not None else os.getenv("SMTP_FROM", "")
        ).strip() or self.smtp_user

        if use_tls is not None:
            self.use_tls = use_tls
        else:
            raw_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower()
            self.use_tls = raw_tls in {"1", "true", "yes", "on"}

        self.timeout = timeout

    def is_smtp_configured(self) -> bool:
        if not self.smtp_host:
            return False
        if not self.smtp_from:
            return False
        if self.smtp_user and not self.smtp_password:
            return False
        return True

    def resolve_role_recipients(self, role_or_group: str) -> list[str]:
        """Resolve a role/group name (or direct email) into email addresses."""
        token = (role_or_group or "").strip()
        if not token:
            return []
        if "@" in token:
            return [token]

        env_slug = re.sub(r"[^A-Za-z0-9]+", "_", token).upper().strip("_")
        if not env_slug:
            return []

        recipients: list[str] = []
        for prefix in ("ROLE_EMAIL_", "GROUP_EMAIL_"):
            recipients.extend(_split_csv_env(f"{prefix}{env_slug}"))
        return recipients

    def get_recipients_for_status(
        self,
        status: str,
        *,
        extra_recipients: list[str] | None = None,
    ) -> list[str]:
        """Collect deduplicated recipient addresses mapped to a status."""
        norm = _normalize_status_key(status)
        env_upper = norm.upper()

        collected: list[str] = []

        # 1) Direct per-status email addresses (e.g., STATUS_EMAIL_KURULUM)
        for entry in _split_csv_env(f"STATUS_EMAIL_{env_upper}"):
            if "@" in entry:
                collected.append(entry)
            else:
                collected.extend(self.resolve_role_recipients(entry))

        # 2) Role/group indirection per status (e.g., STATUS_ROLE_KURULUM or STATUS_GROUPS_KURULUM)
        for role_var in (f"STATUS_ROLE_{env_upper}", f"STATUS_GROUPS_{env_upper}"):
            for role_token in _split_csv_env(role_var):
                collected.extend(self.resolve_role_recipients(role_token))

        # 3) Optional fallback default list
        if not collected:
            collected.extend(_split_csv_env("STATUS_EMAIL_DEFAULT"))

        if extra_recipients:
            for addr in extra_recipients:
                if addr and "@" in addr.strip():
                    collected.append(addr.strip())

        seen: set[str] = set()
        deduped: list[str] = []
        for addr in collected:
            key = addr.lower()
            if key not in seen:
                seen.add(key)
                deduped.append(addr)
        return deduped

    def send_status_change(
        self,
        *,
        new_status: str,
        old_status: str | None = None,
        service_id: int | str | None = None,
        customer_name: str | None = None,
        service_title: str | None = None,
        changed_by: str | None = None,
        note: str | None = None,
        extra_recipients: list[str] | None = None,
    ) -> bool:
        """Send a status change notification; returns True if sent, False otherwise."""
        recipients = self.get_recipients_for_status(
            new_status, extra_recipients=extra_recipients
        )
        if not recipients:
            logger.info(
                "No email recipients configured for status=%r (service_id=%s); skipping email.",
                new_status,
                service_id,
            )
            return False

        if not self.is_smtp_configured():
            logger.warning(
                "SMTP configuration incomplete (SMTP_HOST=%r, SMTP_FROM=%r, SMTP_USER set=%s); "
                "skipping status notification for status=%r (service_id=%s).",
                self.smtp_host,
                self.smtp_from,
                bool(self.smtp_user),
                new_status,
                service_id,
            )
            return False

        svc_label = f"Servis #{service_id}" if service_id is not None else "Servis"
        if service_title:
            svc_label = f"{svc_label} ({service_title})"

        subject = f"[Servis Durumu: {new_status}] {svc_label}"
        if customer_name:
            subject = f"{subject} - {customer_name}"

        lines = [
            "Servis durum güncellemesi bildirimi:",
            "",
            f"Müşteri: {customer_name or '-'}",
            f"Servis: {svc_label}",
            f"Önceki Durum: {old_status or '-'}",
            f"Yeni Durum: {new_status}",
            f"İşlemi Yapan: {changed_by or '-'}",
        ]
        if note:
            lines.append(f"Not: {note}")

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.smtp_from
        msg["To"] = ", ".join(recipients)
        msg.set_content("\n".join(lines))

        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout) as server:
                server.ehlo()
                if self.use_tls:
                    server.starttls()
                    server.ehlo()
                if self.smtp_user:
                    server.login(self.smtp_user, self.smtp_password)
                server.send_message(msg)
            return True
        except Exception as exc:
            logger.warning(
                "Failed to send status email for status=%r (service_id=%s) to %s: %s",
                new_status,
                service_id,
                recipients,
                exc,
            )
            return False