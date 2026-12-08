"""About models rows, prices, and Codex's per-model effort levels."""

from __future__ import annotations

import pytest

import blindpilot_app as app
from agent_backends import BACKEND_CLAUDE, BACKEND_CODEX, _codex_catalog
from api_credits import model_price_line


def test_about_rows_name_version_purpose_and_now():
    options = app.ModelOptions(
        ["opus", "haiku"],
        ["low", "high"],
        current_model="Opus 5.5",
        labels={"opus": "Opus 5.5", "haiku": "Haiku 4.5"},
    )
    rows = dict(app.about_model_rows(BACKEND_CLAUDE, options))
    assert rows["opus"].startswith("opus: Opus 5.5 (now). For the hardest")
    assert "Effort: low, high." in rows["haiku"]
    # Older Claude versions are offered even though the probe lists aliases.
    assert "claude-opus-4-1" in rows
    assert "Four" not in rows["claude-opus-4-1"]


def test_about_rows_price_only_on_api_credits():
    options = app.ModelOptions(["opus"], ["high"], labels={"opus": "Opus 5.5"})
    off = dict(app.about_model_rows(BACKEND_CLAUDE, options))
    on = dict(app.about_model_rows(BACKEND_CLAUDE, options, api_credits_on=True))
    assert "API price" not in off["opus"]
    assert "API price: $4 input, $20 output per million tokens." in on["opus"]


def test_about_rows_use_per_model_efforts_when_reported():
    options = app.ModelOptions(
        ["gpt-a", "gpt-b"],
        ["low", "high", "max"],
        model_efforts={"gpt-a": ["low"], "gpt-b": ["high", "max"]},
    )
    rows = dict(app.about_model_rows(BACKEND_CODEX, options))
    assert rows["gpt-a"].endswith("Effort: low.")
    assert rows["gpt-b"].endswith("Effort: high, max.")


def test_model_price_line_matches_ids_and_alias_labels():
    assert model_price_line("claude", "opus", "Opus 5.5") == (
        "$4 input, $20 output per million tokens"
    )
    assert model_price_line("codex", "gpt-5.5") == "$5 input, $30 output per million tokens"
    assert model_price_line("claude", "mystery-9") == ""
    assert model_price_line("other", "opus") == ""


def test_codex_catalog_keeps_each_models_efforts():
    payload = {
        "models": [
            {
                "slug": "gpt-a",
                "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
            },
            {
                "slug": "gpt-b",
                "supported_reasoning_levels": [{"effort": "max"}],
            },
            {
                "slug": "hidden-one",
                "visibility": "hide",
                "supported_reasoning_levels": [{"effort": "ultra"}],
            },
        ]
    }
    models, efforts, per_model = _codex_catalog(payload)
    assert models == ["gpt-a", "gpt-b"]
    assert efforts == ["low", "high", "max"]
    assert per_model == {"gpt-a": ["low", "high"], "gpt-b": ["max"]}


def test_model_dialog_marks_current_and_filters_effort(wx_app):
    wx = pytest.importorskip("wx")
    frame = wx.Frame(None)
    try:
        options = app.ModelOptions(
            ["gpt-a", "gpt-b"],
            ["low", "high", "max"],
            current_model="gpt-a",
            model_efforts={"gpt-a": ["low"], "gpt-b": ["high", "max"]},
        )
        dlg = app.ModelDialog(
            frame, options, "", "", "Codex", tab_name="Proj", backend_id=BACKEND_CODEX
        )
        try:
            assert dlg.model_box.GetName() == "Model for Proj"
            assert "gpt-a (now)" in dlg.model_box.GetStrings()
            assert dlg.effort_box.GetStrings() == [
                dlg._effort_keep,
                "low",
            ]
            dlg.model_box.SetStringSelection("gpt-b")
            dlg._apply_model_efforts()
            assert dlg.effort_box.GetStrings() == [dlg._effort_keep, "high", "max"]
            assert dlg.selection() == ("gpt-b", "")
            dlg.model_box.SetStringSelection("gpt-a (now)")
            assert dlg.selection() == ("gpt-a", "")
        finally:
            dlg.Destroy()
    finally:
        frame.Destroy()
