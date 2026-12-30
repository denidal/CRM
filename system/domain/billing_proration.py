"""Month-split proration for upgrade/downgrade and cancellation."""

from __future__ import annotations

import calendar
from datetime import date


def _month_days(day: date) -> int:
    return calendar.monthrange(day.year, day.month)[1]


def split_month_amount(old_monthly: float, new_monthly: float, transition: date) -> dict[str, float | int]:
    """Old price from the 1st through the day before transition; new price from transition through month end."""
    days = _month_days(transition)
    old_days = max(0, transition.day - 1)
    new_days = days - old_days
    old_part = round((old_monthly * old_days) / days, 2)
    new_part = round((new_monthly * new_days) / days, 2)
    return {
        "days_in_month": days,
        "old_days": old_days,
        "new_days": new_days,
        "old_amount": old_part,
        "new_amount": new_part,
        "total": round(old_part + new_part, 2),
    }


def cancellation_amount(monthly: float, cancel_on: date) -> dict[str, float | int]:
    """Charge the monthly price from the 1st through the cancellation date."""
    days = _month_days(cancel_on)
    used = min(days, max(0, cancel_on.day))
    amount = round((monthly * used) / days, 2)
    return {
        "days_in_month": days,
        "used_days": used,
        "total": amount,
    }


def _money(value: float | int | str) -> str:
    return f"{float(value):.2f}"


def format_split_billing_note(
    result: dict[str, float | int],
    *,
    kind: str,
    currency: str = "TL",
) -> str:
    days = int(result["days_in_month"])
    old_days = int(result["old_days"])
    new_days = int(result["new_days"])
    change = "Upgrade" if kind == "upgrade" else "Downgrade"
    return (
        f"{change}: bu ay {days} gün. "
        f"Eski hız ayın ilk {old_days} günü için {_money(result['old_amount'])} {currency}. "
        f"Yeni hız ayın kalan {new_days} günü için {_money(result['new_amount'])} {currency}. "
        f"Bu ayın faturalama toplamı {_money(result['total'])} {currency}."
    )


def format_cancel_billing_note(
    result: dict[str, float | int],
    *,
    currency: str = "TL",
) -> str:
    days = int(result["days_in_month"])
    used = int(result["used_days"])
    left = max(0, days - used)
    return (
        f"İptal: bu ay {days} gün. "
        f"İptal gününe kadar {used} gün kullanıldı. "
        f"Ayın kalan {left} günü faturalanmaz. "
        f"Bu ayın faturalama toplamı {_money(result['total'])} {currency}. "
        f"Ceza ve donanım ayrı kalır."
    )


def billing_summary_for_sale(sale) -> str | None:
    kind = (getattr(sale, "commercial_change_type", None) or "").strip()
    currency = getattr(sale, "para_birimi", None) or "TL"
    change_date = getattr(sale, "commercial_change_date", None) or getattr(sale, "faturalama_tarihi", None)
    if kind in {"upgrade", "downgrade"} and getattr(sale, "previous_fiyat", None) is not None and change_date:
        result = split_month_amount(
            float(sale.previous_fiyat),
            float(getattr(sale, "fiyat", None) or 0),
            change_date,
        )
        if getattr(sale, "prorated_amount", None) is not None or getattr(sale, "billing_proration_note", None):
            return format_split_billing_note(result, kind=kind, currency=currency)
    if kind == "iptal" and change_date and getattr(sale, "prorated_amount", None) is not None:
        result = cancellation_amount(float(getattr(sale, "fiyat", None) or 0), change_date)
        return format_cancel_billing_note(result, currency=currency)
    note = (getattr(sale, "billing_proration_note", None) or "").strip()
    return note or None
