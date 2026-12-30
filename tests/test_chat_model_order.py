"""Chat's model picker is a list whose order is a persisted user choice."""

from __future__ import annotations

import pytest
import wx

from accessible_ai.models import Account
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui import chat_panel
from accessible_ai.ui.chat_panel import ChatPanel


def _app() -> wx.App:
    return wx.GetApp() or wx.App(False)


def _panel(frame: wx.Frame, db: Database, order: str) -> ChatPanel:
    credentials = CredentialStore()
    return ChatPanel(
        frame,
        db,
        credentials,
        ModelService(db, credentials),
        GenerationService(credentials),
        lambda _text: None,
        lambda _text: None,
        model_order=order,
    )


def test_model_cache_remembers_when_a_model_first_appeared(tmp_path):
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="Test", provider="openrouter", base_url="https://example")
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["older", "newer"])
    with db.connect() as conn:
        conn.execute(
            "UPDATE model_cache SET first_seen_at = CASE model_id "
            "WHEN 'older' THEN 10 ELSE 20 END WHERE account_id = ?",
            (account.id,),
        )

    assert db.get_cached_models(int(account.id), "newest") == ["newer", "older"]
    assert db.get_cached_models(int(account.id), "oldest") == ["older", "newer"]
    assert db.get_cached_models(int(account.id), "name_descending") == ["older", "newer"]


def test_model_service_orders_by_provider_publication_date_before_model_name(tmp_path):
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="Test", provider="openrouter", base_url="https://example")
    db.save_account(account)
    db.replace_model_cache(
        int(account.id),
        ["openai/gpt-5.6", "meta/muse-voice-transcribe-1.0", "openai/gpt-5.4"],
        {
            "openai/gpt-5.6": 100,
            "meta/muse-voice-transcribe-1.0": 300,
            "openai/gpt-5.4": 200,
        },
    )
    service = ModelService(db, CredentialStore())

    assert service.cached_models(account, "newest") == [
        "meta/muse-voice-transcribe-1.0",
        "openai/gpt-5.4",
        "openai/gpt-5.6",
    ]
    assert service.cached_models(account, "oldest") == [
        "openai/gpt-5.6",
        "openai/gpt-5.4",
        "meta/muse-voice-transcribe-1.0",
    ]


def test_chat_model_list_uses_the_chosen_order_and_keeps_the_selected_model(tmp_path):
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="Test", provider="openrouter", base_url="https://example")
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["older", "newer"])
    with db.connect() as conn:
        conn.execute(
            "UPDATE model_cache SET first_seen_at = CASE model_id "
            "WHEN 'older' THEN 10 ELSE 20 END WHERE account_id = ?",
            (account.id,),
        )
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db, "newest")
        assert isinstance(panel.model_combo, wx.Choice)
        assert [panel.model_combo.GetString(index) for index in range(2)] == ["newer", "older"]
        panel.model_combo.SetSelection(1)
        panel.set_model_order("oldest")
        assert [panel.model_combo.GetString(index) for index in range(2)] == ["older", "newer"]
        assert panel.model_combo.GetStringSelection() == "older"
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_tab_never_put_on_api_credits_can_open_the_model_list():
    """Heard with Linda: Model and Effort said it was reading the list, then nothing."""
    import blindpilot_app as app

    options = app.ModelOptions(models=["opus"], efforts=[])
    tab = type("Tab", (), {})()
    assert app.SessionPanel._offered_models(tab, app.BACKEND_CLAUDE, options).models == ["opus"]


def test_looking_at_accounts_keeps_the_model_picked_here(tmp_path):
    """Closing the Accounts window used to put the account's default model back."""
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(
        name="Test", provider="openrouter", base_url="https://example", default_model="one"
    )
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["one", "two", "three"])
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db, "name_ascending")
        assert panel.model_combo.GetStringSelection() == "one"
        panel.model_combo.SetStringSelection("two")
        panel.reload_accounts()
        assert panel.model_combo.GetStringSelection() == "two"

        account.default_model = "three"
        db.save_account(account)
        panel.reload_accounts()
        assert panel.model_combo.GetStringSelection() == "three"

        panel.current_conversation_id = 1
        account.default_model = "one"
        db.save_account(account)
        panel.reload_accounts()
        assert panel.model_combo.GetStringSelection() == "three"
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize("provider", ["chatgpt", "openai"])
def test_a_model_released_since_the_last_refresh_is_found_and_used(tmp_path, monkeypatch, provider):
    """The default was missing from the saved list, so the first model was used."""
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(
        name="Plan", provider=provider, base_url="https://example", default_model="gpt-6.3-astra"
    )
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["gpt-6-luna", "gpt-6-sol"])
    reads = []

    def refresh(service, asked):
        reads.append(asked.id)
        service.db.replace_model_cache(int(asked.id), ["gpt-6-luna", "gpt-6-sol", "gpt-6.3-astra"])

    class Now:
        """The background thread, run at once."""

        def __init__(self, target, daemon):
            self.start = target

    monkeypatch.setattr(ModelService, "refresh_models", refresh)
    monkeypatch.setattr(chat_panel.threading, "Thread", Now)
    monkeypatch.setattr(chat_panel.wx, "CallAfter", lambda call, *args: call(*args))
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db, "name_ascending")
        assert panel.model_combo.GetStringSelection() == "gpt-6.3-astra"
        panel.model_combo.SetStringSelection("gpt-6-sol")
        panel.reload_accounts()
        assert panel.model_combo.GetStringSelection() == "gpt-6-sol"
        assert reads == [account.id]
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_explicit_first_row_wins_over_pending_astra_refresh(tmp_path, monkeypatch):
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(
        name="Test", provider="openai", base_url="https://example", default_model="gpt-6.3-astra"
    )
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["gpt-6-luna", "gpt-6-sol"])
    monkeypatch.setattr(ChatPanel, "_refresh_openai_models", lambda *_: None)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db, "name_ascending")
        combo = panel.model_combo
        combo.SetSelection(0)
        event = wx.CommandEvent(wx.EVT_CHOICE.typeId, combo.GetId())
        event.SetEventObject(combo)
        combo.GetEventHandler().ProcessEvent(event)
        panel._apply_refreshed_models(account.id, ["gpt-6.3-astra", "gpt-6-luna", "gpt-6-sol"])
        assert combo.GetStringSelection() == "gpt-6-luna"
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()
