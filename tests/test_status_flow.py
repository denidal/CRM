import unittest

from system.domain.status_flow import (
    STEP_ACTORS,
    assert_forward_transition,
    audit_field,
    next_forward_status,
)


class StatusFlowTests(unittest.TestCase):
    def test_forward_order(self):
        self.assertEqual(next_forward_status("teklif"), ("kurulum", "Kurulum"))
        self.assertEqual(next_forward_status("kurulum"), ("handover", "Handover"))
        self.assertEqual(next_forward_status("handover"), ("satis_onay", "Satış Onayı"))
        self.assertEqual(next_forward_status("satis_onay"), ("faturalama", "Faturalama"))
        self.assertIsNone(next_forward_status("faturalama"))

    def test_cannot_skip_or_go_back(self):
        with self.assertRaises(ValueError):
            assert_forward_transition("teklif", "handover")
        with self.assertRaises(ValueError):
            assert_forward_transition("handover", "kurulum")

    def test_visible_dates_and_actors(self):
        self.assertEqual(audit_field("teklif")[1], "Teklif Giriş Tarihi")
        self.assertEqual(audit_field("kurulum")[1], "Kurulum başlangıç tarihi")
        self.assertEqual(audit_field("handover")[1], "Kurulum tamamlanma tarihi")
        self.assertEqual(audit_field("satis_onay")[1], "Handover kabul tarihi")
        self.assertEqual(audit_field("faturalama")[1], "Faturalama tarihi")
        self.assertEqual(STEP_ACTORS["kurulum"], "acc_mnger")
        self.assertEqual(STEP_ACTORS["handover"], "teknik_ekip")
        self.assertEqual(STEP_ACTORS["satis_onay"], "teknik_ekip")
        self.assertEqual(STEP_ACTORS["faturalama"], "acc_mnger")


if __name__ == "__main__":
    unittest.main()
