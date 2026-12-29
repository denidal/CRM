import unittest

from system.domain.customer_identity import DuplicateCustomerNameError, normalize_customer_name
from system.services.customer_service import CustomerService
from system.services.tckn_lookup import lookup_tckn


class CustomerCardTests(unittest.TestCase):
    def test_name_normalization(self):
        self.assertEqual(normalize_customer_name("  Deniz   Hotel "), "deniz hotel")
        self.assertEqual(
            normalize_customer_name("Kuzey Fiber Telekomünikasyon A.ş"),
            normalize_customer_name("kuzey fiber telekomünikasyon a.ş"),
        )

    def test_duplicate_error_message(self):
        err = DuplicateCustomerNameError("Deniz Hotel")
        self.assertIn("zaten kayıtlı", str(err))

    def test_international_tax_optional_and_foreign_id_required(self):
        svc = CustomerService.__new__(CustomerService)
        national = {
            "otel_adi": "Deneme",
            "firma_unvan": "Deneme Ltd",
            "yetkili_adi": "Ali",
            "yetkili_soyadi": "Yilmaz",
            "irtibat_yetkili_telefon": "05551112233",
            "irtibat_yetkili_email": "ali@example.com",
            "il": "Istanbul",
            "ilce": "Kadikoy",
            "otel_adres": "Adres",
            "faturalama_adresi": "Adres",
            "faturalama_para_birimi": "TL",
            "odeme_vade_suresi": "30",
            "is_international": False,
            "tc_kimlik_no": "12345678901",
        }
        with self.assertRaises(ValueError):
            svc._validate_faz0_fields(national, require_card=False)

        international = dict(national)
        international["is_international"] = True
        international["abone_kimlik_tipi"] = "Pasaport"
        international["kimlik_seri_no"] = "P123"
        svc._validate_faz0_fields(international, require_card=False)

        with self.assertRaises(ValueError):
            svc._validate_contact(
                {
                    "finans_yabanci": True,
                    "finans_ad_soyad": "Jane Doe",
                    "finans_dogum_tarihi": "1990-01-01",
                    "finans_email": "jane@example.com",
                    "finans_telefon": "05551112233",
                },
                "finans",
                "Varsayılan Finans Kontak",
                False,
            )

    def test_tckn_stub_is_safe(self):
        bad = lookup_tckn("123")
        self.assertFalse(bad["ok"])
        stub = lookup_tckn("12345678901")
        self.assertIn("configured", stub)
        self.assertIn("message", stub)


if __name__ == "__main__":
    unittest.main()
