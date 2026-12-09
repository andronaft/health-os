"""The three languages the product speaks. One list, so a fourth language is not added in one
screen and missed on another."""
from __future__ import annotations

LANGUAGES = ("en", "uk", "es")


def clamp(lang: str | None) -> str:
    return lang if lang in LANGUAGES else "en"
