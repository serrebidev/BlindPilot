from collections import Counter
from string import Formatter

import pytest

import localization
from localization_it import ITALIAN
from localization_pl import POLISH


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(localization, "_catalog", {})
    monkeypatch.setitem(
        localization.CATALOGS,
        "xx",
        {"Ready": "Test ready", "Open {file}": "{file} open", "&File": "Test &file"},
    )


def test_uses_system_language_for_a_regional_locale(catalog):
    assert localization.configure_language("xx_XX") == "xx"
    assert localization.tr("Ready") == "Test ready"
    assert localization.tr("Missing message") == "Missing message"


def test_can_override_the_system_language_and_fall_back(catalog):
    assert localization.configure_language("en_US", " XX-XX ") == "xx"
    assert localization.configure_language("xx_XX", "en") == "en"
    assert localization.tr("Ready") == "Ready"
    assert localization.configure_language("zz_ZZ") == "en"


def test_formats_named_fields_and_preserves_menu_shortcuts(catalog):
    localization.configure_language("xx")
    assert localization.tr("Open {file}", file="example.txt") == "example.txt open"
    assert localization.menu_label("&File\tCtrl+F") == "Test &file\tCtrl+F"


@pytest.mark.parametrize("translations", [ITALIAN, POLISH], ids=["it", "pl"])
def test_catalog_preserves_named_fields(translations):
    formatter = Formatter()
    for source, translation in translations.items():
        if "{" in source:
            expected = Counter(part[1:] for part in formatter.parse(source) if part[1])
            actual = Counter(part[1:] for part in formatter.parse(translation) if part[1])
            assert actual == expected, source


def test_italian_is_available_for_the_system_locale(monkeypatch):
    monkeypatch.setattr(localization, "_catalog", {})
    assert localization.configure_language("it_IT") == "it"
    assert localization.tr("Ready") == "Pronto"


def test_polish_is_available_for_the_system_locale(monkeypatch):
    monkeypatch.setattr(localization, "_catalog", {})
    assert localization.configure_language("pl_PL") == "pl"
    assert localization.tr("Ready") == "Gotowe"
    assert localization.menu_label("Ne&xt Topic\tF8") == "&Następny temat\tF8"
