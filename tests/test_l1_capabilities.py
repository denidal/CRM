import unittest

from system.domain.service_hierarchy import l1_capabilities


class L1CapabilityTests(unittest.TestCase):
    def test_me_rs_has_ip_without_pop_or_p2p(self):
        caps = l1_capabilities("ME RS Internet Hizmeti")
        self.assertFalse(caps["requires_pop"])
        self.assertTrue(caps["requires_ip"])
        self.assertFalse(caps["requires_p2p_link"])
        self.assertFalse(caps["requires_b_ucu"])

    def test_me_if_has_no_pop(self):
        caps = l1_capabilities("ME IF Internet Hizmeti")
        self.assertFalse(caps["requires_pop"])
        self.assertTrue(caps["requires_ip"])
        self.assertTrue(caps["requires_p2p_link"])

    def test_wifi_hides_p2p_questions(self):
        caps = l1_capabilities("WIFI Internet Hizmeti")
        self.assertTrue(caps["requires_pop"])
        self.assertFalse(caps["requires_p2p_link"])
        self.assertFalse(caps["requires_circuit_type"])

    def test_p2p_has_no_pop(self):
        caps = l1_capabilities("P2P Kapasite Hizmeti")
        self.assertFalse(caps["requires_pop"])
        self.assertTrue(caps["requires_ip"])
        self.assertTrue(caps["requires_circuit_type"])

    def test_mpls_has_no_pop_or_ip(self):
        caps = l1_capabilities("MPLS VPN Hizmeti")
        self.assertFalse(caps["requires_pop"])
        self.assertFalse(caps["requires_ip"])
        self.assertFalse(caps["full_form"])


if __name__ == "__main__":
    unittest.main()
