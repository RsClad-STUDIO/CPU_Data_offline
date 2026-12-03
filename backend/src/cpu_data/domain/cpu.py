"""Typed CPU record used between source adapters and persistence."""
from dataclasses import asdict, dataclass
from collections.abc import Mapping
from typing import Any

from .missing_values import normalize_optional_text

PROCESSOR_TYPES = frozenset({'cpu', 'soc', 'apu', 'accelerator', 'unknown'})


@dataclass(frozen=True, slots=True)
class CPURecord:
    name: str
    brand: str | None = None
    family: str | None = None
    cores: str | None = None
    threads: str | None = None
    base_clock: str | None = None
    boost_clock: str | None = None
    tdp: str | None = None
    socket: str | None = None
    process: str | None = None
    memory_support: str | None = None
    igpu: str | None = None
    passmark_score: int | None = None
    source_url: str | None = None
    # None means the source did not specify a product type.
    processor_type: str | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("CPU name must be a non-empty string")
        optional_text_fields = (
            "brand", "family", "cores", "threads", "base_clock", "boost_clock",
            "tdp", "socket", "process", "memory_support", "igpu", "source_url",
        )
        for field in optional_text_fields:
            try:
                normalized_value = normalize_optional_text(getattr(self, field))
            except TypeError as error:
                raise ValueError(f"{field} must be a string or None") from error
            object.__setattr__(self, field, normalized_value)
        if self.processor_type is not None:
            if not isinstance(self.processor_type, str):
                raise ValueError('Processor type must be a string or None')
            normalized_type = self.processor_type.strip().casefold()
            if normalized_type not in PROCESSOR_TYPES:
                raise ValueError('Unsupported processor type: ' + normalized_type)
            object.__setattr__(self, 'processor_type', normalized_type)
        if self.passmark_score is not None:
            if isinstance(self.passmark_score, bool) or not isinstance(self.passmark_score, int):
                raise ValueError("PassMark score must be an integer or None")
            if self.passmark_score < 0:
                raise ValueError("PassMark score must not be negative")
            if self.passmark_score > 9_223_372_036_854_775_807:
                raise ValueError(
                    "PassMark score exceeds the SQLite INTEGER maximum "
                    "(9223372036854775807)"
                )

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "CPURecord":
        name = values.get("name")
        if not isinstance(name, str):
            raise ValueError("CPU name must be a string")
        score = values.get("passmark_score")
        if score is not None:
            if isinstance(score, bool):
                raise ValueError("PassMark score must be an integer or None")
            try:
                converted_score = int(score)
                if not isinstance(score, str) and score != converted_score:
                    raise ValueError("PassMark score must be an integer or None")
                score = converted_score
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("PassMark score must be an integer or None") from error

        string_fields = (
            "brand", "family", "cores", "threads", "base_clock", "boost_clock",
            "tdp", "socket", "process", "memory_support", "igpu", "source_url",
        )
        normalized = {
            field: (
                normalize_optional_text(str(values[field]))
                if values.get(field) is not None else None
            )
            for field in string_fields
        }
        return cls(
            name=name.strip(),
            passmark_score=score,
            processor_type=values.get("processor_type"),
            **normalized,
        )

    def to_mapping(self) -> dict[str, Any]:
        return asdict(self)
