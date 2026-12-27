"""Look up BlindPilot's own interface text in the active language."""

from collections.abc import Mapping
from typing import Final

from localization_it import ITALIAN

DEFAULT_LANGUAGE: Final = "en"
CATALOGS: dict[str, Mapping[str, str]] = {"it": ITALIAN}
_catalog: Mapping[str, str] = {}


def configure_language(system_language: str, override: str = "") -> str:
    """Select a catalog at startup and return the effective language code."""
    global _catalog
    requested = (override.strip() or system_language).lower().replace("-", "_")
    parts = requested.split("_", 1)
    language = requested if requested in CATALOGS else parts[0]
    _catalog = CATALOGS.get(language, {})
    return language if language in CATALOGS else DEFAULT_LANGUAGE


def tr(message: str, /, **fields: object) -> str:
    """Translate a UI message and interpolate any named fields."""
    translated = _catalog.get(message, message)
    return translated.format(**fields) if fields else translated


def menu_label(label: str) -> str:
    """Translate a menu label while keeping its explicit shortcut."""
    message, separator, shortcut = label.partition("\t")
    return tr(message) + separator + shortcut
