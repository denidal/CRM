import unittest
from datetime import date

from system.domain.billing_proration import (
    format_cancel_billing_note,
    format_split_billing_note,
    split_month_amount,
)
from system.domain.capacity import capacity_rank, filter_capacity_options


class CapacityAndBillingTextTests(unittest.TestCase):
    def test_upgrade_keeps_only_higher_speeds(self):
        options = [
            {"label": "50 Mbps", "price": 1},
            {"label": "100 Mbps", "price": 2},
            {"label": "200 Mbps", "price": 3},
        ]
        upgrade = filter_capacity_options(options, "100 Mbps", direction="upgrade")
        downgrade = filter_capacity_options(options, "100 Mbps", direction="downgrade")
        self.assertEqual([row["label"] for row in upgrade], ["200 Mbps"])
        self.assertEqual([row["label"] for row in downgrade], ["50 Mbps"])

    def test_cidr_rank_treats_smaller_prefix_as_larger(self):
        self.assertGreater(capacity_rank("/24"), capacity_rank("/25"))

    def test_split_note_explains_month_remainder(self):
        result = split_month_amount(6611.61, 1317.1 * 31 / 3, date(2026, 12, 29))
        note = format_split_billing_note(result, kind="upgrade", currency="TL")
        self.assertIn("bu ay 31 gün", note)
        self.assertIn("kalan", note)
        self.assertIn("faturalama toplamı", note)
        cancel = format_cancel_billing_note(
            {"days_in_month": 31, "used_days": 10, "total": 100},
            currency="TL",
        )
        self.assertIn("kalan 21 günü", cancel)


if __name__ == "__main__":
    unittest.main()
