"""Compare catalog capacities such as Mbps, CIDR blocks, and rack units."""

from __future__ import annotations

import re


def capacity_rank(label: str | None) -> float | None:
    text = (label or "").strip()
    if not text:
        return None
    cidr = re.search(r"/(\d+)", text)
    if cidr:
        return float(32 - int(cidr.group(1)))
    rack = re.search(r"(\d+)\s*U\b", text, re.IGNORECASE)
    if rack:
        return float(rack.group(1))
    numbers = re.findall(r"\d+(?:[.,]\d+)?", text.replace(",", "."))
    if not numbers:
        return None
    return float(numbers[0])


def filter_capacity_options(
    options: list[dict],
    current_label: str | None,
    *,
    direction: str,
) -> list[dict]:
    current = capacity_rank(current_label)
    ranked = []
    for option in options:
        rank = capacity_rank(str(option.get("label") or ""))
        ranked.append((rank if rank is not None else float("-inf"), option))
    ranked.sort(key=lambda item: item[0])
    filtered = []
    for rank, option in ranked:
        if current is None or rank == float("-inf"):
            filtered.append(option)
            continue
        if direction == "upgrade" and rank > current:
            filtered.append(option)
        elif direction == "downgrade" and rank < current:
            filtered.append(option)
    return filtered
