"""No two items in one menu share an Alt letter.

With a duplicate, pressing the letter in an open menu only moves between the
items that share it, and Enter is needed to run one. Linda on Linux read
Options with four items on S (Speak activity aloud, Play sound cues, Silent
until the response mode, System Speech) and two on N.
"""

from __future__ import annotations

import re

import pytest
import wx

import blindpilot_app
import localization


def _mnemonic(label: str) -> str | None:
    match = re.search(r"&([^&])", label.replace("&&", ""))
    return match.group(1).lower() if match else None


def _duplicates(menu: wx.Menu, path: str) -> list[str]:
    found: list[str] = []
    seen: dict[str, str] = {}
    for item in menu.GetMenuItems():
        if item.IsSeparator():
            continue
        label = item.GetItemLabel().split("\t")[0]
        letter = _mnemonic(label)
        name = item.GetItemLabelText()
        if letter is not None:
            if letter in seen:
                found.append(f"{path}: {seen[letter]!r} and {name!r} share {letter!r}")
            else:
                seen[letter] = name
        if item.GetSubMenu() is not None:
            found += _duplicates(item.GetSubMenu(), f"{path} > {name}")
    return found


@pytest.mark.parametrize("language", ["en", "it", "pl"])
def test_no_menu_repeats_a_mnemonic(monkeypatch, tmp_path, language):
    monkeypatch.setattr(localization, "_catalog", {})
    localization.configure_language(language)
    owns_app = wx.GetApp() is None
    app = wx.GetApp() or wx.App(False)
    saved: dict[str, object] = {"setup_complete": True, "app_mode": "agent"}
    monkeypatch.setattr(blindpilot_app, "_load_config", lambda: dict(saved))
    monkeypatch.setattr(blindpilot_app, "_save_config", lambda cfg: saved.update(cfg) or True)
    frame = blindpilot_app.MainFrame(initial_cwd=str(tmp_path))
    try:
        problems: list[str] = []
        for mode, backend in (
            ("agent", "claude"),
            ("agent", "codex"),
            ("agent", "museai"),
            ("chat", "claude"),
        ):
            frame._backend = backend
            frame._set_app_mode(mode, announce_change=False)
            frame._refresh_backend_items()
            bar = frame.GetMenuBar()
            for index in range(bar.GetMenuCount()):
                problems += _duplicates(bar.GetMenu(index), bar.GetMenuLabelText(index))
        assert problems == [], "\n".join(problems)
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()
        wx.Yield()
        if owns_app:
            app.Destroy()


def test_remote_hermes_fields_have_their_own_alt_letters(wx_app):
    """TLS and Test connection were both Alt+T; Use a Hermes and Username both Alt+U."""
    frame = wx.Frame(None)
    dlg = blindpilot_app.RemoteHermesDialog(frame)
    try:
        letters = [
            _mnemonic(child.GetLabel())
            for child in dlg.GetChildren()
            if isinstance(child, (wx.Button, wx.StaticText, wx.CheckBox))
            and _mnemonic(child.GetLabel())
        ]
        assert len(letters) == len(set(letters)), letters
    finally:
        dlg.Destroy()
        frame.Destroy()
