"""App DB (MySQL or PostgreSQL) + optional RADIUS engine."""

from __future__ import annotations

import os
from collections.abc import Generator
from functools import lru_cache
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()


class Base(DeclarativeBase):
    pass


def db_driver() -> str:
    """mysql | postgresql"""
    raw = (os.getenv("DB_DRIVER") or os.getenv("DB_DIALECT") or "mysql").strip().lower()
    if raw in {"postgres", "postgresql", "pgsql", "psql"}:
        return "postgresql"
    return "mysql"


def is_postgres() -> bool:
    return db_driver() == "postgresql"


def _build_url(
    *,
    driver: str,
    host: str,
    port: str,
    user: str,
    password: str,
    database: str,
) -> str:
    user_q = quote_plus(user)
    pass_q = quote_plus(password)
    if driver == "postgresql":
        # psycopg v3
        return f"postgresql+psycopg://{user_q}:{pass_q}@{host}:{port}/{database}"
    return f"mysql+pymysql://{user_q}:{pass_q}@{host}:{port}/{database}?charset=utf8mb4"


@lru_cache
def get_app_engine() -> Engine:
    driver = db_driver()
    default_port = "5432" if driver == "postgresql" else "3306"
    default_user = "postgres" if driver == "postgresql" else "radius"
    default_db = "moowifi"
    return create_engine(
        _build_url(
            driver=driver,
            host=os.getenv("DB_HOST", "localhost"),
            port=os.getenv("DB_PORT", default_port),
            user=os.getenv("DB_USER", default_user),
            password=os.getenv("DB_PASSWORD", ""),
            database=os.getenv("DB_NAME", default_db),
        ),
        pool_pre_ping=True,
        pool_recycle=280,
        pool_size=10,
        max_overflow=5,
    )


@lru_cache
def radius_enabled() -> bool:
    return os.getenv("RADIUS_ENABLED", "true").lower() not in {"0", "false", "no", "off"}


def get_radius_engine() -> Engine:
    """Subscriber/NAS RADIUS DB. Staff login uses AUTH_PROVIDER, not this engine."""
    if not radius_enabled():
        raise RuntimeError("RADIUS abone veritabanı kapalı (RADIUS_ENABLED=false).")

    radius_driver = (os.getenv("RADIUS_DB_DRIVER") or db_driver()).strip().lower()
    if radius_driver in {"postgres", "postgresql", "pgsql", "psql"}:
        radius_driver = "postgresql"
    else:
        radius_driver = "mysql"

    default_port = "5432" if radius_driver == "postgresql" else "3306"
    return create_engine(
        _build_url(
            driver=radius_driver,
            host=os.getenv("RADIUS_DB_HOST", os.getenv("DB_HOST", "localhost")),
            port=os.getenv("RADIUS_DB_PORT", os.getenv("DB_PORT", default_port)),
            user=os.getenv("RADIUS_DB_USER", os.getenv("DB_USER", "postgres")),
            password=os.getenv("RADIUS_DB_PASSWORD", os.getenv("DB_PASSWORD", "")),
            database=os.getenv("RADIUS_DB_NAME", os.getenv("DB_NAME", "moowifi")),
        ),
        pool_pre_ping=True,
        pool_recycle=280,
        pool_size=5,
        max_overflow=5,
    )


