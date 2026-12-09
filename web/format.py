"""JSON numbers and language for page payloads. One helper, so a NaN never becomes a number on
one page and a null on another."""
from __future__ import annotations

import math

from core.lang import clamp


def language(lang: str | None) -> str:
    return clamp(lang)


def number(value) -> float | None:
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None
