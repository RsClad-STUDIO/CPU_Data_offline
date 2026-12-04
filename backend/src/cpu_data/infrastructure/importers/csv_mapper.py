"""Map CSV columns to CPU records and classify rows without database access."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...domain.cpu import CPURecord
from ...domain.identity import normalize_cpu_name
from .csv_reader import CSVDocument, read_csv


class CSVMappingError(ValueError):
    """CSV headers cannot be mapped unambiguously to CPU fields."""


# Reserved cell value for explicitly clearing an existing field. Blank/NA/null
# cells continue to mean "not supplied".
CSV_CLEAR_MARKER = "__CLEAR__"
# Prefix the reserved marker with one backslash to import it as literal text.
CSV_CLEAR_ESCAPE = "\\__CLEAR__"


@dataclass(frozen=True, slots=True)
class CSVPreviewRow:
    row_number: int
    status: str
    record: CPURecord | None
    unknown_fields: Mapping[str, str | None]
    errors: tuple[str, ...] = ()
    clear_fields: tuple[str, ...] = ()
    expected_existing_sha256: str | None = None
    matched_by: str | None = None
    source_alias: str | None = None


@dataclass(frozen=True, slots=True)
class CSVPreview:
    headers: tuple[str, ...]
    rows: tuple[CSVPreviewRow, ...]
    unknown_columns: tuple[str, ...]
    encoding: str
    delimiter: str
    sha256: str
    source_name: str | None = None
    retrieved_at: str | None = None
    profile: str | None = None

    @property
    def counts(self) -> dict[str, int]:
        values = Counter(row.status for row in self.rows)
        return {
            "new": values["new"],
            "update": values["update"],
            "ambiguous": values["ambiguous"],
            "error": values["error"],
        }


_FIELD_ALIASES = {
    "name": (
        "name", "cpu", "cpu name", "cpu model", "processor",
        "processor name", "model", "cpu名", "cpu名称", "製品名",
    ),
    "brand": ("brand", "manufacturer", "vendor", "maker", "メーカー", "製造元"),
    "family": ("family", "family name", "codename", "code name", "開発コード"),
    "cores": ("cores", "core count", "total cores", "コア数"),
    "threads": ("threads", "thread count", "logical processors", "スレッド数"),
    "base_clock": ("base clock", "base frequency", "base frequency clock", "ベースクロック"),
    "boost_clock": ("boost clock", "max boost", "maximum frequency", "最大ブーストクロック"),
    "tdp": ("tdp", "tdp (w)", "thermal design power", "消費電力"),
    "socket": ("socket", "socket type", "ソケット"),
    "process": ("process", "process node", "lithography", "製造プロセス"),
    "memory_support": ("memory support", "memory type", "対応メモリ"),
    "igpu": ("igpu", "integrated graphics", "integrated gpu", "内蔵gpu", "内蔵グラフィックス"),
    # CPU Mark and Thread Mark are distinct PassMark benchmark metrics.
    "passmark_score": ("passmark score", "passmark cpu mark", "cpu mark"),
    "number_of_sockets": ("number of sockets", "num sockets", "sockets"),
    "price": ("price",),
    "cpu_value": ("cpu value",),
    "thread_mark": ("thread mark",),
    "thread_value": ("thread value",),
    "power_perf": ("power perf", "power performance"),
    "test_date": ("test date",),
    "category": ("category",),
    "source_url": ("source url", "detail url", "url", "source"),
    "processor_type": ("processor type", "product type", "種別", "製品種別"),
}
_VALID_FIELDS = frozenset(CPURecord.__dataclass_fields__)


def _header_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"[^\w]+", "", normalized, flags=re.UNICODE)


_ALIAS_TO_FIELD = {
    **{
        _header_key(alias): field
        for field, aliases in _FIELD_ALIASES.items()
        for alias in aliases
    },
    # Canonical dataclass field names are also valid CSV headers. In
    # particular, preserve underscores in snake_case headers such as
    # base_clock, processor_type, memory_support, and source_record_id.
    **{_header_key(field): field for field in _VALID_FIELDS},
}


def _resolve_columns(
    headers: tuple[str, ...],
    column_mapping: Mapping[str, str] | None,
) -> tuple[dict[str, str], tuple[str, ...]]:
    explicit = dict(column_mapping or {})
    unknown_headers = set(explicit) - set(headers)
    if unknown_headers:
        raise CSVMappingError(
            "Explicit mapping references missing CSV columns: "
            + ", ".join(sorted(unknown_headers))
        )

    resolved: dict[str, str] = {}
    for header in headers:
        target = explicit.get(header)
        if target is None:
            target = _ALIAS_TO_FIELD.get(_header_key(header))
        if target is None:
            continue
        if target not in _VALID_FIELDS:
            raise CSVMappingError(f"Unsupported CPU field in mapping: {target}")
        if target in resolved.values():
            previous = next(key for key, value in resolved.items() if value == target)
            raise CSVMappingError(
                f"Multiple CSV columns map to '{target}': '{previous}' and '{header}'"
            )
        resolved[header] = target

    if "name" not in resolved.values():
        raise CSVMappingError(
            "A CPU name column is required; map one explicitly to 'name' if needed"
        )
    return resolved, tuple(header for header in headers if header not in resolved)


def _build_record(
    values: Mapping[str, str | None],
    resolved: Mapping[str, str],
) -> tuple[CPURecord, tuple[str, ...]]:
    mapped: dict[str, Any] = {
        target: values.get(header)
        for header, target in resolved.items()
    }
    clear_fields = tuple(sorted(
        target
        for header, target in resolved.items()
        if isinstance(values.get(header), str)
        and values[header].strip().casefold() == CSV_CLEAR_MARKER.casefold()
    ))
    if "name" in clear_fields:
        raise ValueError("CPU name cannot be explicitly cleared")
    if "processor_type" in clear_fields:
        raise ValueError("Processor type cannot be cleared; use unknown instead")

    # An escaped marker is data, not an instruction to clear the field.
    for header, target in resolved.items():
        value = values.get(header)
        if isinstance(value, str) and value.casefold() == CSV_CLEAR_ESCAPE.casefold():
            mapped[target] = CSV_CLEAR_MARKER

    # Keep the domain record's None representation; clear_fields separately
    # distinguishes an explicit clear from an ordinary blank (preserve).
    for field in clear_fields:
        mapped[field] = None

    for score_field, label in (("passmark_score", "CPU Mark"), ("thread_mark", "Thread Mark")):
        raw_score = mapped.get(score_field)
        if raw_score is not None:
            normalized_score = raw_score.strip()
            if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", normalized_score):
                raise ValueError(
                    f"{label} must be a non-negative whole number; "
                    "only valid comma-separated thousands groups are accepted"
                )
            mapped[score_field] = int(normalized_score.replace(",", ""))
    return CPURecord.from_mapping(mapped), clear_fields


def preview_csv(
    source: str | Path | bytes | bytearray,
    *,
    existing_records: Iterable[Mapping[str, Any]] = (),
    existing_aliases: Iterable[Mapping[str, Any]] = (),
    encoding: str | None = None,
    delimiter: str = ",",
    column_mapping: Mapping[str, str] | None = None,
    source_name: str | None = None,
    retrieved_at: str | None = None,
    profile: str | None = None,
) -> CSVPreview:
    """Create a deterministic import preview; never opens or writes a database.

    Existing records must be supplied by the caller. Matching is exact after
    the same NFKC/whitespace/case normalization used by the database unique key.
    Fuzzy matches are never inferred.
    """
    document: CSVDocument = read_csv(source, encoding=encoding, delimiter=delimiter)
    resolved, unknown_columns = _resolve_columns(document.headers, column_mapping)

    prepared: list[
        tuple[int, CPURecord | None, dict[str, str | None], tuple[str, ...], tuple[str, ...], str | None, str | None]
    ] = []
    imported_keys: Counter[str] = Counter()
    existing_by_key: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    alias_by_key: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    if source_name:
        for alias in existing_aliases:
            alias_name = alias.get('source_name')
            canonical = alias.get('canonical_record')
            if isinstance(alias_name, str) and isinstance(canonical, Mapping):
                alias_by_key[normalize_cpu_name(alias_name)].append(alias)

    for existing in existing_records:
        if isinstance(existing, Mapping):
            name = existing.get("name")
        else:
            try:
                name = existing["name"]
            except (KeyError, IndexError, TypeError):
                name = getattr(existing, "name", None)
        if isinstance(name, str) and name.strip():
            existing_by_key[normalize_cpu_name(name)].append(existing)

    for row in document.rows:
        unknown = {key: row.values[key] for key in unknown_columns}
        try:
            record, clear_fields = _build_record(row.values, resolved)
            original_name = record.name
            direct = existing_by_key.get(normalize_cpu_name(original_name), [])
            alias_matches = alias_by_key.get(normalize_cpu_name(original_name), []) if source_name else []
            matched_by = None
            if not direct and len(alias_matches) > 1:
                raise ValueError("Multiple source aliases match this name in the selected source namespace")
            if not direct and len(alias_matches) == 1:
                canonical = alias_matches[0]['canonical_record']
                record_values = {
                    **dict(canonical), **record.to_mapping(), 'name': canonical['name']
                }
                if record_values.get("processor_type") is None:
                    record_values["processor_type"] = canonical.get("processor_type")
                # Non-PassMark sources may refresh descriptive fields but must
                # not replace the canonical PassMark CPU Mark.
                if source_name != "passmark" and canonical.get("passmark_score") is not None:
                    record_values["passmark_score"] = canonical["passmark_score"]
                record = CPURecord.from_mapping(record_values)
                matched_by = 'source_alias'
            imported_keys[normalize_cpu_name(record.name)] += 1
            prepared.append((
                row.row_number, record, unknown, (), clear_fields,
                matched_by, original_name if matched_by else None,
            ))
        except (TypeError, ValueError) as error:
            prepared.append((row.row_number, None, unknown, (str(error),), (), None, None))

    preview_rows: list[CSVPreviewRow] = []
    for row_number, record, unknown, errors, clear_fields, matched_by, source_alias in prepared:
        if record is None:
            status = "error"
        else:
            key = normalize_cpu_name(record.name)
            if imported_keys[key] > 1:
                status = "ambiguous"
                errors = ("Duplicate normalized CPU name in the CSV input",)
            elif source_alias and len(alias_by_key.get(normalize_cpu_name(source_alias), [])) > 1:
                status = "ambiguous"
                errors = ("Multiple source aliases resolve to different canonical CPUs",)
            elif len(existing_by_key[key]) > 1:
                status = "ambiguous"
                errors = ("Multiple existing records have the same normalized CPU name",)
            elif len(existing_by_key[key]) == 1:
                status = "update"
            else:
                status = "new"
            if record.processor_type is None:
                processor_type = "unknown"
                if status == "update":
                    existing = existing_by_key[key][0]
                    try:
                        processor_type = existing["processor_type"] or "unknown"
                    except (KeyError, IndexError, TypeError):
                        processor_type = "unknown"
                record = CPURecord.from_mapping({
                    **record.to_mapping(), "processor_type": processor_type
                })
        preview_rows.append(CSVPreviewRow(
            row_number=row_number,
            status=status,
            record=record,
            unknown_fields=unknown,
            errors=errors,
            clear_fields=clear_fields,
            matched_by=matched_by,
            source_alias=source_alias,
        ))

    return CSVPreview(
        headers=document.headers,
        rows=tuple(preview_rows),
        unknown_columns=unknown_columns,
        encoding=document.encoding,
        delimiter=document.delimiter,
        sha256=document.sha256,
        source_name=source_name,
        retrieved_at=retrieved_at,
        profile=profile,
    )
