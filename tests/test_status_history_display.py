import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import text

from data.config.db import SessionLocal
from data.models.service_sale import ServiceSale, ServiceStatusLog
from main import app
from system.auth.jwt import create_access_token
from visuals.helpers import STATUS_LOG_PAGE_SIZE, short_status_note


class StatusHistoryDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_short_notes_hide_long_commercial_feedback(self):
        upgrade = SimpleNamespace(
            action_kind="upgrade",
            note=(
                "upgrade kaydedildi. Ürün: 1000 Mbps ME Internet Hizmeti. Hız: 1000 Mbps. "
                "Akış teklif adımına döndü. Önce/sonra özeti Statü Geçmişi kaydındadır."
            ),
            before_snapshot='{"status": "faturalama", "internet_hiz": "200 Mbps"}',
            after_snapshot='{"status": "teklif", "internet_hiz": "1000 Mbps"}',
        )
        self.assertEqual(short_status_note(upgrade), "Upgrade · 200 Mbps → 1000 Mbps")
        self.assertNotIn("kaydedildi", short_status_note(upgrade))
        self.assertNotIn("{", short_status_note(upgrade))

        iptal = SimpleNamespace(
            action_kind="iptal",
            note="İptal talebi: müşteri vazgeçti. Akış teklif adımına döndü. Satış onayında IP havuza döner.",
            before_snapshot='{"status": "faturalama"}',
            after_snapshot='{"status": "teklif"}',
        )
        self.assertEqual(short_status_note(iptal), "İptal")

        transition = SimpleNamespace(
            action_kind="transition",
            note="Kurulum başlangıç tarihi: 2026-12-28. Sonraki adım: teknik ekip kurulum tamamlama",
            before_snapshot=None,
            after_snapshot=None,
        )
        self.assertEqual(short_status_note(transition), "Kurulum başlangıç tarihi: 2026-12-28")

        claim = SimpleNamespace(
            action_kind="claim",
            note="Teknik One · kurulum atama · Teknik Ekip: Atanmamış → Teknik One",
            before_snapshot=None,
            after_snapshot=None,
        )
        self.assertEqual(short_status_note(claim), "Atama")

    def test_history_is_short_and_paginated_newest_first(self):
        db = SessionLocal()
        sale_id = None
        try:
            customer_row = db.execute(text("SELECT id FROM customers ORDER BY id LIMIT 1")).first()
            if not customer_row:
                self.skipTest("customer missing")
            sale = ServiceSale(
                customer_id=int(customer_row[0]),
                service_type="metro",
                status="faturalama",
                contract_durum="faturalama",
                internet_hiz="1000 Mbps",
                fiyat=1000,
                l1_servis_adi="VPN Hizmeti",
                paket_adi="1000 Mbps VPN Hizmeti",
            )
            db.add(sale)
            db.commit()
            db.refresh(sale)
            sale_id = sale.id
            now = datetime.now()
            db.add(
                ServiceStatusLog(
                    service_sale_id=sale_id,
                    old_status="faturalama",
                    new_status="teklif",
                    changed_by="acc_mnger",
                    actor_role="acc_mnger",
                    actor_name="Tester",
                    action_kind="upgrade",
                    note=(
                        "upgrade kaydedildi. Ürün: 1000 Mbps VPN Hizmeti. Hız: 1000 Mbps. "
                        "Akış teklif adımına döndü. Önce/sonra özeti Statü Geçmişi kaydındadır."
                    ),
                    before_snapshot='{"status": "faturalama", "internet_hiz": "200 Mbps"}',
                    after_snapshot='{"status": "teklif", "internet_hiz": "1000 Mbps"}',
                    changed_at=now,
                )
            )
            for index in range(STATUS_LOG_PAGE_SIZE + 1):
                db.add(
                    ServiceStatusLog(
                        service_sale_id=sale_id,
                        old_status="teklif",
                        new_status="kurulum",
                        changed_by="acc_mnger",
                        actor_role="acc_mnger",
                        actor_name="Tester",
                        action_kind="transition",
                        note=f"Kurulum başlangıç tarihi: 2026-12-2{index}. Sonraki adım: teknik ekip kurulum tamamlama",
                        changed_at=now - timedelta(minutes=index + 1),
                    )
                )
            db.commit()
        finally:
            db.close()

        cookies = {"auth_token": create_access_token({"id": 1})}
        try:
            page1 = self.client.get(f"/services/{sale_id}", cookies=cookies)
            self.assertEqual(page1.status_code, 200)
            self.assertIn("Upgrade · 200 Mbps → 1000 Mbps", page1.text)
            self.assertNotIn("upgrade kaydedildi", page1.text)
            self.assertNotIn("önce:", page1.text)
            self.assertNotIn("sonra:", page1.text)
            self.assertNotIn('{"status": "faturalama"', page1.text)
            self.assertEqual(page1.text.count('class="srv-log-row"'), STATUS_LOG_PAGE_SIZE)
            self.assertIn("Sayfa 1 / 2", page1.text)
            self.assertIn("log_page=2", page1.text)
            self.assertNotIn("Sonraki adım", page1.text)

            page2 = self.client.get(f"/services/{sale_id}?log_page=2", cookies=cookies)
            self.assertEqual(page2.status_code, 200)
            self.assertEqual(page2.text.count('class="srv-log-row"'), 2)
            self.assertIn("Sayfa 2 / 2", page2.text)
            self.assertNotIn("Upgrade · 200 Mbps → 1000 Mbps", page2.text)
        finally:
            db = SessionLocal()
            try:
                if sale_id is not None:
                    db.execute(text("DELETE FROM service_status_logs WHERE service_sale_id = :id"), {"id": sale_id})
                    db.execute(text("DELETE FROM service_sales WHERE id = :id"), {"id": sale_id})
                    db.commit()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
