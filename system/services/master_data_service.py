"""Idempotent master-data schema and CRUD for dropdowns and the IP pool."""

from __future__ import annotations

import logging

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from data.models.master_data import AccountManager, IpPool, Partner, Provider
from data.models.pop import Pop

logger = logging.getLogger(__name__)

IP_STATUSES = ("available", "reserved", "assigned", "released")
DEFAULT_PROVIDERS = (
    ("TT", "Türk Telekom"),
    ("VF", "Vodafone"),
    ("TSOL", "Turkcell Superonline"),
    ("TNET", "TurkNet"),
)


class MasterDataService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def ensure_schema(self) -> None:
        """Create master tables and service/address columns. Safe to call repeatedly."""
        try:
            bind = self.db.get_bind()
            AccountManager.__table__.create(bind=bind, checkfirst=True)
            Partner.__table__.create(bind=bind, checkfirst=True)
            Provider.__table__.create(bind=bind, checkfirst=True)
            Pop.__table__.create(bind=bind, checkfirst=True)
            IpPool.__table__.create(bind=bind, checkfirst=True)
            statements = [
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
                """
                UPDATE service_sales AS sale
                SET teklif_giris_tarihi = log.entered_on
                FROM (
                    SELECT service_sale_id, MIN(changed_at)::date AS entered_on
                    FROM service_status_logs
                    WHERE lower(new_status) = 'teklif'
                    GROUP BY service_sale_id
                ) AS log
                WHERE sale.id = log.service_sale_id
                  AND sale.teklif_giris_tarihi IS NULL
                """,
            ]
            for sql in statements:
                self.db.execute(text(sql))
            self._seed_providers()
            self.db.commit()
        except Exception as exc:
            logger.warning("master ensure_schema failed: %s", exc)
            self.db.rollback()

    def _seed_providers(self) -> None:
        existing = {
            (code or "").upper()
            for code in self.db.execute(select(Provider.code)).scalars().all()
        }
        for code, name in DEFAULT_PROVIDERS:
            if code not in existing:
                self.db.add(Provider(code=code, name=name, active=True))

    def list_account_managers(self, *, active_only: bool = False) -> list[AccountManager]:
        stmt = select(AccountManager).order_by(AccountManager.full_name.asc())
        if active_only:
            stmt = stmt.where(AccountManager.active.is_(True))
        return list(self.db.scalars(stmt).all())

    def save_account_manager(
        self, *, record_id: int | None, full_name: str, email: str | None, active: bool
    ) -> AccountManager:
        name = (full_name or "").strip()
        if not name:
            raise ValueError("Hesap yöneticisi adı zorunludur.")
        row = self.db.get(AccountManager, record_id) if record_id else None
        if row is None:
            row = AccountManager(full_name=name, email=(email or "").strip() or None, active=active)
            self.db.add(row)
        else:
            row.full_name = name
            row.email = (email or "").strip() or None
            row.active = active
        self.db.commit()
        self.db.refresh(row)
        return row

    def list_partners(self, *, active_only: bool = False) -> list[Partner]:
        stmt = select(Partner).order_by(Partner.name.asc())
        if active_only:
            stmt = stmt.where(Partner.active.is_(True))
        return list(self.db.scalars(stmt).all())

    def save_partner(self, *, record_id: int | None, name: str, active: bool) -> Partner:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("Partner adı zorunludur.")
        row = self.db.get(Partner, record_id) if record_id else None
        if row is None:
            row = Partner(name=clean, active=active)
            self.db.add(row)
        else:
            row.name = clean
            row.active = active
        self.db.commit()
        self.db.refresh(row)
        return row

    def list_providers(self, *, active_only: bool = False) -> list[Provider]:
        stmt = select(Provider).order_by(Provider.code.asc())
        if active_only:
            stmt = stmt.where(Provider.active.is_(True))
        return list(self.db.scalars(stmt).all())

    def save_provider(
        self, *, record_id: int | None, code: str, name: str, active: bool
    ) -> Provider:
        clean_code = (code or "").strip().upper()
        clean_name = (name or "").strip()
        if not clean_code or not clean_name:
            raise ValueError("Sağlayıcı kodu ve şirket adı zorunludur.")
        row = self.db.get(Provider, record_id) if record_id else None
        if row is None:
            row = Provider(code=clean_code, name=clean_name, active=active)
            self.db.add(row)
        else:
            row.code = clean_code
            row.name = clean_name
            row.active = active
        self.db.commit()
        self.db.refresh(row)
        return row

    def _btk_blocks(self):
        from data.models.ip_block import IpBlock

        return list(self.db.scalars(select(IpBlock).order_by(IpBlock.id.asc())).all())

    def sync_ip_pool_with_btk_blocks(self) -> int:
        from system.domain.ip_block_window import address_window_open

        blocks = self._btk_blocks()
        changed = 0
        for row in self.db.scalars(select(IpPool)).all():
            window = address_window_open(row.address, blocks)
            status = (row.status or "").strip().lower()
            auto_closed = status == "reserved" and (row.notes or "") == "btk-window"
            if window is None:
                if auto_closed:
                    row.status = "available"
                    row.notes = None
                    self.db.add(row)
                    changed += 1
                continue
            if not window and status == "available":
                row.status = "reserved"
                row.notes = "btk-window"
                self.db.add(row)
                changed += 1
            elif window and auto_closed:
                row.status = "available"
                row.notes = None
                self.db.add(row)
                changed += 1
        if changed:
            self.db.commit()
        return changed

    def ip_window_open(self, address: str | None) -> bool:
        from system.domain.ip_block_window import address_window_open

        window = address_window_open(address, self._btk_blocks())
        return True if window is None else bool(window)

    def list_ip_pool(self, *, status: str | None = None) -> list[IpPool]:
        self.sync_ip_pool_with_btk_blocks()
        stmt = select(IpPool).order_by(IpPool.address.asc())
        if status:
            stmt = stmt.where(IpPool.status == status)
        rows = list(self.db.scalars(stmt).all())
        if status == "available":
            rows = [row for row in rows if self.ip_window_open(row.address)]
        return rows

    def split_ip_pool(self) -> dict[str, list[dict]]:
        from system.domain.ip_block_window import address_window_open, covering_blocks

        self.sync_ip_pool_with_btk_blocks()
        blocks = self._btk_blocks()
        opened: list[dict] = []
        closed: list[dict] = []
        for row in self.db.scalars(select(IpPool).order_by(IpPool.address.asc())).all():
            status = (row.status or "").strip().lower()
            window = address_window_open(row.address, blocks)
            matched = covering_blocks(row.address, blocks)
            item = {
                "id": row.id,
                "address": row.address,
                "status": status,
                "service_sale_id": row.service_sale_id,
                "notes": row.notes,
                "block_operator": getattr(matched[0], "operator", None) if matched else None,
            }
            if status == "available" and window is not False:
                item["label"] = "Açık"
                opened.append(item)
                continue
            if row.service_sale_id:
                item["label"] = "Kapalı · kullanımda"
            elif window is False:
                item["label"] = "Kapalı · BTK tarih penceresi dışında"
            elif status == "released":
                item["label"] = "Kapalı · bırakıldı"
            else:
                item["label"] = "Kapalı"
            closed.append(item)
        return {"open": opened, "closed": closed}

    def save_ip_pool(
        self,
        *,
        record_id: int | None,
        address: str,
        status: str,
        notes: str | None,
    ) -> IpPool:
        clean_address = (address or "").strip()
        clean_status = (status or "available").strip().lower()
        if not clean_address:
            raise ValueError("IP adresi zorunludur.")
        if clean_status not in IP_STATUSES:
            raise ValueError("IP durumu available, reserved, assigned veya released olmalıdır.")
        row = self.db.get(IpPool, record_id) if record_id else None
        if row is None:
            row = IpPool(address=clean_address, status=clean_status, notes=(notes or "").strip() or None)
            self.db.add(row)
        else:
            row.address = clean_address
            row.status = clean_status
            row.notes = (notes or "").strip() or None
            if clean_status == "available":
                row.service_sale_id = None
        self.db.commit()
        self.db.refresh(row)
        return row

    def set_ip_status(self, record_id: int, status: str) -> IpPool:
        row = self.db.get(IpPool, record_id)
        if row is None:
            raise ValueError("IP kaydı yok.")
        clean = (status or "").strip().lower()
        if clean not in {"available", "assigned"}:
            raise ValueError("Durum available veya assigned olmalıdır.")
        if clean == "available" and not self.ip_window_open(row.address):
            raise ValueError("BTK IP blok tarihi dışında bu adres açılamaz.")
        row.status = clean
        if clean == "available":
            row.service_sale_id = None
            if (row.notes or "") == "btk-window":
                row.notes = None
        self.db.commit()
        self.db.refresh(row)
        return row

    def allocate(self, service_sale_id: int, pool_id: int | None = None) -> IpPool:
        self.sync_ip_pool_with_btk_blocks()
        stmt = select(IpPool).where(IpPool.status == "available").order_by(IpPool.id.asc())
        if pool_id:
            stmt = stmt.where(IpPool.id == int(pool_id))
        row = self.db.scalars(stmt.limit(1)).first()
        if row is None or not self.ip_window_open(row.address):
            raise ValueError("IF IP havuzunda müsait adres yok.")
        row.status = "assigned"
        row.service_sale_id = service_sale_id
        self.db.commit()
        self.db.refresh(row)
        return row

    def release_to_available(self, service_sale_id: int) -> int:
        """Return assigned pool rows for a cancelled service to available."""
        rows = list(
            self.db.scalars(
                select(IpPool).where(
                    IpPool.service_sale_id == service_sale_id,
                    IpPool.status == "assigned",
                )
            ).all()
        )
        for row in rows:
            if self.ip_window_open(row.address):
                row.status = "available"
                if (row.notes or "") == "btk-window":
                    row.notes = None
            else:
                row.status = "reserved"
                row.notes = "btk-window"
            row.service_sale_id = None
        if rows:
            self.db.commit()
        return len(rows)

    def release_assigned(self, service_sale_id: int) -> None:
        rows = list(
            self.db.scalars(
                select(IpPool).where(
                    IpPool.service_sale_id == service_sale_id,
                    IpPool.status == "assigned",
                )
            ).all()
        )
        for row in rows:
            row.status = "released"
        if rows:
            self.db.commit()
