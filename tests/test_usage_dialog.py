"""Usage Limits and Spending: every backend's limits and API spending in one list."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import api_credits
import usage_dialog

wx = pytest.importorskip("wx")


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setattr(api_credits, "app_data_dir", lambda: tmp_path)


def _backends(monkeypatch, usage_lines, cli="cli"):
    monkeypatch.setattr(
        usage_dialog,
        "backends",
        SimpleNamespace(
            BACKEND_IDS=("claude", "codex", "muse"),
            backend_label=str.title,
            find_backend_cli=lambda _backend: cli,
            backend_usage_lines=usage_lines,
        ),
    )


def test_a_backend_that_fails_or_is_not_installed(monkeypatch):
    _backends(monkeypatch, lambda *_args: ["Weekly: 40% used"])
    assert usage_dialog.backend_lines("codex") == ["Codex: Weekly: 40% used"]

    def broken(*_args):
        raise OSError("gone")

    _backends(monkeypatch, broken)
    assert usage_dialog.backend_lines("codex") == ["Codex: could not be read: gone"]
    _backends(monkeypatch, broken, cli=None)
    assert usage_dialog.backend_lines("codex") is None


def test_spending_is_listed_only_where_there_is_some():
    assert usage_dialog.spending_lines() == []
    api_credits.set_balance(5.0, "codex")
    api_credits.add(1.25, "codex")
    spent, left = usage_dialog.spending_lines()
    assert spent.startswith("OpenAI API credits: $1.25 spent since the total was last reset")
    assert left.startswith("OpenAI API credits: about $3.75 left of the $5.00 set on")


def test_rows_join_the_end_and_an_old_reading_is_dropped(frame, monkeypatch):
    _backends(monkeypatch, lambda *_args: [])
    monkeypatch.setattr(usage_dialog.UsageDialog, "_read", lambda *_args: None)
    said: list[str] = []
    dialog = usage_dialog.UsageDialog(frame, said.append, lambda _text: True)
    try:
        dialog._add(1, "claude", ["Claude: one", "Claude: two"])
        dialog.list.SetSelection(1)
        dialog._add(0, "codex", ["Codex: from before the refresh"])
        dialog._add(1, "muse", [])
        dialog._add(1, "codex", ["Codex: three"])
        assert list(dialog.list.GetStrings()) == [
            "Claude: one",
            "Claude: two",
            "Codex: three",
            "No usage limits reported: Muse",
        ]
        assert dialog.list.GetSelection() == 1
        assert said[-1].startswith("4 lines, read at ")
    finally:
        dialog.Destroy()
