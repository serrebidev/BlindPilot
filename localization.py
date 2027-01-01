"""Look up BlindPilot's own interface text in the active language."""

from collections.abc import Mapping
from typing import Final

from localization_it import ITALIAN
from localization_pl import POLISH

DEFAULT_LANGUAGE: Final = "en"
CATALOGS: dict[str, Mapping[str, str]] = {"it": ITALIAN, "pl": POLISH}
_catalog: Mapping[str, str] = {}
# Keys the person chose, by command name; `shortcuts` fills this in.
chosen_keys: Mapping[str, str] = {}
# Shown menu text to the English label it came from, with its own key.
menu_sources: dict[str, str] = {}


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


def command_name(message: str) -> str:
    """The English menu text a command is known by: no access key."""
    return message.replace("&", "")


def menu_label(label: str) -> str:
    """Translate a menu label, with the command's own key or the chosen one."""
    message, _separator, shortcut = label.partition("\t")
    shown = tr(message)
    menu_sources[shown] = label
    shortcut = chosen_keys.get(command_name(message), shortcut)
    return f"{shown}\t{shortcut}" if shortcut else shown
