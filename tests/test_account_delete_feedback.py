"""Deleting an Account says what happened and where the list now is.

It used to be logged and nothing more: the row vanished, focus stayed on the
Delete button, and the list reselected row zero without a word.
"""

from __future__ import annotations

from pathlib import Path

import wx

from accessible_ai.models import Account
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui.accounts import AccountsDialog


def _app() -> wx.App:
    return wx.GetApp() or wx.App(False)


def _database(tmp_path: Path) -> Database:
    db = Database(tmp_path / "chat.sqlite3")
    for name in ("Beta", "Alpha"):
        db.save_account(Account(name=name, provider="openrouter", base_url="https://example"))
    return db


def test_deleting_an_account_is_spoken_and_names_the_new_selection(
    tmp_path: Path, monkeypatch
) -> None:
    app = _app()
    db = _database(tmp_path)
    spoken: list[str] = []
    dialog = AccountsDialog(
        None,
        db,
        CredentialStore(),
        ModelService(db, CredentialStore()),
        speak=spoken.append,
    )
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.listbox.SetSelection(1)  # sorted by name: Alpha, then Beta
        dialog.on_delete(wx.CommandEvent())

        assert [account.name for account in db.list_accounts()] == ["Alpha"]
        assert spoken == ["Deleted Beta. Alpha is selected."]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_deleting_a_test_account_leaves_the_real_credential_store_alone(
    tmp_path: Path, monkeypatch
) -> None:
    """A test's Account 1 shares its key name with the installed app's Account 1."""
    touched: list[str] = []
    for name in ("_windows_delete", "_windows_write", "_fallback_delete", "_fallback_write"):
        monkeypatch.setattr(
            CredentialStore, name, staticmethod(lambda *args, _n=name: touched.append(_n))
        )
    store = CredentialStore()
    store.set_api_key(1, "test-key")
    assert store.get_api_key(1) == "test-key"
    store.delete_api_key(1)
    assert touched == []


def test_deleting_the_last_account_does_not_promise_a_selection(
    tmp_path: Path, monkeypatch
) -> None:
    """There is nobody left to be selected, so naming one would be a lie."""
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    db.save_account(Account(name="Beta", provider="openrouter", base_url="https://example"))
    spoken: list[str] = []
    dialog = AccountsDialog(
        None,
        db,
        CredentialStore(),
        ModelService(db, CredentialStore()),
        speak=spoken.append,
    )
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.listbox.SetSelection(0)
        dialog.on_delete(wx.CommandEvent())

        assert db.list_accounts() == []
        assert spoken == ["Deleted Beta."]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_an_edit_refused_for_its_name_leaves_the_list_as_saved(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    db = _database(tmp_path)
    dialog = AccountsDialog(
        None, db, CredentialStore(), ModelService(db, CredentialStore()), speak=lambda _text: None
    )

    def refused(editor) -> int:
        editor.account.name = "Alpha"  # what a refused save leaves behind
        return wx.ID_CANCEL

    try:
        monkeypatch.setattr(wx.Dialog, "ShowModal", refused)
        dialog.listbox.SetSelection(1)
        dialog.on_edit(wx.CommandEvent())
        selected = dialog.selected()
        assert selected is not None and selected.name == "Beta"
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_a_chatgpt_sign_in_is_not_left_as_another_services_key(tmp_path: Path, monkeypatch) -> None:
    from accessible_ai.models import PROVIDER_CHATGPT, PROVIDER_OPENAI_COMPATIBLE
    from accessible_ai.ui.accounts import PROVIDER_ORDER, AccountEditorDialog

    app = _app()
    db = _database(tmp_path)
    account = Account(name="Plan", provider=PROVIDER_CHATGPT)
    db.save_account(account)

    class Store:
        deleted: list[int] = []

        def get_api_key(self, _account_id: int) -> str:
            return '{"refresh_token": "secret"}'

        def delete_api_key(self, account_id: int) -> None:
            self.deleted.append(account_id)

    editor = AccountEditorDialog(None, db, Store(), account)  # type: ignore[arg-type]
    try:
        monkeypatch.setattr(editor, "EndModal", lambda _code: None)
        editor.provider.SetSelection(PROVIDER_ORDER.index(PROVIDER_OPENAI_COMPATIBLE))
        editor.base_url.SetValue("https://example.test")
        editor.on_ok(wx.CommandEvent())
        assert Store.deleted == [account.id]
    finally:
        editor.Destroy()
        app.ProcessPendingEvents()