SessionLocal = sessionmaker(
    bind=get_app_engine(),
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def _ensure_columns(engine: Engine) -> None:
    """Add columns introduced on models after initial table creation."""
    if not is_postgres():
        return

    import re

    statements = [
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS location_id INTEGER",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS product_id INTEGER",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS taahhut_suresi VARCHAR(30)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS catalog_price_key VARCHAR(100)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS ip_source VARCHAR(20)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS tedarikci_devre_no VARCHAR(80)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS p2p_circuit_type VARCHAR(10)",
        "ALTER TABLE customer_addresses ADD COLUMN IF NOT EXISTS lokasyon_kodu VARCHAR(30)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS teklif_giris_tarihi DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS kurulum_baslangic_tarihi DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS kurulum_tamamlanma_tarihi DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS handover_kabul_tarihi DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS faturalama_tarihi DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS commercial_change_type VARCHAR(20)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS commercial_stage VARCHAR(30)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS commercial_change_date DATE",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS previous_fiyat NUMERIC(15,2)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS previous_hiz VARCHAR(50)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS prorated_amount NUMERIC(15,2)",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS billing_proration_note TEXT",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS iptal_nedeni TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS partner_id INTEGER",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS partner_id INTEGER",
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS partner_id INTEGER",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS account_manager_id INTEGER",
        "ALTER TABLE service_sales ADD COLUMN IF NOT EXISTS teknik_user_id INTEGER",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_user_id INTEGER",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_name VARCHAR(160)",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(50)",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_id INTEGER",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS target_user_name VARCHAR(160)",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS action_kind VARCHAR(40)",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS before_snapshot TEXT",
        "ALTER TABLE service_status_logs ADD COLUMN IF NOT EXISTS after_snapshot TEXT",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS l1_servis_adi VARCHAR(120)",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS requires_pop BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS requires_p2p_link BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS requires_b_ucu BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS requires_circuit_type BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS full_form BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE customers ADD COLUMN IF NOT EXISTS public_id VARCHAR(32)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_customers_public_id ON customers (public_id)",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS log_type VARCHAR(30)",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS file_path VARCHAR(500)",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS record_count INTEGER DEFAULT 0",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS local_saved INTEGER DEFAULT 0",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS ftp_uploaded INTEGER DEFAULT 0",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS ftp_error TEXT",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS ftp_upload_path VARCHAR(500)",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS sftp_uploaded INTEGER DEFAULT 0",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS sftp_error TEXT",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS sftp_upload_path VARCHAR(500)",
        "ALTER TABLE btk_log_operations ADD COLUMN IF NOT EXISTS created_by VARCHAR(100)",
    ]
    alter_re = re.compile(
        r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+)",
        re.IGNORECASE,
    )
    index_re = re.compile(
        r"CREATE UNIQUE INDEX IF NOT EXISTS (\w+)",
        re.IGNORECASE,
    )
    with engine.begin() as conn:
        existing_columns: dict[str, set[str]] = {}
        existing_indexes = {
            row[0]
            for row in conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"))
        }
        for stmt in statements:
            alter_match = alter_re.match(stmt)
            if alter_match:
                table_name, column_name = alter_match.group(1), alter_match.group(2)
                if table_name not in existing_columns:
                    existing_columns[table_name] = {
                        row[0]
                        for row in conn.execute(
                            text(
                                """
                                SELECT column_name
                                FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = :table_name
                                """
                            ),
                            {"table_name": table_name},
                        )
                    }
                known = existing_columns[table_name]
                if column_name in known or column_name.lower() in {item.lower() for item in known}:
                    continue
            index_match = index_re.match(stmt)
            if index_match and index_match.group(1) in existing_indexes:
                continue
            conn.execute(text(stmt))
    from data.migrations.customer_card_upgrade import upgrade_customer_card
    from data.migrations.service_identity_upgrade import upgrade_service_identity
    from data.migrations.catalog_capability_upgrade import upgrade_catalog_capability

    upgrade_customer_card(engine)
    upgrade_service_identity(engine)
    upgrade_catalog_capability(engine)


def init_schema() -> None:
    """Create ORM tables and ensure missing columns exist."""
    import data.models  # noqa: F401

    engine = get_app_engine()
    Base.metadata.create_all(bind=engine)
    _ensure_columns(engine)

def init_engines() -> None:
    """Warm pools and verify connectivity."""
    with get_app_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    if os.getenv("INIT_SCHEMA", "false").lower() in {"1", "true", "yes", "on"}:
        init_schema()
        print(f"[db] schema ensured ({db_driver()})")
    if not radius_enabled():
        print("[db] RADIUS subscriber sync disabled")
        return
    try:
        with get_radius_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        print(f"[db] RADIUS bağlantısı atlandı: {exc}")


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
