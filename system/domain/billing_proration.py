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
