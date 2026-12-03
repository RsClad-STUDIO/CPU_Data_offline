"""Typed CPU record used between source adapters and persistence."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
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
    number_of_sockets: str | None = None
    price: str | None = None
    cpu_value: str | None = None
    thread_mark: int | None = None
    thread_value: str | None = None
    power_perf: str | None = None
    test_date: str | None = None
    category: str | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("CPU name must be a non-empty string")
        optional_text_fields = (
            "brand", "family", "cores", "threads", "base_clock", "boost_clock",
            "tdp", "socket", "process", "memory_support", "igpu", "source_url",
            "number_of_sockets", "price", "cpu_value", "thread_value",
            "power_perf", "test_date", "category",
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
        for field, label in (("passmark_score", "CPU Mark"), ("thread_mark", "Thread Mark")):
            value = getattr(self, field)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError(f"{label} must be an integer or None")
                if value < 0:
                    raise ValueError(f"{label} must not be negative")
                if value > 9_223_372_036_854_775_807:
                    raise ValueError(f"{label} exceeds the SQLite INTEGER maximum")

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "CPURecord":
        name = values.get("name")
        if not isinstance(name, str):
            raise TypeError("CPU name must be a string")
        scores: dict[str, int | None] = {}
        for field, label in (("passmark_score", "CPU Mark"), ("thread_mark", "Thread Mark")):
            score = values.get(field)
            if score is not None:
                if isinstance(score, bool):
                    raise ValueError(f"{label} must be an integer or None")
                if isinstance(score, float):
                    if not score.is_integer():
                        raise ValueError(f"{label} must be an integer or None")
                    score = int(score)
                else:
                    try:
                        normalized_score = str(score).replace(",", "").strip()
                        converted = int(normalized_score)
                        if normalized_score != str(converted):
                            raise ValueError(f"{label} must be an integer or None")
                        score = converted
                    except (TypeError, ValueError, OverflowError) as error:
                        raise ValueError(f"{label} must be an integer or None") from error
            scores[field] = score
        string_fields = (
            "brand", "family", "cores", "threads", "base_clock", "boost_clock",
            "tdp", "socket", "process", "memory_support", "igpu", "source_url",
            "number_of_sockets", "price", "cpu_value", "thread_value",
            "power_perf", "test_date", "category",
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
            processor_type=values.get("processor_type"),
            **scores,
            **normalized,
        )

    def to_mapping(self) -> dict[str, Any]:
        return asdict(self)
