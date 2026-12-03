"""JSON-backed, extensible UI localization with Japanese fallback."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


LOCALE_DIR = Path(__file__).resolve().parent.parent / "locales"
_LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


class LocalizationError(ValueError):
    """Raised when a locale file is missing or invalid."""
def available_languages(locale_dir: str | Path | None = None) -> tuple[str, ...]:
    directory = Path(locale_dir) if locale_dir is not None else LOCALE_DIR
    if not directory.is_dir():
        return ()
    return tuple(sorted(p.stem for p in directory.glob("*.json") if _LANGUAGE_RE.fullmatch(p.stem)))
def _validate(value: dict[str, Any], filename: str, prefix: str = "") -> None:
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            raise LocalizationError(f"空または不正な翻訳キーがあります: {filename}")
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            _validate(item, filename, full)
        elif not isinstance(item, str):
            raise LocalizationError(f"翻訳値は文字列である必要があります: {filename}: {full}")
def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise LocalizationError(f"言語ファイルが見つかりません: {path.name}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LocalizationError(f"言語ファイルを読み込めません: {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise LocalizationError(f"言語ファイルのルートはJSONオブジェクトである必要があります: {path.name}")
    _validate(value, path.name)
    return value
def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        result[key] = _merge(result[key], value) if isinstance(value, dict) and isinstance(result.get(key), dict) else value
    return result
class Translator:
    def __init__(self, language: str, translations: dict[str, Any]):
        self.language = language
        self._translations = translations
    def gettext(self, key: str, **values: Any) -> str:
        value: Any = self._translations
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return key
            value = value[part]
        if not isinstance(value, str):
            return key
        try:
            return value.format(**values) if values else value
        except (KeyError, IndexError, ValueError) as exc:
            raise LocalizationError(f"翻訳文字列の書式が不正です: {key}: {exc}") from exc
def load_translations(language: str = "ja", locale_dir: str | Path | None = None) -> Translator:
    if not isinstance(language, str) or not _LANGUAGE_RE.fullmatch(language):
        raise LocalizationError(f"言語コードが不正です: {language!r}")
    directory = Path(locale_dir) if locale_dir is not None else LOCALE_DIR
    ja = _read(directory / "ja.json")
    merged = ja if language == "ja" else _merge(ja, _read(directory / f"{language}.json"))
    return Translator(language, merged)
