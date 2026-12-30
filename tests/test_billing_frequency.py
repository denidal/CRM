import unittest

from system.domain.service_hierarchy import get_l1_rule


class BillingFrequencyTests(unittest.TestCase):
    def test_metro_internet_is_monthly(self):
        rule = get_l1_rule("ME RS Internet Hizmeti")
        self.assertIsNotNone(rule)
        self.assertEqual(rule["billing"], "Aylık")

    def test_ip_satin_alma_is_one_time(self):
        rule = get_l1_rule("IP Satınalma")
        self.assertIsNotNone(rule)
        self.assertEqual(rule["billing"], "Tek Seferlik")


if __name__ == "__main__":
    unittest.main()
