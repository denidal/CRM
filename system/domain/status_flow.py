"""Forward-only service status matrix and the audit date recorded on entry."""

from __future__ import annotations

import unicodedata

FORWARD_STATUSES: list[tuple[str, str, str, str]] = [
    ("teklif", "Teklif", "teklif_giris_tarihi", "Teklif Giriş Tarihi"),
    ("kurulum", "Kurulum", "kurulum_baslangic_tarihi", "Kurulum başlangıç tarihi"),
    ("handover", "Handover", "kurulum_tamamlanma_tarihi", "Kurulum tamamlanma tarihi"),
    ("satis_onay", "Satış Onayı", "handover_kabul_tarihi", "Handover kabul tarihi"),
    ("faturalama", "Faturalama", "faturalama_tarihi", "Faturalama tarihi"),
]

NEXT_HINTS = {
    "teklif": "Sonraki adım: acc_mnger teklif onayı alma",
    "kurulum": "Sonraki adım: teknik ekip kurulum tamamlama",
    "handover": "Sonraki adım: teknik ekip müşteri teknik ekiplerinden handover onayını alma",
    "satis_onay": "Sonraki adım: acc_mnger onaylama",
    "faturalama": "Faturalama tamamlandı",
}

STEP_ACTORS = {
    "kurulum": "acc_mnger",
    "handover": "teknik_ekip",
    "satis_onay": "teknik_ekip",
    "faturalama": "acc_mnger",
}

_ALIASES = {
    "acc mnger onay": "satis_onay",
    "acc_mnger_onay": "satis_onay",
    "satis onay": "satis_onay",
    "satış onay": "satis_onay",
    "satis onayi": "satis_onay",
    "satış onayı": "satis_onay",
    "satis_onayi": "satis_onay",
    "onaylandi": "faturalama",
    "onaylandı": "faturalama",
    "faturalanan": "faturalama",
    "aktif": "faturalama",
    "active": "faturalama",
}

_ORDER = [key for key, *_ in FORWARD_STATUSES]
_RANK = {key: index for index, key in enumerate(_ORDER)}
_LABELS = {key: label for key, label, *_ in FORWARD_STATUSES}
_DATE_FIELDS = {key: field for key, _, field, _ in FORWARD_STATUSES}
_DATE_LABELS = {key: label for key, _, _, label in FORWARD_STATUSES}


def _fold(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", (value or "").strip().casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(str.maketrans("ışğüöç", "isguoc"))
    return " ".join(text.replace("/", " ").replace("-", " ").replace("_", " ").split())


def canonical_status(value: str | None) -> str:
    folded = _fold(value)
    if not folded:
        return "teklif"
    if folded in _ALIASES:
        return _ALIASES[folded]
    key = folded.replace(" ", "_")
    if key in _RANK:
        return key
    if folded in _RANK:
        return folded
    return key


def status_label(value: str | None) -> str:
    key = canonical_status(value)
    return _LABELS.get(key, value or "—")


def status_rank(value: str | None) -> int | None:
    return _RANK.get(canonical_status(value))


def next_forward_status(value: str | None) -> tuple[str, str] | None:
    rank = status_rank(value)
    if rank is None or rank + 1 >= len(_ORDER):
        return None
    key = _ORDER[rank + 1]
    return key, _LABELS[key]


def audit_field(value: str | None) -> tuple[str, str, str] | None:
    key = canonical_status(value)
    field = _DATE_FIELDS.get(key)
    if not field:
        return None
    return field, _DATE_LABELS[key], NEXT_HINTS.get(key, "")


def assert_forward_transition(old_status: str | None, new_status: str | None) -> str:
    """Return the canonical new status, or raise if the move goes backward or skips."""
    new_key = canonical_status(new_status)
    old_key = canonical_status(old_status)
    if new_key == "iptal":
        raise ValueError("İptal yalnızca İptal işlemi ile tamamlanır.")
    if new_key not in _RANK:
        raise ValueError("Bu durum ileri akışta yok.")
    if new_key == old_key:
        return new_key
    if old_key not in _RANK:
        raise ValueError("Bu kaydın durumu ileri akışta değil.")
    old_rank = _RANK[old_key]
    new_rank = _RANK[new_key]
    if new_rank < old_rank:
        raise ValueError(
            f"Durum geri alınamaz ({status_label(old_key)} → {status_label(new_key)})."
        )
    if new_rank > old_rank + 1:
        nxt = _LABELS[_ORDER[old_rank + 1]]
        raise ValueError(f"Yalnızca sıradaki duruma geçilebilir: {nxt}.")
    return new_key
