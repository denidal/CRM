"""Match pool addresses to BTK IP blocks and decide açık/kapalı windows."""

from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Any


def _parse_pool_target(raw: str | None):
    text = (raw or "").strip()
    if not text:
        return None
    try:
        if "/" in text:
            return ipaddress.ip_network(text, strict=False)
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _parse_bound(raw: str | None):
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def block_covers_address(pool_address: str | None, ip_start: str | None, ip_end: str | None) -> bool:
    target = _parse_pool_target(pool_address)
    start = _parse_bound(ip_start)
    end = _parse_bound(ip_end) or start
    if target is None or start is None or end is None:
        return False
    if start.version != end.version:
        return False
    low, high = (start, end) if int(start) <= int(end) else (end, start)
    if isinstance(target, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return target.version == low.version and int(low) <= int(target) <= int(high)
    if target.version != low.version:
        return False
    return int(target.network_address) <= int(high) and int(target.broadcast_address) >= int(low)


def block_is_active(
    start: datetime | None,
    end: datetime | None,
    now: datetime | None = None,
) -> bool:
    current = now or datetime.now()
    if start and current < start:
        return False
    if end and current > end:
        return False
    return True


def covering_blocks(pool_address: str | None, blocks: list[Any]) -> list[Any]:
    matched = []
    for block in blocks:
        start = getattr(block, "ip_start", None) if not isinstance(block, dict) else block.get("ip_start")
        end = getattr(block, "ip_end", None) if not isinstance(block, dict) else block.get("ip_end")
        if block_covers_address(pool_address, start, end):
            matched.append(block)
    return matched


def address_window_open(pool_address: str | None, blocks: list[Any], now: datetime | None = None) -> bool | None:
    """True/False when a BTK block covers the address; None when no block applies."""
    matched = covering_blocks(pool_address, blocks)
    if not matched:
        return None
    current = now or datetime.now()
    for block in matched:
        start = getattr(block, "allocation_start_date", None) if not isinstance(block, dict) else block.get("allocation_start_date")
        end = getattr(block, "allocation_end_date", None) if not isinstance(block, dict) else block.get("allocation_end_date")
        if block_is_active(start, end, current):
            return True
    return False
