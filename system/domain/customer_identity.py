"""Customer name normalization and duplicate-name errors."""

from __future__ import annotations

import re
import unicodedata

_TR_FOLD = str.maketrans(
    {
        "I": "ı",
        "İ": "i",
        "Ş": "ş",
        "Ğ": "ğ",
        "Ü": "ü",
        "Ö": "ö",
        "Ç": "ç",
    }
)


class DuplicateCustomerNameError(ValueError):
    """Raised when Müşteri / İşletme Adı collides with an existing customer."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(
            f"Bu Müşteri / İşletme Adı zaten kayıtlı: {name}. "
            "Aynı ad büyük/küçük harf ve boşluk farkıyla tekrar kullanılamaz."
        )


def collapse_customer_name(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def normalize_customer_name(value: str | None) -> str:
    """Case-insensitive, trimmed, whitespace-collapsed comparison key."""
    text = collapse_customer_name(value).translate(_TR_FOLD)
    return text.casefold()


def is_international_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    raw = str(value or "").strip().casefold()
    return raw in {"1", "true", "yes", "on", "yurtdisi", "yurtdışı", "international"}
