"""Add siparis_formu_no and backfill empty contract/order numbers.

Safe to run repeatedly. Existing approved numbers are left unchanged.
Historical hat_no values stay on the row; they are no longer generated.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from data.config.db import get_app_engine, is_postgres
from system.domain.service_hierarchy import assert_if_customer_code


def _customer_code(raw: str | None, customer_id: int) -> str:
    value = (raw or "").strip()
    try:
        return assert_if_customer_code(value) if value else f"IF{int(customer_id):04d}"
    except ValueError:
        return f"IF{int(customer_id):04d}"


def upgrade_service_identity(engine: Engine | None = None) -> None:
    if not is_postgres():
        return
    bind = engine or get_app_engine()
    with bind.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS siparis_formu_no VARCHAR(100)"
            )
        )
        rows = conn.execute(
            text(
                "SELECT ss.id, ss.customer_id, ss.sozlesme_no, ss.siparis_formu_no, c.musteri_no "
                "FROM service_sales ss "
                "LEFT JOIN customers c ON c.id = ss.customer_id "
                "ORDER BY ss.id"
            )
        ).mappings().all()
        for row in rows:
            code = _customer_code(row.get("musteri_no"), int(row["customer_id"]))
            sale_id = int(row["id"])
            sozlesme = (row.get("sozlesme_no") or "").strip()
            siparis = (row.get("siparis_formu_no") or "").strip()
            if not sozlesme:
                conn.execute(
                    text("UPDATE service_sales SET sozlesme_no = :no WHERE id = :id"),
                    {"no": f"{code}-SZ{sale_id:04d}", "id": sale_id},
                )
            if not siparis:
                conn.execute(
                    text("UPDATE service_sales SET siparis_formu_no = :no WHERE id = :id"),
                    {"no": f"{code}-SF{sale_id:04d}", "id": sale_id},
                )


if __name__ == "__main__":
    upgrade_service_identity()
    print("[migration] service identity upgrade applied")
