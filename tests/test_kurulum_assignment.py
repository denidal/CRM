import unittest

from fastapi.testclient import TestClient
from sqlalchemy import text

from data.config.db import SessionLocal
from data.models.service_sale import ServiceSale
from data.models.user import User
from main import app
from system.auth.jwt import create_access_token


class KurulumAssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.db = SessionLocal()
        self.sale_id = None
        self.other_user_id = None
        self.created_user = False

    def tearDown(self):
        if self.sale_id is not None:
            self.db.execute(text("DELETE FROM service_status_logs WHERE service_sale_id = :id"), {"id": self.sale_id})
            self.db.execute(text("DELETE FROM service_sales WHERE id = :id"), {"id": self.sale_id})
        if self.created_user and self.other_user_id is not None:
            self.db.execute(text("DELETE FROM users WHERE id = :id"), {"id": self.other_user_id})
        self.db.commit()
        self.db.close()

    def _cookie(self, user_id: int) -> dict[str, str]:
        return {"auth_token": create_access_token({"id": user_id})}

    def _release_db(self) -> None:
        self.db.rollback()
        self.db.close()
        self.db = SessionLocal()

    def _customer_id(self) -> int:
        row = self.db.execute(text("SELECT id FROM customers ORDER BY id LIMIT 1")).first()
        if not row:
            self.skipTest("customer missing")
        return int(row[0])

    def _make_sale(self, status: str, teknik_user_id: int | None = None) -> ServiceSale:
        sale = ServiceSale(
            customer_id=self._customer_id(),
            service_type="metro",
            status=status,
            contract_durum=status,
            internet_hiz="100 Mbps",
            fiyat=1000,
            l1_servis_adi="VPN Hizmeti",
            paket_adi="100 Mbps VPN Hizmeti",
            teknik_user_id=teknik_user_id,
            switch_name="Eski Switch",
            vlan_id="10",
            notes="eski not",
        )
        self.db.add(sale)
        self.db.commit()
        self.db.refresh(sale)
        self.sale_id = sale.id
        self.db.expunge(sale)
        self.db.rollback()
        return sale

    def _ensure_other_teknik(self) -> int:
        existing = self.db.execute(
            text("SELECT id FROM users WHERE username = 'teknik_test_other'")
        ).first()
        if existing:
            self.other_user_id = int(existing[0])
            return self.other_user_id
        user = User(
            username="teknik_test_other",
            email="teknik_test_other@example.local",
            password_hash="unused",
            full_name="Teknik Other",
            role_id=4,
            is_active=True,
        )
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)
        self.other_user_id = user.id
        self.created_user = True
        self.db.rollback()
        return user.id

    def test_self_assign_kurulum_and_edit_persists(self):
        sale = self._make_sale("kurulum")
        sale_id = sale.id
        cookies = self._cookie(3)
        self._release_db()
        detail = self.client.get(f"/services/{sale_id}", cookies=cookies)
        self.assertEqual(detail.status_code, 200)
        self.assertIn("Üzerime Al", detail.text)
        self.assertIn("Kurulum kuyruğu", detail.text)
        self.assertNotIn(">Düzenle</button>", detail.text)

        claimed = self.client.post(f"/services/{sale_id}/claim", cookies=cookies, follow_redirects=False)
        self.assertEqual(claimed.status_code, 303)
        sale = self.db.get(ServiceSale, sale_id)
        self.assertEqual(sale.teknik_user_id, 3)

        log = self.db.execute(
            text(
                "SELECT note, action_kind FROM service_status_logs "
                "WHERE service_sale_id = :id ORDER BY id DESC LIMIT 1"
            ),
            {"id": sale_id},
        ).mappings().first()
        self.assertEqual(log["action_kind"], "claim")
        self.assertIn("kurulum atama", log["note"])
        self.assertIn("Atanmamış →", log["note"])
        self.assertIn("Teknik One", log["note"])
        self._release_db()

        saved = self.client.post(
            f"/services/{sale_id}",
            cookies=cookies,
            data={
                "switch_name": "Cisco 9300",
                "vlan_id": "220",
                "port_id": "Gi1/0/8",
                "equipment_ownership": "Interfiber",
                "notes": "kurulum notu",
                "ip_source": "verme",
                "assigned_ip": "10.0.0.8",
            },
            follow_redirects=False,
        )
        self.assertEqual(saved.status_code, 303)
        self.db.rollback()
        sale = self.db.get(ServiceSale, sale_id)
        self.assertEqual(sale.switch_name, "Cisco 9300")
        self.assertEqual(str(sale.vlan_id), "220")
        self.assertEqual(sale.notes, "kurulum notu")
        self._release_db()

        reloaded = self.client.get(f"/services/{sale_id}", cookies=cookies)
        self.assertEqual(reloaded.status_code, 200)
        self.assertIn("Cisco 9300", reloaded.text)
        self.assertIn("220", reloaded.text)
        self.assertIn("kurulum notu", reloaded.text)
        self.assertIn(">Düzenle</button>", reloaded.text)
        self.db.rollback()

        edit_log = self.db.execute(
            text(
                "SELECT note FROM service_status_logs "
                "WHERE service_sale_id = :id AND action_kind = 'edit' ORDER BY id DESC LIMIT 1"
            ),
            {"id": sale_id},
        ).mappings().first()
        self.assertIsNotNone(edit_log)
        self.assertIn("Switch: Eski Switch → Cisco 9300", edit_log["note"])
        self.assertIn("VLAN Bilgisi: 10 → 220", edit_log["note"])
        self.assertNotIn("{", edit_log["note"])

    def test_unassigned_or_other_teknik_cannot_edit(self):
        sale = self._make_sale("kurulum")
        sale_id = sale.id
        other_id = self._ensure_other_teknik()
        self._release_db()
        unassigned = self.client.post(
            f"/services/{sale_id}",
            cookies=self._cookie(3),
            data={"switch_name": "Yetkisiz"},
            follow_redirects=False,
        )
        self.assertEqual(unassigned.status_code, 403)

        sale = self.db.get(ServiceSale, sale_id)
        sale.teknik_user_id = 3
        self.db.commit()
        self._release_db()
        other = self.client.post(
            f"/services/{sale_id}",
            cookies=self._cookie(other_id),
            data={"switch_name": "Baska Teknisyen"},
            follow_redirects=False,
        )
        self.assertEqual(other.status_code, 403)
        self.db.rollback()
        sale = self.db.get(ServiceSale, sale_id)
        self.assertEqual(sale.switch_name, "Eski Switch")

        sale.status = "handover"
        sale.contract_durum = "handover"
        self.db.commit()
        self._release_db()
        handover_page = self.client.get(f"/services/{sale_id}", cookies=self._cookie(3))
        self.assertEqual(handover_page.status_code, 200)
        self.assertNotIn(">Düzenle</button>", handover_page.text)
        self.assertNotIn('name="vlan_id"', handover_page.text)
        self.assertNotIn('name="switch_name"', handover_page.text)
        handover_edit = self.client.post(
            f"/services/{sale_id}",
            cookies=self._cookie(3),
            data={"switch_name": "Handover Edit", "vlan_id": "999"},
            follow_redirects=False,
        )
        self.assertEqual(handover_edit.status_code, 403)
        self.db.rollback()
        sale = self.db.get(ServiceSale, sale_id)
        self.assertEqual(sale.switch_name, "Eski Switch")
        self.assertEqual(str(sale.vlan_id), "10")

    def test_handover_hides_assignment_actions_for_teknik(self):
        sale = self._make_sale("handover", teknik_user_id=3)
        sale_id = sale.id
        self._release_db()
        page = self.client.get(f"/services/{sale_id}", cookies=self._cookie(3))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("Üzerime Al", page.text)
        self.assertNotIn("Kurulum Atama", page.text)
        self.assertNotIn("Handover kuyruğu", page.text)
        self.assertNotIn(">Düzenle</button>", page.text)
        self.assertNotIn('name="vlan_id"', page.text)

        listing = self.client.get("/servisler", cookies=self._cookie(3))
        self.assertEqual(listing.status_code, 200)
        self.assertNotIn("Handover kuyruğu", listing.text)

    def test_admin_assigns_kurulum_service(self):
        sale = self._make_sale("kurulum")
        sale_id = sale.id
        self._release_db()
        assigned = self.client.post(
            f"/services/{sale_id}/assign",
            cookies=self._cookie(1),
            data={"teknik_user_id": "3"},
            follow_redirects=False,
        )
        self.assertEqual(assigned.status_code, 303)
        self.db.rollback()
        sale = self.db.get(ServiceSale, sale_id)
        self.assertEqual(sale.teknik_user_id, 3)
        self.db.rollback()
        log = self.db.execute(
            text(
                "SELECT note FROM service_status_logs "
                "WHERE service_sale_id = :id ORDER BY id DESC LIMIT 1"
            ),
            {"id": sale_id},
        ).mappings().first()
        self.assertIn("System Admin · kurulum atama · Teknik Ekip: Atanmamış → Teknik One", log["note"])


if __name__ == "__main__":
    unittest.main()
