"""Product capability flags, catalog seeds, status-history snapshots, and IF codes.

Safe to run repeatedly.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from data.config.db import get_app_engine, is_postgres
from system.domain.service_hierarchy import (
    L1_CATALOG_RULES,
    assert_if_customer_code,
    next_if_customer_code,
    next_if_location_code,
)

PRODUCT_COLUMNS: list[tuple[str, str]] = [
    ("l1_servis_adi", "VARCHAR(120)"),
    ("requires_pop", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("requires_p2p_link", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("requires_b_ucu", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("requires_circuit_type", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("full_form", "BOOLEAN NOT NULL DEFAULT FALSE"),
]

LOG_COLUMNS: list[tuple[str, str]] = [
    ("before_snapshot", "TEXT"),
    ("after_snapshot", "TEXT"),
]


def _add_columns(conn, table: str, columns: list[tuple[str, str]]) -> None:
    for name, ddl in columns:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {ddl}"))


_PRODUCT_KNOWN_COLUMNS = {
    "id",
    "product_id",
    "product_name",
    "description",
    "price",
    "currency",
    "vat_rate",
    "image_url",
    "created_at",
    "billing_type",
    "speed_or_capacity_option",
    "table_reference",
    "l1_servis_adi",
    "requires_pop",
    "requires_p2p_link",
    "requires_b_ucu",
    "requires_circuit_type",
    "full_form",
}


def _product_columns(conn) -> set[str]:
    rows = conn.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'products'"
        )
    ).all()
    return {row[0] for row in rows}


def _legacy_product_label_column(columns: set[str]) -> str | None:
    extras = [
        col
        for col in columns
        if col not in _PRODUCT_KNOWN_COLUMNS and str(col).replace("_", "").isalnum()
    ]
    if len(extras) == 1:
        return extras[0]
    return None


def _seed_products(conn) -> None:
    columns = _product_columns(conn)
    label_sql = "product_name" if "product_name" in columns else None
    if label_sql is None:
        legacy = _legacy_product_label_column(columns)
        label_sql = legacy
    for l1_name, rule in L1_CATALOG_RULES.items():
        if label_sql:
            existing = conn.execute(
                text(
                    "SELECT id FROM products WHERE l1_servis_adi = :l1 OR "
                    + label_sql
                    + " = :l1 LIMIT 1"
                ),
                {"l1": l1_name},
            ).first()
        else:
            existing = conn.execute(
                text("SELECT id FROM products WHERE l1_servis_adi = :l1 LIMIT 1"),
                {"l1": l1_name},
            ).first()
        billing = "tek seferlik" if "tek" in str(rule.get("billing") or "").casefold() else "aylık"
        values = {
            "product_name": l1_name,
            "billing_type": billing,
            "table_reference": rule.get("source"),
            "l1_servis_adi": l1_name,
            "requires_pop": str(rule.get("requires_pop") or "").lower() in {"1", "true", "yes"},
            "requires_p2p_link": str(rule.get("requires_p2p_link") or "").lower() in {"1", "true", "yes"},
            "requires_b_ucu": str(rule.get("requires_b_ucu") or "").lower() in {"1", "true", "yes"},
            "requires_circuit_type": str(rule.get("requires_circuit_type") or "").lower() in {"1", "true", "yes"},
            "full_form": str(rule.get("full_form") or "").lower() in {"1", "true", "yes"},
            "speed": rule.get("default_selection"),
        }
        if existing:
            conn.execute(
                text(
                    """
                    UPDATE products SET
                      billing_type = :billing_type,
                      table_reference = :table_reference,
                      l1_servis_adi = :l1_servis_adi,
                      requires_pop = :requires_pop,
                      requires_p2p_link = :requires_p2p_link,
                      requires_b_ucu = :requires_b_ucu,
                      requires_circuit_type = :requires_circuit_type,
                      full_form = :full_form,
                      speed_or_capacity_option = COALESCE(speed_or_capacity_option, :speed)
                    WHERE id = :id
                    """
                ),
                {**values, "id": existing[0]},
            )
        else:
            insert_cols = [
                "product_name",
                "billing_type",
                "speed_or_capacity_option",
                "table_reference",
                "l1_servis_adi",
                "requires_pop",
                "requires_p2p_link",
                "requires_b_ucu",
                "requires_circuit_type",
                "full_form",
                "price",
                "currency",
                "vat_rate",
            ]
            insert_vals = [
                ":product_name",
                ":billing_type",
                ":speed",
                ":table_reference",
                ":l1_servis_adi",
                ":requires_pop",
                ":requires_p2p_link",
                ":requires_b_ucu",
                ":requires_circuit_type",
                ":full_form",
                "0",
                "'TRY'",
                "20",
            ]
            legacy = _legacy_product_label_column(columns)
            if legacy:
                insert_cols.insert(0, legacy)
                insert_vals.insert(0, ":product_name")
            conn.execute(
                text(
                    "INSERT INTO products ("
                    + ", ".join(insert_cols)
                    + ") VALUES ("
                    + ", ".join(insert_vals)
                    + ")"
                ),
                values,
            )


def _repair_customer_codes(conn) -> None:
    rows = conn.execute(text("SELECT id, musteri_no FROM customers ORDER BY id")).mappings().all()
    used: set[str] = set()
    for row in rows:
        raw = (row.get("musteri_no") or "").strip().upper()
        try:
            code = assert_if_customer_code(raw)
        except ValueError:
            code = ""
        if code and code not in used:
            used.add(code)
            if raw != code:
                conn.execute(
                    text("UPDATE customers SET musteri_no = :code WHERE id = :id"),
                    {"code": code, "id": row["id"]},
                )
            continue
        new_code = next_if_customer_code(used)
        used.add(new_code)
        conn.execute(
            text("UPDATE customers SET musteri_no = :code WHERE id = :id"),
            {"code": new_code, "id": row["id"]},
        )

    customers = {
        int(row["id"]): (row["musteri_no"] or "").strip().upper()
        for row in conn.execute(text("SELECT id, musteri_no FROM customers")).mappings()
    }
    used_locations = {
        (row[0] or "").strip().upper()
        for row in conn.execute(text("SELECT lokasyon_kodu FROM service_locations")).all()
        if row[0]
    }
    locations = conn.execute(
        text("SELECT id, customer_id, lokasyon_kodu FROM service_locations ORDER BY id")
    ).mappings().all()
    for loc in locations:
        customer_code = customers.get(int(loc["customer_id"]), "")
        current = (loc.get("lokasyon_kodu") or "").strip().upper()
        if customer_code and current.startswith(customer_code) and len(current) == len(customer_code) + 2:
            continue
        used_locations.discard(current)
        new_code = next_if_location_code(customer_code, used_locations)
        used_locations.add(new_code)
        conn.execute(
            text("UPDATE service_locations SET lokasyon_kodu = :code WHERE id = :id"),
            {"code": new_code, "id": loc["id"]},
        )
        conn.execute(
            text(
                "UPDATE customer_addresses SET lokasyon_kodu = :code, adres_kodu = :code "
                "WHERE customer_id = :cid AND (lokasyon_kodu = :old OR adres_kodu = :old)"
            ),
            {"code": new_code, "cid": loc["customer_id"], "old": current},
        )


def upgrade_catalog_capability(engine: Engine | None = None) -> None:
    bind = engine or get_app_engine()
    if not is_postgres():
        return
    with bind.begin() as conn:
        _add_columns(conn, "products", PRODUCT_COLUMNS)
        _add_columns(conn, "service_status_logs", LOG_COLUMNS)
        conn.execute(text("ALTER TABLE customers ALTER COLUMN musteri_no TYPE VARCHAR(50)"))
        _seed_products(conn)
        _repair_customer_codes(conn)
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_customers_musteri_no "
                "ON customers (musteri_no) WHERE musteri_no IS NOT NULL"
            )
        )


if __name__ == "__main__":
    upgrade_catalog_capability()
    print("catalog capability upgrade complete")
