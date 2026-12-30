import unittest
from datetime import date

from sqlalchemy import text

from data.config.db import SessionLocal
from data.models.service_sale import ServiceSale
from system.domain.service_hierarchy import format_service_display_name
from system.services.service_sale_service import ServiceSaleService


class CommercialUpgradeTests(unittest.TestCase):
    def test_display_name_includes_speed(self):
        name = format_service_display_name("ME RS Internet", "200 Mbps")
        self.assertIn("200", name)

    def test_upgrade_updates_product_and_resets_workflow(self):
        db = SessionLocal()
        sale = None
        snapshot = None
        try:
            sale = db.get(ServiceSale, 6)
            if sale is None:
                self.skipTest("service 6 missing")
            snapshot = {
                "status": sale.status,
                "contract_durum": sale.contract_durum,
                "internet_hiz": sale.internet_hiz,
                "paket_adi": sale.paket_adi,
                "servis_gosterim_adi": sale.servis_gosterim_adi,
                "product_id": sale.product_id,
                "fiyat": sale.fiyat,
                "previous_fiyat": sale.previous_fiyat,
                "previous_hiz": sale.previous_hiz,
                "commercial_change_type": sale.commercial_change_type,
                "commercial_change_date": sale.commercial_change_date,
                "commercial_stage": sale.commercial_stage,
                "prorated_amount": sale.prorated_amount,
                "billing_proration_note": sale.billing_proration_note,
                "teklif_giris_tarihi": sale.teklif_giris_tarihi,
                "kurulum_baslangic_tarihi": sale.kurulum_baslangic_tarihi,
                "kurulum_tamamlanma_tarihi": sale.kurulum_tamamlanma_tarihi,
                "handover_kabul_tarihi": sale.handover_kabul_tarihi,
                "faturalama_tarihi": sale.faturalama_tarihi,
            }
            old_speed = sale.internet_hiz
            old_name = sale.servis_gosterim_adi or sale.paket_adi
            ServiceSaleService(db).apply_commercial_change(
                6,
                kind="upgrade",
                new_speed="/25",
                new_price="2500",
                transition_date=date.today(),
                actor={"changed_by": "acc_mnger", "actor_role": "acc_mnger"},
            )
            db.refresh(sale)
            self.assertEqual(sale.internet_hiz, "/25")
            self.assertTrue(sale.servis_gosterim_adi)
            self.assertNotEqual(sale.servis_gosterim_adi, old_name)
            self.assertEqual(sale.paket_adi, sale.servis_gosterim_adi)
            self.assertEqual(sale.status, "teklif")
            self.assertEqual(sale.commercial_stage, "pending_teknik")
            self.assertEqual(sale.previous_hiz, old_speed)
            log = db.execute(
                text(
                    "SELECT new_status, action_kind, actor_role, before_snapshot, after_snapshot, note "
                    "FROM service_status_logs "
                    "WHERE service_sale_id = 6 ORDER BY id DESC LIMIT 1"
                )
            ).mappings().first()
            self.assertEqual(log["new_status"], "teklif")
            self.assertEqual(log["action_kind"], "upgrade")
            self.assertTrue(log["before_snapshot"])
            self.assertTrue(log["after_snapshot"])
            self.assertEqual(log["note"], "Upgrade")
        finally:
            if sale is not None and snapshot is not None:
                for key, value in snapshot.items():
                    setattr(sale, key, value)
                db.execute(
                    text(
                        "DELETE FROM service_status_logs WHERE id = ("
                        "SELECT id FROM service_status_logs WHERE service_sale_id = 6 "
                        "AND action_kind = 'upgrade' ORDER BY id DESC LIMIT 1)"
                    )
                )
                db.commit()
            db.close()


if __name__ == "__main__":
    unittest.main()
