import unittest
from datetime import date

from sqlalchemy import text

from data.config.db import SessionLocal
from data.models.service_sale import ServiceSale
from system.domain.billing_proration import cancellation_amount, split_month_amount
from system.services.master_data_service import MasterDataService


class ProrationTests(unittest.TestCase):
    def test_upgrade_split_uses_transition_day_for_new_rate(self):
        result = split_month_amount(1000, 2000, date(2026, 12, 10))
        self.assertEqual(result["days_in_month"], 31)
        self.assertEqual(result["old_days"], 9)
        self.assertEqual(result["new_days"], 22)
        self.assertEqual(result["old_amount"], round(1000 * 9 / 31, 2))
        self.assertEqual(result["new_amount"], round(2000 * 22 / 31, 2))
        self.assertEqual(result["total"], round(result["old_amount"] + result["new_amount"], 2))

    def test_last_day_upgrade_keeps_one_new_day(self):
        result = split_month_amount(1000, 2000, date(2026, 12, 31))
        self.assertEqual(result["old_days"], 30)
        self.assertEqual(result["new_days"], 1)

    def test_cancel_charges_through_cancel_day(self):
        result = cancellation_amount(3100, date(2026, 12, 10))
        self.assertEqual(result["used_days"], 10)
        self.assertEqual(result["total"], round(3100 * 10 / 31, 2))

    def test_cancel_on_last_day_charges_full_month(self):
        result = cancellation_amount(3100, date(2026, 12, 31))
        self.assertEqual(result["used_days"], 31)
        self.assertEqual(result["total"], 3100)

    def test_first_day_upgrade_has_no_old_days(self):
        result = split_month_amount(1000, 1500, date(2026, 2, 1))
        self.assertEqual(result["old_days"], 0)
        self.assertEqual(result["new_days"], 28)


class IpReleaseTests(unittest.TestCase):
    def test_release_to_available_clears_assignment(self):
        db = SessionLocal()
        pool_id = None
        sale_id = None
        live_before = None
        try:
            live_before = [
                dict(row)
                for row in db.execute(
                    text("SELECT id, status, service_sale_id FROM ip_pool WHERE id IN (1, 2) ORDER BY id")
                ).mappings()
            ]
            customer_row = db.execute(text("SELECT id FROM customers ORDER BY id LIMIT 1")).first()
            if not customer_row:
                self.skipTest("customer missing")
            sale = ServiceSale(customer_id=int(customer_row[0]), service_type="internet", status="teklif")
            db.add(sale)
            db.commit()
            db.refresh(sale)
            sale_id = sale.id
            row = MasterDataService(db).save_ip_pool(
                record_id=None,
                address="203.0.113.77",
                status="available",
                notes="part4-test",
            )
            pool_id = row.id
            allocated = MasterDataService(db).allocate(sale_id, pool_id)
            self.assertEqual(allocated.status, "assigned")
            self.assertEqual(allocated.service_sale_id, sale_id)
            released = MasterDataService(db).release_to_available(sale_id)
            self.assertEqual(released, 1)
            db.refresh(allocated)
            self.assertEqual(allocated.status, "available")
            self.assertIsNone(allocated.service_sale_id)
            live_after = [
                dict(row)
                for row in db.execute(
                    text("SELECT id, status, service_sale_id FROM ip_pool WHERE id IN (1, 2) ORDER BY id")
                ).mappings()
            ]
            self.assertEqual(live_after, live_before)
        finally:
            if pool_id is not None:
                db.execute(text("DELETE FROM ip_pool WHERE id = :id"), {"id": pool_id})
            if sale_id is not None:
                db.execute(text("DELETE FROM service_status_logs WHERE service_sale_id = :id"), {"id": sale_id})
                db.execute(text("DELETE FROM service_sales WHERE id = :id"), {"id": sale_id})
            db.commit()
            db.close()


if __name__ == "__main__":
    unittest.main()
