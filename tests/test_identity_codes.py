import unittest

from system.domain.service_hierarchy import (
    assert_if_customer_code,
    assert_if_location_code,
    next_if_customer_code,
    next_if_location_code,
)


class IdentityCodeTests(unittest.TestCase):
    def test_customer_code_range(self):
        self.assertEqual(assert_if_customer_code("if0001"), "IF0001")
        self.assertEqual(assert_if_customer_code("IF9999"), "IF9999")
        with self.assertRaises(ValueError):
            assert_if_customer_code("IF0000")
        with self.assertRaises(ValueError):
            assert_if_customer_code("MST001")

    def test_next_customer_code_skips_used_values(self):
        self.assertEqual(next_if_customer_code({"IF0001", "IF0002"}), "IF0003")

    def test_location_code_is_scoped_to_customer(self):
        self.assertEqual(assert_if_location_code("IF0001A1", "IF0001"), "IF0001A1")
        self.assertEqual(assert_if_location_code("IF9999Z9", "IF9999"), "IF9999Z9")
        with self.assertRaises(ValueError):
            assert_if_location_code("IF0001A0", "IF0001")
        with self.assertRaises(ValueError):
            assert_if_location_code("IF0002A1", "IF0001")

    def test_next_location_code_starts_at_a1(self):
        self.assertEqual(next_if_location_code("IF0001", set()), "IF0001A1")
        self.assertEqual(next_if_location_code("IF0001", {"IF0001A1"}), "IF0001A2")
        self.assertEqual(next_if_location_code("IF0001", {f"IF0001A{n}" for n in range(1, 10)}), "IF0001B1")


if __name__ == "__main__":
    unittest.main()
