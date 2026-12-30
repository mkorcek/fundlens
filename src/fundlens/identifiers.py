"""Recognise CUSIPs and ISINs by their form and check digit."""

from __future__ import annotations

import re

ISIN_FORM = re.compile(r"[A-Z]{2}[0-9A-Z]{9}[0-9]")


def is_cusip(text: str) -> bool:
    """Nine characters whose last one is the right CUSIP check digit."""
    if not re.fullmatch(r"[0-9A-Z]{8}[0-9]", text):
        return False
    total = 0
    for i, char in enumerate(text[:8]):
        value = int(char, 36) * (2 if i % 2 else 1)  # base 36: 0-9, then A = 10 ... Z = 35
        total += value // 10 + value % 10
    return (10 - total % 10) % 10 == int(text[8])


def is_isin(text: str) -> bool:
    """A country code, nine characters and the right check digit (Luhn, letters as numbers)."""
    if not ISIN_FORM.fullmatch(text):
        return False
    digits = "".join(str(int(char, 36)) for char in text)
    total = 0
    for i, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if i % 2 else 1)
        total += value // 10 + value % 10
    return total % 10 == 0
