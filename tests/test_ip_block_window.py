import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from system.domain.ip_block_window import address_window_open, block_covers_address, block_is_active


class IpBlockWindowTests(unittest.TestCase):
    def test_single_ip_inside_range(self):
        self.assertTrue(block_covers_address("185.10.20.25", "185.10.20.0", "185.10.20.63"))
        self.assertFalse(block_covers_address("185.10.20.80", "185.10.20.0", "185.10.20.63"))

    def test_cidr_overlaps_range(self):
        self.assertTrue(block_covers_address("185.10.20.0/26", "185.10.20.10", "185.10.20.20"))

    def test_window_closes_after_end(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        block = SimpleNamespace(
            ip_start="185.10.20.0",
            ip_end="185.10.20.63",
            allocation_start_date=now - timedelta(days=10),
            allocation_end_date=now - timedelta(minutes=1),
        )
        self.assertFalse(block_is_active(block.allocation_start_date, block.allocation_end_date, now))
        self.assertFalse(address_window_open("185.10.20.25", [block], now))

    def test_window_open_inside_dates(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        block = SimpleNamespace(
            ip_start="193.255.12.0",
            ip_end="193.255.12.63",
            allocation_start_date=now - timedelta(days=1),
            allocation_end_date=now + timedelta(days=1),
        )
        self.assertTrue(address_window_open("193.255.12.14", [block], now))
        self.assertIsNone(address_window_open("10.0.0.1", [block], now))


if __name__ == "__main__":
    unittest.main()
