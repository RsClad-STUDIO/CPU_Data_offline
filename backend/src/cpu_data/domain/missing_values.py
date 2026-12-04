"""Canonical representation of unavailable optional CPU attribute values."""
from __future__ import annotations

_MISSING_TEXT_VALUES = frozenset({
    "",
    "unknown",
    "n/a",
    "na",
    "none",
    "null",
    "-",
    "—",
    "not specified",
})


def normalize_optional_text(value: object) -> str | None:
    """Return None for missing-value sentinels; otherwise return trimmed text.

    This helper is only for optional descriptive fields. Required identity
    fields and enumerated values such as processor_type must be handled
    separately.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Optional CPU text fields must be strings or None")
    normalized = value.strip()
    if normalized.casefold() in _MISSING_TEXT_VALUES:
        return None
    return normalized
