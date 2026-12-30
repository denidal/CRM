import unittest

from fastapi.testclient import TestClient
from sqlalchemy import text

from data.config.db import SessionLocal
from main import app
from system.auth.jwt import create_access_token
from system.domain.circuit_number import luhn_is_valid, make_circuit_number, next_circuit_number
from system.domain.customer_public import is_public_customer_id, new_customer_public_id


class CircuitAndPublicIdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_luhn_circuit_numbers(self):
        number = make_circuit_number(1)
        self.assertEqual(len(number), 10)
        self.assertTrue(luhn_is_valid(number))
        self.assertFalse(luhn_is_valid(number[:-1] + ("0" if number[-1] != "0" else "1")))
        nxt = next_circuit_number({number})
        self.assertNotEqual(nxt, number)
        self.assertTrue(luhn_is_valid(nxt))

    def test_public_customer_ids_are_unpredictable(self):
        first = new_customer_public_id()
        second = new_customer_public_id()
        self.assertTrue(is_public_customer_id(first))
        self.assertNotEqual(first, second)
        self.assertFalse(is_public_customer_id("1"))
        self.assertFalse(is_public_customer_id("8"))

    def test_numeric_customer_url_is_rejected(self):
        db = SessionLocal()
        try:
            from data.migrations.identity_backfill import backfill_identity

            backfill_identity(db)
            row = db.execute(text("SELECT id, public_id FROM customers ORDER BY id LIMIT 1")).first()
            if not row:
                self.skipTest("customer missing")
            customer_id, public_id = int(row[0]), row[1]
        finally:
            db.close()

        cookies = {"auth_token": create_access_token({"id": 1})}
        numeric = self.client.get(f"/customers/{customer_id}", cookies=cookies)
        self.assertEqual(numeric.status_code, 404)
        public = self.client.get(f"/customers/{public_id}", cookies=cookies)
        self.assertEqual(public.status_code, 200)
        self.assertIn(public_id, public.text)


if __name__ == "__main__":
    unittest.main()
