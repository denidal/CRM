import unittest
from datetime import date

from sqlalchemy import text

from data.config.db import SessionLocal
from data.models.service_sale import ServiceSale
from system.services.service_sale_service import ServiceSaleService


class StatusHistoryCommercialTests(unittest.TestCase):
    def test_cancel_resets_to_teklif_and_writes_snapshots(self):
        db = SessionLocal()
        sale_id = None
        try:
            customer_row = db.execute(text("SELECT id FROM customers ORDER BY id LIMIT 1")).first()
            if not customer_row:
                self.skipTest("customer missing")
            sale = ServiceSale(
                customer_id=int(customer_row[0]),
                service_type="internet",
                status="faturalama",
                contract_durum="faturalama",
                internet_hiz="100 Mbps",
                fiyat=1000,
                l1_servis_adi="VPN Hizmeti",
            )
            db.add(sale)
            db.commit()
            db.refresh(sale)
            sale_id = sale.id
            ServiceSaleService(db).cancel_service(
                sale_id,
                reason="Test iptal",
                cancel_on=date.today(),
                actor={"changed_by": "acc_mnger", "actor_role": "acc_mnger", "actor_name": "Tester"},
            )
            db.refresh(sale)
            self.assertEqual(sale.status, "teklif")
            self.assertEqual(sale.commercial_stage, "pending_release")
            log = db.execute(
                text(
                    "SELECT old_status, new_status, action_kind, actor_role, actor_name, "
                    "before_snapshot, after_snapshot, changed_at, note "
                    "FROM service_status_logs WHERE service_sale_id = :id ORDER BY id DESC LIMIT 1"
                ),
                {"id": sale_id},
            ).mappings().first()
            self.assertEqual(log["old_status"], "faturalama")
            self.assertEqual(log["new_status"], "teklif")
            self.assertEqual(log["action_kind"], "iptal")
            self.assertEqual(log["actor_role"], "acc_mnger")
            self.assertEqual(log["actor_name"], "Tester")
            self.assertIn("faturalama", log["before_snapshot"])
            self.assertIn("teklif", log["after_snapshot"])
            self.assertEqual(log["note"], "İptal")
            self.assertIsNotNone(log["changed_at"])
        finally:
            if sale_id is not None:
                db.execute(text("DELETE FROM service_status_logs WHERE service_sale_id = :id"), {"id": sale_id})
                db.execute(text("DELETE FROM service_sales WHERE id = :id"), {"id": sale_id})
                db.commit()
            db.close()


if __name__ == "__main__":
    unittest.main()
