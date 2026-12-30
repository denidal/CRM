"""Luhn circuit / hat numbers for services."""

from __future__ import annotations


def luhn_check_digit(body: str) -> str:
    digits = [int(ch) for ch in body if ch.isdigit()]
    if not digits:
        raise ValueError("Devre numarası gövdesi boş olamaz.")
    total = 0
    reverse = digits[::-1]
    for index, digit in enumerate(reverse):
        if index % 2 == 0:
            doubled = digit * 2
            total += doubled - 9 if doubled > 9 else doubled
        else:
            total += digit
    return str((10 - (total % 10)) % 10)


def luhn_is_valid(value: str | None) -> bool:
    raw = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(raw) < 2:
        return False
    return luhn_check_digit(raw[:-1]) == raw[-1]


def make_circuit_number(sequence: int) -> str:
    if sequence < 1:
        raise ValueError("Devre sıra numarası 1 veya daha büyük olmalıdır.")
    body = f"{int(sequence):09d}"
    return f"{body}{luhn_check_digit(body)}"


def next_circuit_number(existing: set[str]) -> str:
    used = {"".join(ch for ch in str(item) if ch.isdigit()) for item in existing if item}
    sequence = 1
    while True:
        candidate = make_circuit_number(sequence)
        if candidate not in used:
            return candidate
        sequence += 1
        if sequence > 999_999_999:
            raise ValueError("Kullanılabilir devre numarası kalmadı.")


def assert_circuit_number(value: str | None) -> str:
    raw = "".join(ch for ch in str(value or "") if ch.isdigit())
    if not luhn_is_valid(raw):
        raise ValueError("Devre numarası Luhn kontrolünden geçmelidir.")
    return raw
