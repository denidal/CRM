"""Add customer-card columns, backfill normalized names, and enforce uniqueness.

Safe to run repeatedly. Historical service date columns are left in place.
Existing duplicate Müşteri / İşletme Adı values keep their display names; later
rows receive a suffixed comparison key so the unique index can be created.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from data.config.db import get_app_engine, is_postgres
from system.domain.customer_identity import normalize_customer_name

CUSTOMER_COLUMNS: list[tuple[str, str]] = [
    ("otel_adi_key", "VARCHAR(280)"),
    ("is_international", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("faturalama_adresi", "TEXT"),
    ("faturalama_para_birimi", "VARCHAR(10) DEFAULT 'TL'"),
    ("odeme_vade_suresi", "VARCHAR(50)"),
    ("finans_ad_soyad", "VARCHAR(255)"),
    ("finans_kimlik_no", "VARCHAR(20)"),
    ("finans_kimlik_tipi", "VARCHAR(50)"),
    ("finans_kimlik_belge_no", "VARCHAR(50)"),
    ("finans_dogum_tarihi", "DATE"),
    ("finans_email", "VARCHAR(255)"),
    ("finans_telefon", "VARCHAR(20)"),
    ("finans_yabanci", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("teknik_ad_soyad", "VARCHAR(255)"),
    ("teknik_kimlik_no", "VARCHAR(20)"),
    ("teknik_kimlik_tipi", "VARCHAR(50)"),
    ("teknik_kimlik_belge_no", "VARCHAR(50)"),
    ("teknik_dogum_tarihi", "DATE"),
    ("teknik_email", "VARCHAR(255)"),
    ("teknik_telefon", "VARCHAR(20)"),
    ("teknik_yabanci", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("imza_ad_soyad", "VARCHAR(255)"),
    ("imza_kimlik_no", "VARCHAR(20)"),
    ("imza_kimlik_tipi", "VARCHAR(50)"),
    ("imza_kimlik_belge_no", "VARCHAR(50)"),
    ("imza_dogum_tarihi", "DATE"),
    ("imza_email", "VARCHAR(255)"),
    ("imza_telefon", "VARCHAR(20)"),
    ("imza_yabanci", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("imza_evrak_gecerlilik_tarihi", "DATE"),
    ("gonderilen_sozlesme_adi", "VARCHAR(255)"),
    ("gonderilen_sozlesme_tarihi", "DATE"),
    ("gonderilen_sozlesme_notu", "TEXT"),
]


def _add_columns(conn) -> None:
    for name, ddl in CUSTOMER_COLUMNS:
        conn.execute(text(f"ALTER TABLE customers ADD COLUMN IF NOT EXISTS {name} {ddl}"))


def _backfill_name_keys(conn) -> None:
    rows = conn.execute(text("SELECT id, otel_adi, otel_adi_key FROM customers ORDER BY id")).mappings().all()
    seen: dict[str, int] = {}
    for row in rows:
        key = normalize_customer_name(row.get("otel_adi"))
        if not key:
            key = f"customer-{row['id']}"
        if key in seen:
            key = f"{key} #{row['id']}"
        seen[normalize_customer_name(row.get("otel_adi")) or key] = int(row["id"])
        if (row.get("otel_adi_key") or "") != key:
            conn.execute(
                text("UPDATE customers SET otel_adi_key = :key WHERE id = :id"),
                {"key": key, "id": row["id"]},
            )


def _ensure_unique_index(conn) -> None:
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_customers_otel_adi_key "
            "ON customers (otel_adi_key)"
        )
    )


def upgrade_customer_card(engine: Engine | None = None) -> None:
    if not is_postgres():
        return
    bind = engine or get_app_engine()
    with bind.begin() as conn:
        _add_columns(conn)
        conn.execute(
            text(
                "UPDATE customers SET faturalama_para_birimi = 'TL' "
                "WHERE faturalama_para_birimi IS NULL OR faturalama_para_birimi = ''"
            )
        )
        _backfill_name_keys(conn)
        _ensure_unique_index(conn)


if __name__ == "__main__":
    upgrade_customer_card()
    print("[migration] customer card upgrade applied")
