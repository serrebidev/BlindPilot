from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from typing import Callable

import wx

from localization import tr

from accessible_ai.models import (
    API_MODE_AUTO,
    API_MODE_CHAT,
    API_MODE_LABELS,
    API_MODE_MESSAGES,
    API_MODE_RESPONSES,
    Account,
    PROVIDER_CHATGPT,
    PROVIDER_CLAUDE,
    PROVIDER_COMMAND_CODE,
    PROVIDER_GROQ,
    PROVIDER_MISTRAL,
    PROVIDER_XAI,
    PROVIDER_OLLAMA_CLOUD,
    PROVIDER_DEEPSEEK,
    PROVIDER_DEMON_ROUTE,
    PROVIDER_VENICE,
    PROVIDER_GEMINI,
    PROVIDER_KIMI,
    PROVIDER_LABELS,
    PROVIDER_MOONSHOT,
    PROVIDER_OPENAI,
    PROVIDER_OPENAI_COMPATIBLE,
    PROVIDER_OPENCODE_GO,
    PROVIDER_OLLAMA,
    PROVIDER_OPENROUTER,
    PROVIDER_Z_AI,
)
from accessible_ai.providers import chatgpt
from accessible_ai.providers.config import apply_builtin_provider_defaults, is_builtin_provider
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore, CredentialStoreError
from accessible_ai.storage.database import Database

# Sizer borders in device independent pixels. Every one goes through FromDIP.
PAD = 8
PAD_DIALOG = 12

EDITOR_SIZE = wx.Size(680, 650)
JSON_FIELD_HEIGHT = 70
NOTE_WRAP = 640
COMPAT_NOTE_WRAP = 620
LIST_DIALOG_SIZE = wx.Size(650, 480)

# Which Account the Codex backend runs on is a choice about the backend, like
# the default Account is about Chat mode: not a setting belonging to any one
# Account. So it is offered under the list, and the words it is said in live
# here rather than being spelled out again at each site. A ChatGPT-plan Account
# is the preferred way to pay for a Codex turn; Codex's own login is the
# fallback for anybody who does not use one, so the entry says that it is one.
CODEX_LOGIN_LABEL = "Use Codex's own login (fallback)"
# Said when the Account being left still has a Codex turn running on it. The
# Held process is never closed underneath a live turn -- that turn finishes on
# the sign-in it started with, which is what switching promises -- so the wait
# is said rather than left to be inferred from a process that is still there.
CODEX_TURN_WAIT = "The Codex turn running on {label} has to finish before its process is closed."
# Said when a choice of Account is made while a turn is running. The choice is
# kept rather than saved, because the running turn finishes on the Account it
# started with: it is the switch itself that waits, not only the closing of the
# process, so that is what the sentence has to say.
CODEX_SWITCH_WAITS = (
    "The Codex turn running on {label} has to finish first, and then the switch happens."
)
# What the choice says when it has gone back to Codex's own login because the
# Account it named can no longer pay for a turn.
CODEX_OWN_LOGIN_AGAIN = "Codex will use its own login."
# The window's own words for the same failure, so the status bar behind this
# dialog and the screen reader say one thing when the file refuses a write.
CODEX_SAVE_FAILED = "Error: could not save settings"


PROVIDER_ORDER = [
    PROVIDER_OPENROUTER,
    PROVIDER_OPENAI,
    PROVIDER_CHATGPT,
    PROVIDER_CLAUDE,
    PROVIDER_GEMINI,
    PROVIDER_Z_AI,
    PROVIDER_MOONSHOT,
    PROVIDER_KIMI,
    PROVIDER_GROQ,
    PROVIDER_MISTRAL,
    PROVIDER_XAI,
    PROVIDER_OLLAMA_CLOUD,
    PROVIDER_DEEPSEEK,
    PROVIDER_DEMON_ROUTE,
    PROVIDER_VENICE,
    PROVIDER_COMMAND_CODE,
    PROVIDER_OPENCODE_GO,
    PROVIDER_OPENAI_COMPATIBLE,
    PROVIDER_OLLAMA,
]

# Said in the account dialog when a provider is chosen, so the requirements of
# each built-in service are stated in words rather than implied by which fields
# happen to be visible.
BUILTIN_PROVIDER_NOTES = {
    PROVIDER_OPENROUTER: (
        "OpenRouter connection addresses are built in. Enter an account name and your OpenRouter API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_OPENAI: (
        "OpenAI connection addresses are built in. Enter an account name and your OpenAI API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_CHATGPT: (
        "Uses your ChatGPT plan instead of an API key. Choose Continue with ChatGPT, sign in in your "
        "browser, and allow BlindPilot to use your plan. Chats count toward your plan's usage limits, "
        f"which you can review at {chatgpt.USAGE_URL}. Images, PDFs and text files can be attached; "
        "audio and video cannot. The model can search the web, read the pages it finds and check the "
        "date and time whenever it needs to. Thinking effort, reading the thinking, search depth and answer length are set in the conversation profile."
    ),
    PROVIDER_CLAUDE: (
        "Claude connection addresses are built in. Enter an account name and your Anthropic API key. "
        "Claude uses Anthropic's Messages protocol. File attachments are supported: images and PDFs "
        "are sent as the protocol's own blocks, and any other file goes in as its text."
    ),
    PROVIDER_GEMINI: (
        "Gemini connection addresses are built in. Enter an account name and your Google AI Studio API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_Z_AI: (
        "Z.AI connection addresses are built in. Enter an account name and your Z.AI API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_MOONSHOT: (
        "Moonshot AI connection addresses are built in, using the international service at api.moonshot.ai. "
        "Enter an account name and your Moonshot AI API key."
    ),
    PROVIDER_KIMI: (
        "Kimi connection addresses are built in, using Moonshot's China service at api.moonshot.cn. "
        "Enter an account name and your Kimi API key. A Moonshot AI key from the international service will "
        "not work here, and a Kimi key will not work on a Moonshot AI account."
    ),
    PROVIDER_GROQ: "Enter an account name and your Groq API key.",
    PROVIDER_MISTRAL: "Enter an account name and your Mistral API key.",
    PROVIDER_XAI: "Enter an account name and your xAI API key.",
    PROVIDER_OLLAMA_CLOUD: "Enter an account name and your Ollama Cloud API key.",
    PROVIDER_DEEPSEEK: (
        "DeepSeek connection addresses are built in. Enter an account name and your DeepSeek API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_DEMON_ROUTE: (
        "Demon Route connection addresses are built in. Enter an account name and your Demon Route API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_VENICE: (
        "Venice AI connection addresses are built in. Enter an account name and your Venice API key. "
        "You do not need to enter or verify any URL."
    ),
    PROVIDER_COMMAND_CODE: (
        "Command Code connection addresses are built in. Enter an account name and your Command Code "
        "API key from Studio. Claude models are sent to the Messages protocol and every other model to "
        "Chat Completions automatically. File attachments are supported: images and PDFs go as the "
        "protocol's own blocks, and any other file in as its text."
    ),
    PROVIDER_OPENCODE_GO: (
        "OpenCode Go connection addresses and per-model protocol routing are built in. Enter an account "
        "name and your OpenCode Go API key. You do not need to enter or verify any URL."
    ),
    PROVIDER_OLLAMA: (
        "Ollama runs on this machine, so no API key is needed. Make sure Ollama is running and "
        "has pulled a model; the model list comes from Ollama itself."
    ),
}

# Where CredentialStore keeps the key on this platform, for the two places the
# dialog names it. Off Windows the store is whatever backend `keyring` finds --
# the macOS Keychain, the Secret Service on Linux -- so it is named by the
# library rather than by one platform's word for it.
CREDENTIAL_STORE_NAME = "Windows Credential Manager" if os.name == "nt" else "the system keyring"

CUSTOM_PROVIDER_NOTE = (
    "This account type is only for a server that implements an OpenAI-compatible API and is not one "
    "of the built-in services. Its server address is the only connection URL you need to supply."
)
API_MODE_ORDER = [API_MODE_AUTO, API_MODE_CHAT, API_MODE_RESPONSES, API_MODE_MESSAGES]

STANDARD_MODELS_ENDPOINT = "/models"
STANDARD_CHAT_ENDPOINT = "/chat/completions"
STANDARD_RESPONSES_ENDPOINT = "/responses"
STANDARD_MESSAGES_ENDPOINT = "/messages"


logger = logging.getLogger(__name__)


class AccountEditorDialog(wx.Dialog):
    def __init__(
        self,
        parent: wx.Window,
        db: Database,
        credentials: CredentialStore,
        account: Account | None = None,
    ):
        super().__init__(
            parent,
            title=tr("Account Settings"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.SetSize(self.FromDIP(EDITOR_SIZE))
        self.db = db
        self.credentials = credentials
        self.account = account or Account()
        self.is_new = account is None

        panel = wx.Panel(self)
        pad = panel.FromDIP(PAD)
        pad_dialog = panel.FromDIP(PAD_DIALOG)
        outer = wx.BoxSizer(wx.VERTICAL)

        main_grid = wx.FlexGridSizer(cols=2, vgap=pad, hgap=pad_dialog)
        main_grid.AddGrowableCol(1, 1)

        self.name = self._add_text(main_grid, panel, tr("Account name:"), tr("Account name"))

        main_grid.Add(wx.StaticText(panel, label=tr("Provider:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self.provider = wx.Choice(panel, choices=[tr(PROVIDER_LABELS[p]) for p in PROVIDER_ORDER])
        self.provider.SetName(tr("Provider"))
        main_grid.Add(self.provider, 1, wx.EXPAND)

        self.api_key_label = wx.StaticText(panel, label=tr("API key:"))
        main_grid.Add(self.api_key_label, 0, wx.ALIGN_CENTER_VERTICAL)
        self.api_key = wx.TextCtrl(panel, style=wx.TE_PASSWORD)
        self.api_key.SetName(tr("API key"))
        main_grid.Add(self.api_key, 1, wx.EXPAND)
        self.default_model = self._add_text(
            main_grid, panel, tr("Default model, optional:"), tr("Default model")
        )
        self.timeout = self._add_text(
            main_grid,
            panel,
            tr("Request timeout in seconds:"),
            tr("Request timeout in seconds"),
        )

        main_grid.Add(wx.StaticText(panel, label=tr("Streaming:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self.streaming = wx.CheckBox(panel, label=tr("Stream responses"))
        self.streaming.SetName(tr("Stream responses"))
        main_grid.Add(self.streaming, 0, wx.ALIGN_LEFT)

        outer.Add(main_grid, 0, wx.EXPAND | wx.ALL, pad_dialog)

        self.provider_note = wx.StaticText(panel, label="")
        self.provider_note.SetName(tr("Provider connection information"))
        self.provider_note.Wrap(self.FromDIP(NOTE_WRAP))
        outer.Add(self.provider_note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        # Shown instead of the API key for a ChatGPT plan account.
        self.chatgpt_row = wx.BoxSizer(wx.HORIZONTAL)
        self.chatgpt_button = wx.Button(panel, label=tr("&Continue with ChatGPT"))
        self.chatgpt_sign_out = wx.Button(panel, label=tr("Sign &out of ChatGPT"))
        self.chatgpt_status = wx.StaticText(panel, label="")
        self.chatgpt_status.SetName(tr("ChatGPT sign-in status"))
        self.chatgpt_row.Add(self.chatgpt_button, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad)
        self.chatgpt_row.Add(self.chatgpt_sign_out, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad)
        self.chatgpt_row.Add(self.chatgpt_status, 1, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(self.chatgpt_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)
        # The stored session, a fresh sign-in not yet saved, and the cancel
        # switch of a sign-in still waiting on the browser.
        self.chatgpt_session: dict = {}
        self.chatgpt_pending: dict | None = None
        self.chatgpt_cancel: threading.Event | None = None

        # A wxStaticBoxSizer's contents must be children of its wxStaticBox, not
        # of the surrounding panel, or wxWidgets warns and the box does not
        # reliably hide its contents with itself.
        self.compat_box = wx.StaticBoxSizer(
            wx.VERTICAL, panel, tr("Custom OpenAI-compatible server")
        )
        compat_parent = self.compat_box.GetStaticBox()
        compat_grid = wx.FlexGridSizer(cols=2, vgap=pad, hgap=pad_dialog)
        compat_grid.AddGrowableCol(1, 1)

        self.base_url = self._add_text(
            compat_grid,
            compat_parent,
            tr("Server base URL:"),
            tr("OpenAI-compatible server base URL"),
        )

        compat_grid.Add(
            wx.StaticText(compat_parent, label=tr("API mode:")), 0, wx.ALIGN_CENTER_VERTICAL
        )
        self.api_mode = wx.Choice(
            compat_parent,
            choices=[
                # The other modes are the APIs' own names.
                tr("Automatic") if m == API_MODE_AUTO else API_MODE_LABELS[m]
                for m in API_MODE_ORDER
            ],
        )
        self.api_mode.SetName(tr("API mode"))
        compat_grid.Add(self.api_mode, 1, wx.EXPAND)
        self.compat_box.Add(compat_grid, 0, wx.EXPAND | wx.ALL, pad)

        compat_note = wx.StaticText(
            compat_parent,
            label=(
                tr(
                    "Only a custom OpenAI-compatible server needs a URL. Standard endpoint paths are "
                    "configured automatically as /models, /chat/completions, /responses, and /messages."
                )
            ),
        )
        compat_note.Wrap(self.FromDIP(COMPAT_NOTE_WRAP))
        self.compat_box.Add(compat_note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        outer.Add(self.compat_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        advanced_box = wx.StaticBoxSizer(wx.VERTICAL, panel, tr("Advanced request settings"))
        advanced_parent = advanced_box.GetStaticBox()
        advanced_grid = wx.FlexGridSizer(cols=2, vgap=pad, hgap=pad_dialog)
        advanced_grid.AddGrowableCol(1, 1)

        advanced_grid.Add(
            wx.StaticText(advanced_parent, label=tr("Custom HTTP headers, JSON object:")),
            0,
            wx.ALIGN_TOP,
        )
        self.custom_headers = wx.TextCtrl(
            advanced_parent,
            style=wx.TE_MULTILINE,
            size=wx.Size(-1, panel.FromDIP(JSON_FIELD_HEIGHT)),
        )
        self.custom_headers.SetName(tr("Custom HTTP headers JSON"))
        advanced_grid.Add(self.custom_headers, 1, wx.EXPAND)

        advanced_grid.Add(
            wx.StaticText(advanced_parent, label=tr("Custom request body fields, JSON object:")),
            0,
            wx.ALIGN_TOP,
        )
        self.custom_body = wx.TextCtrl(
            advanced_parent,
            style=wx.TE_MULTILINE,
            size=wx.Size(-1, panel.FromDIP(JSON_FIELD_HEIGHT)),
        )
        self.custom_body.SetName(tr("Custom request body fields JSON"))
        advanced_grid.Add(self.custom_body, 1, wx.EXPAND)

        advanced_box.Add(advanced_grid, 1, wx.EXPAND | wx.ALL, pad)
        outer.Add(advanced_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        note = wx.StaticText(
            panel,
            label=(
                tr(
                    "API keys are stored in {CREDENTIAL_STORE_NAME}. OpenRouter response caching is always disabled and cached OpenRouter responses are rejected.",
                    CREDENTIAL_STORE_NAME=tr(CREDENTIAL_STORE_NAME),
                )
            ),
        )
        note.Wrap(self.FromDIP(NOTE_WRAP))
        outer.Add(note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        buttons = wx.StdDialogButtonSizer()
        ok_button = wx.Button(panel, wx.ID_OK)
        cancel_button = wx.Button(panel, wx.ID_CANCEL)
        buttons.AddButton(ok_button)
        buttons.AddButton(cancel_button)
        buttons.Realize()
        ok_button.SetDefault()
        outer.Add(buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)
        panel.SetSizer(outer)

        self.provider.Bind(wx.EVT_CHOICE, self.on_provider_changed)
        self.chatgpt_button.Bind(wx.EVT_BUTTON, self.on_chatgpt_sign_in)
        self.chatgpt_sign_out.Bind(wx.EVT_BUTTON, self.on_chatgpt_sign_out)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, id=wx.ID_CANCEL)
        self._load()
        self.CentreOnParent()

    @staticmethod
    def _add_text(
        grid: wx.FlexGridSizer,
        parent: wx.Window,
        label: str,
        name: str,
    ) -> wx.TextCtrl:
        grid.Add(wx.StaticText(parent, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
        control = wx.TextCtrl(parent)
        control.SetName(name)
        grid.Add(control, 1, wx.EXPAND)
        return control

    def _selected_provider(self) -> str:
        selection = self.provider.GetSelection()
        if selection == wx.NOT_FOUND:
            return PROVIDER_OPENROUTER
        return PROVIDER_ORDER[selection]

    def _load(self) -> None:
        if is_builtin_provider(self.account.provider):
            apply_builtin_provider_defaults(self.account)

        self.name.SetValue(self.account.name)
        provider_index = (
            PROVIDER_ORDER.index(self.account.provider)
            if self.account.provider in PROVIDER_ORDER
            else 0
        )
        self.provider.SetSelection(provider_index)

        if self.account.id is not None and self.account.provider == PROVIDER_CHATGPT:
            # The credential slot holds the ChatGPT session, not a key; it
            # must never land in the key field.
            try:
                self.chatgpt_session = chatgpt.load_session(self.credentials, int(self.account.id))
            except CredentialStoreError:
                self.chatgpt_session = {}
        elif self.account.id is not None:
            # An empty field on OK leaves the stored key as it is (see on_ok),
            # so the label has to say so; the field itself gives nothing away.
            self.api_key_label.SetLabel(tr("API key, blank keeps the stored key:"))
            try:
                self.api_key.SetValue(self.credentials.get_api_key(int(self.account.id)))
            except CredentialStoreError:
                self.api_key.SetValue("")

        self.default_model.SetValue(self.account.default_model)
        self.timeout.SetValue(str(self.account.timeout_seconds))
        self.streaming.SetValue(self.account.streaming)
        self.base_url.SetValue(
            self.account.base_url if self.account.provider == PROVIDER_OPENAI_COMPATIBLE else ""
        )
        api_index = (
            API_MODE_ORDER.index(self.account.api_mode)
            if self.account.api_mode in API_MODE_ORDER
            else 0
        )
        self.api_mode.SetSelection(api_index)
        self.custom_headers.SetValue(
            json.dumps(self.account.custom_headers, ensure_ascii=False, indent=2)
        )
        self.custom_body.SetValue(
            json.dumps(self.account.custom_body, ensure_ascii=False, indent=2)
        )
        self._update_provider_ui()

    def on_provider_changed(self, event: wx.CommandEvent) -> None:
        self._update_provider_ui()
        event.Skip()

    def _update_provider_ui(self) -> None:
        provider = self._selected_provider()
        is_compatible = provider == PROVIDER_OPENAI_COMPATIBLE
        self.compat_box.ShowItems(is_compatible)
        self.compat_box.GetStaticBox().Show(is_compatible)

        self.provider_note.SetLabel(tr(BUILTIN_PROVIDER_NOTES.get(provider, CUSTOM_PROVIDER_NOTE)))
        self.provider_note.Wrap(self.FromDIP(NOTE_WRAP))
        is_chatgpt = provider == PROVIDER_CHATGPT
        self.api_key_label.Show(not is_chatgpt)
        self.api_key.Show(not is_chatgpt)
        self.chatgpt_row.ShowItems(is_chatgpt)
        self._update_chatgpt_status()
        self.Layout()

    def _chatgpt_signed_in(self) -> dict:
        """The session OK would keep: a fresh sign-in, else the stored one."""
        session = self.chatgpt_pending or self.chatgpt_session
        return session if chatgpt.is_signed_in(session) else {}

    def _update_chatgpt_status(self) -> None:
        running = self.chatgpt_cancel is not None
        session = self._chatgpt_signed_in()
        if running:
            status = tr("Waiting for you to finish signing in in your browser.")
        elif session:
            status = (
                tr("Signed in as {email}.", email=session["email"])
                if session.get("email")
                else tr("Signed in as your ChatGPT account.")
            )
        else:
            status = tr("Not signed in.")
        self.chatgpt_status.SetLabel(status)
        self.chatgpt_button.SetLabel(
            tr("&Cancel sign-in") if running else tr("&Continue with ChatGPT")
        )
        self.chatgpt_sign_out.Enable(bool(session) and not running)

    def on_chatgpt_sign_in(self, event: wx.CommandEvent) -> None:
        if self.chatgpt_cancel is not None:
            self.chatgpt_cancel.set()
            return
        cancel = threading.Event()
        self.chatgpt_cancel = cancel
        previous = dict(self.chatgpt_session)
        self._update_chatgpt_status()

        def work() -> None:
            result: dict | None = None
            error: Exception | None = None
            try:
                result = chatgpt.sign_in(previous, cancel)
            except Exception as exc:
                error = exc
            wx.CallAfter(self._chatgpt_sign_in_done, previous, result, error)

        threading.Thread(target=work, daemon=True).start()

    def _chatgpt_sign_in_done(
        self, previous: dict, result: dict | None, error: Exception | None
    ) -> None:
        if not self:
            # The dialog closed while the browser was open: keep nothing.
            if result:
                threading.Thread(target=chatgpt.revoke, args=(result,), daemon=True).start()
            return
        cancelled = self.chatgpt_cancel is None or self.chatgpt_cancel.is_set()
        self.chatgpt_cancel = None
        if result is not None and cancelled:
            threading.Thread(target=chatgpt.revoke, args=(result,), daemon=True).start()
        elif result is not None:
            self.chatgpt_pending = result
        self._update_chatgpt_status()
        self.chatgpt_button.SetFocus()
        if result is not None and not cancelled:
            if previous.get("client_id"):
                wx.MessageBox(
                    tr("Signed in to ChatGPT as {email}.", email=result["email"])
                    if result.get("email")
                    else tr("Signed in to ChatGPT as your account."),
                    "ChatGPT",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
            else:
                # Once, on this account's first sign-in, as OpenAI's guidelines ask.
                dialog = wx.MessageDialog(
                    self,
                    tr(
                        "Chats on this account now use your ChatGPT plan and count toward its usage limits. You can review and manage that usage at {USAGE_URL}. Choose OK in Account Settings to keep this sign-in.",
                        USAGE_URL=chatgpt.USAGE_URL,
                    ),
                    tr("You're using your ChatGPT plan"),
                    wx.OK | wx.ICON_INFORMATION,
                )
                dialog.SetOKLabel(tr("&Got it"))
                dialog.ShowModal()
                dialog.Destroy()
        elif error is not None and getattr(error, "code", "") != "cancelled":
            logger.warning("ChatGPT sign-in failed: %s", error)
            wx.MessageBox(str(error), tr("ChatGPT sign-in"), wx.OK | wx.ICON_ERROR, self)

    def on_chatgpt_sign_out(self, event: wx.CommandEvent) -> None:
        pending, self.chatgpt_pending = self.chatgpt_pending, None
        account_id = self.account.id
        stored = chatgpt.is_signed_in(self.chatgpt_session) and account_id is not None
        self.chatgpt_sign_out.Disable()

        def work() -> None:
            confirmed = chatgpt.revoke(pending) if pending else True
            if stored:
                try:
                    confirmed = chatgpt.sign_out(self.credentials, int(account_id)) and confirmed  # type: ignore[arg-type]
                except CredentialStoreError:
                    logger.exception("Could not clear the stored ChatGPT session")
            wx.CallAfter(self._chatgpt_signed_out, confirmed)

        threading.Thread(target=work, daemon=True).start()

    def _chatgpt_signed_out(self, confirmed: bool) -> None:
        if not self:
            return
        # Read before the stored session is cleared, because this is what says
        # the credential really ended and a Held process is running on it.
        had_stored = chatgpt.is_signed_in(self.chatgpt_session)
        account_id = self.account.id
        self.chatgpt_session.pop("refresh_token", None)
        self._update_chatgpt_status()
        self.chatgpt_button.SetFocus()
        text = tr("Signed out of ChatGPT.")
        if not confirmed:
            text += " " + tr(
                "OpenAI did not confirm the sign-out. To be sure, disconnect BlindPilot in "
                "ChatGPT's settings."
            )
        if had_stored and account_id is not None:
            # Nothing may be sent on a sign-in that has just ended, and if this
            # is the Account Codex was set to use, the choice cannot stay on it.
            # A turn already running finishes on the token it started with, and
            # that wait is said rather than left to be guessed at.
            import agent_backends

            drop = agent_backends.forget_codex_plan_account(int(account_id))
            if drop.choice_cleared:
                text += " " + tr(CODEX_OWN_LOGIN_AGAIN)
            if drop.waited:
                text += " " + tr(CODEX_TURN_WAIT, label=self.account.name)
        wx.MessageBox(text, "ChatGPT", wx.OK | wx.ICON_INFORMATION, self)

    def on_cancel(self, event: wx.CommandEvent) -> None:
        if self.chatgpt_cancel is not None:
            self.chatgpt_cancel.set()
        pending, self.chatgpt_pending = self.chatgpt_pending, None
        if pending:
            # A sign-in the user chose not to keep is ended at OpenAI too.
            threading.Thread(target=chatgpt.revoke, args=(pending,), daemon=True).start()
        event.Skip()

    def on_ok(self, event: wx.CommandEvent) -> None:
        name = self.name.GetValue().strip()
        if not name:
            wx.MessageBox(
                tr("Account name is required."), tr("Account Settings"), wx.OK | wx.ICON_ERROR, self
            )
            self.name.SetFocus()
            return

        provider = self._selected_provider()
        api_key = self.api_key.GetValue().strip()
        if provider == PROVIDER_OLLAMA:
            api_key = ""
        if provider == PROVIDER_CHATGPT:
            api_key = ""
            if not self._chatgpt_signed_in():
                wx.MessageBox(
                    tr(
                        "Choose Continue with ChatGPT and finish signing in before saving this account."
                    ),
                    tr("Account Settings"),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self.chatgpt_button.SetFocus()
                return
        elif is_builtin_provider(provider) and not api_key and provider != PROVIDER_OLLAMA:
            wx.MessageBox(
                tr(
                    "An API key is required for {provider}.", provider=tr(PROVIDER_LABELS[provider])
                ),
                tr("Account Settings"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
            self.api_key.SetFocus()
            return

        try:
            timeout = float(self.timeout.GetValue().strip())
            if timeout <= 0:
                raise ValueError
        except ValueError:
            wx.MessageBox(
                tr("Timeout must be a number greater than zero."),
                tr("Account Settings"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
            self.timeout.SetFocus()
            return

        try:
            headers = json.loads(self.custom_headers.GetValue().strip() or "{}")
            body = json.loads(self.custom_body.GetValue().strip() or "{}")
            if not isinstance(headers, dict) or not isinstance(body, dict):
                raise ValueError(tr("Custom headers and request body must both be JSON objects."))
            headers = {str(k): str(v) for k, v in headers.items()}
        except (json.JSONDecodeError, ValueError) as exc:
            wx.MessageBox(
                tr("Invalid custom JSON: {exc}", exc=exc),
                tr("Account Settings"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
            return

        was_chatgpt = self.account.provider == PROVIDER_CHATGPT
        self.account.name = name
        self.account.provider = provider
        self.account.default_model = self.default_model.GetValue().strip()
        self.account.timeout_seconds = timeout
        self.account.streaming = self.streaming.GetValue()
        self.account.custom_headers = headers
        self.account.custom_body = body

        if is_builtin_provider(provider):
            apply_builtin_provider_defaults(self.account)
        else:
            base_url = self.base_url.GetValue().strip()
            if not base_url:
                wx.MessageBox(
                    tr("A server base URL is required for a custom OpenAI-compatible account."),
                    tr("Account Settings"),
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                self.base_url.SetFocus()
                return
            self.account.base_url = base_url
            self.account.models_endpoint = STANDARD_MODELS_ENDPOINT
            self.account.chat_endpoint = STANDARD_CHAT_ENDPOINT
            self.account.responses_endpoint = STANDARD_RESPONSES_ENDPOINT
            self.account.messages_endpoint = STANDARD_MESSAGES_ENDPOINT
            selection = self.api_mode.GetSelection()
            self.account.api_mode = API_MODE_ORDER[selection if selection != wx.NOT_FOUND else 0]

        was_new = self.account.id is None
        account_id: int | None = None
        try:
            account_id = self.db.save_account(self.account)
            # Blank means keep whatever key is stored, as the field's label says.
            if api_key:
                self.credentials.set_api_key(account_id, api_key)
            elif was_chatgpt and provider != PROVIDER_CHATGPT:
                # What is stored is the ChatGPT sign-in, and the new service
                # would be sent it as its key.
                self.credentials.delete_api_key(account_id)
            if provider == PROVIDER_CHATGPT and self.chatgpt_pending:
                chatgpt.store_sign_in(self.credentials, account_id, self.chatgpt_pending)
                self.chatgpt_pending = None
        except sqlite3.IntegrityError:
            logger.warning("Could not save account because its name is already in use: %s", name)
            wx.MessageBox(
                tr("An account with that name already exists."),
                tr("Account Settings"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
            self.name.SetFocus()
            return
        except CredentialStoreError as exc:
            logger.exception("Could not store credentials for account %s", name)
            if was_new and account_id is not None:
                try:
                    self.db.delete_account(account_id)
                    self.account.id = None
                except Exception:
                    logger.exception(
                        "Could not roll back new account metadata after credential storage failed"
                    )
            wx.MessageBox(
                tr(
                    "Could not store the API key in {CREDENTIAL_STORE_NAME}: {exc}",
                    CREDENTIAL_STORE_NAME=tr(CREDENTIAL_STORE_NAME),
                    exc=exc,
                ),
                tr("Account Settings"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
            return

        logger.info("Saved account name=%s provider=%s", self.account.name, self.account.provider)
        self.EndModal(wx.ID_OK)


class AccountsDialog(wx.Dialog):
    def __init__(
        self,
        parent: wx.Window,
        db: Database,
        credentials: CredentialStore,
        model_service: ModelService,
        set_status: Callable[[str], None] | None = None,
        speak: Callable[[str], None] | None = None,
    ):
        super().__init__(
            parent,
            title=tr("Accounts"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.SetSize(self.FromDIP(LIST_DIALOG_SIZE))
        self.db = db
        self.credentials = credentials
        self.model_service = model_service
        # Announcement, the same way Chat mode does it: one sentence, spoken by
        # `speak` and mirrored by `set_status`, so the status bar behind this
        # dialog says what was heard. Absent when the dialog is built without
        # them, and then nothing is announced rather than half of it.
        self._set_status = set_status
        self._speak = speak
        self.accounts: list[Account] = []
        self.model_action_running = False

        panel = wx.Panel(self)
        pad = panel.FromDIP(PAD)
        pad_dialog = panel.FromDIP(PAD_DIALOG)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(
            wx.StaticText(panel, label=tr("Accounts:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog
        )
        self.listbox = wx.ListBox(panel)
        self.listbox.SetName(tr("Accounts"))
        outer.Add(self.listbox, 1, wx.EXPAND | wx.ALL, pad_dialog)

        # Under the list rather than inside the editor, because it is a choice
        # about which of the accounts is the one, not a setting belonging to
        # any of them: arrow to an account, tick the box, and the tick moves
        # off whichever account had it.
        self.default_check = wx.CheckBox(panel, label=tr("Use as de&fault account"))
        self.default_check.SetName(tr("Use as default account"))
        self.default_check.SetToolTip(tr("Chat mode starts on this account"))
        outer.Add(self.default_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        # Which Account the Codex backend runs on, under the list for the same
        # reason the checkbox is: it is a choice about the backend rather than
        # a setting belonging to whichever account the cursor happens to be on.
        # Built here, between the checkbox and the buttons, so it takes its
        # place in the dialog's own Tab order rather than one of its own.
        codex_row = wx.BoxSizer(wx.HORIZONTAL)
        codex_label = wx.StaticText(panel, label=tr("Codex &backend account:"))
        self.codex_account = wx.Choice(panel)
        self.codex_account.SetName(tr("Codex backend account"))
        self.codex_account.SetToolTip(
            tr(
                "The Account the Codex backend runs on. A ChatGPT plan Account is preferred; "
                "Codex's own login is the fallback."
            )
        )
        codex_row.Add(codex_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad)
        codex_row.Add(self.codex_account, 1, wx.EXPAND)
        outer.Add(codex_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        # Said in ordinary text rather than only in a tooltip: a screen reader
        # reads the dialog's text, and a tooltip is not somewhere a keyboard
        # user can reach to learn which of the two choices is the fallback.
        self.codex_note = wx.StaticText(
            panel,
            label=(
                tr(
                    "A ChatGPT plan Account is used when one is connected. "
                    "Codex's own login is the fallback for anyone who does not use one."
                )
            ),
        )
        self.codex_note.Wrap(self.FromDIP(NOTE_WRAP))
        outer.Add(self.codex_note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        # One row. The actions sit on the left; Close goes through the
        # standard button sizer so it lands where the platform puts it.
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add_button = wx.Button(panel, label=tr("&Add"))
        self.edit_button = wx.Button(panel, label=tr("&Edit"))
        self.delete_button = wx.Button(panel, label=tr("&Delete"))
        self.test_button = wx.Button(panel, label=tr("&Test account"))
        self.refresh_button = wx.Button(panel, label=tr("Refresh &models"))
        for button in [
            self.add_button,
            self.edit_button,
            self.delete_button,
            self.test_button,
            self.refresh_button,
        ]:
            row.Add(button, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad)
        row.AddStretchSpacer()
        self.close_button = wx.Button(panel, wx.ID_CLOSE, tr("Close"))
        buttons = wx.StdDialogButtonSizer()
        buttons.AddButton(self.close_button)
        buttons.Realize()
        row.Add(buttons, 0, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)
        panel.SetSizer(outer)

        self.add_button.Bind(wx.EVT_BUTTON, self.on_add)
        self.edit_button.Bind(wx.EVT_BUTTON, self.on_edit)
        self.delete_button.Bind(wx.EVT_BUTTON, self.on_delete)
        self.test_button.Bind(wx.EVT_BUTTON, self.on_test)
        self.refresh_button.Bind(wx.EVT_BUTTON, self.on_refresh)
        self.close_button.Bind(wx.EVT_BUTTON, lambda evt: self.EndModal(wx.ID_CLOSE))
        # Escape presses the Close button, as it does in every other dialog.
        self.SetEscapeId(wx.ID_CLOSE)
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, self.on_edit)
        self.listbox.Bind(wx.EVT_LISTBOX, self.on_selection_changed)
        self.default_check.Bind(wx.EVT_CHECKBOX, self.on_default_changed)
        self.codex_account.Bind(wx.EVT_CHOICE, self.on_codex_account_changed)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.reload()
        self.CentreOnParent()

    def reload(self, select_account_id: int | None = None) -> None:
        self.accounts = self.db.list_accounts()
        self.listbox.Set([self._row_label(account) for account in self.accounts])
        # Rebuilt with the list, so an Account added, renamed or deleted above
        # leaves the choice telling the truth about what Codex will use.
        self._sync_codex_account()
        if not self.accounts:
            self._sync_default_check()
            return
        selection = 0
        if select_account_id is not None:
            for index, account in enumerate(self.accounts):
                if account.id == select_account_id:
                    selection = index
                    break
        self.listbox.SetSelection(selection)
        self._sync_default_check()

    @staticmethod
    def _row_label(account: Account) -> str:
        """The row, saying in words which account is the default one.

        The checkbox says it for the account under the cursor; the row has to
        say it too, or finding the default means arrowing the whole list and
        listening to a checkbox change behind you.
        """
        label = f"{account.name}, {tr(PROVIDER_LABELS.get(account.provider, account.provider))}"
        return tr("{name}, default", name=label) if account.is_default else label

    def _sync_default_check(self) -> None:
        """Point the checkbox at whichever account the cursor is on."""
        account = self.selected()
        self.default_check.Enable(account is not None)
        self.default_check.SetValue(bool(account and account.is_default))

    def on_selection_changed(self, event: wx.CommandEvent) -> None:
        self._sync_default_check()
        event.Skip()

    def on_default_changed(self, event: wx.CommandEvent) -> None:
        """Move the default onto this account, or take it off nothing."""
        account = self.selected()
        if account is None or account.id is None:
            self._sync_default_check()
            return
        wanted = self.default_check.GetValue()
        self.db.set_default_account(int(account.id) if wanted else None)
        logger.info("Default Chat account is now name=%s", account.name if wanted else "(none)")
        # The rows carry the word "default", and it has just moved.
        self.reload(account.id)
        self.default_check.SetFocus()

    def selected(self) -> Account | None:
        index = self.listbox.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.accounts):
            return None
        return self.accounts[index]

    def _codex_choices(self) -> list[tuple[str, Account | None]]:
        """Codex's own login, then every ChatGPT-plan Account by name.

        An Account of any other provider cannot pay for a Codex turn on a plan,
        so it is not offered. The list is the one the listbox already holds,
        read once for both rather than a second time for this.
        """
        choices: list[tuple[str, Account | None]] = [(tr(CODEX_LOGIN_LABEL), None)]
        choices.extend(
            (account.name, account)
            for account in self.accounts
            if account.provider == PROVIDER_CHATGPT
        )
        return choices

    def _sync_codex_account(self) -> None:
        """Point the choice at the Account the Codex backend is saved on.

        A switch that is waiting for a running turn to finish is shown as the
        choice, because it is the one that will be saved: showing the Account
        being left would tell somebody their choice had been undone.

        The saved value is one small settings file, read here whole, the way
        this dialog reads the rest of what it shows -- and the same file the
        window writes from its own menu handlers -- which ADR 0001 allows a GUI
        callback to do, so there is nothing to wait for. Read again rather than
        remembered, because an Account may just have been added, renamed or
        deleted in this dialog.
        """
        # Imported here rather than at the top: the setting belongs to the
        # application, and these dialogs are also built without it.
        import agent_backends

        choices = self._codex_choices()
        self.codex_account.Set([label for label, _account in choices])
        chosen = agent_backends.codex_plan_account()
        pending = agent_backends.pending_codex_plan_account()
        if pending.owed:
            chosen = pending.account
        selection = 0
        if chosen is not None:
            for index, (_label, account) in enumerate(choices):
                if account is not None and account.id == chosen.account_id:
                    selection = index
                    break
        self.codex_account.SetSelection(selection)

    def _say(self, text: str) -> None:
        """Announce `text`, and mirror the same words to the status bar."""
        if self._speak is not None:
            self._speak(text)
        if self._set_status is not None:
            self._set_status(text)

    def on_codex_account_changed(self, event: wx.CommandEvent) -> None:
        """Choose which Account Codex runs on, and say which one that now is."""
        import agent_backends

        # Which Account it was before the choice, so the process it was running
        # on can be let go of and the wait for a running turn can name it. Read
        # first, because a choice that lands is what changes the answer.
        previous = agent_backends.codex_plan_account()
        choices = self._codex_choices()
        selection = self.codex_account.GetSelection()
        label, account = choices[selection] if 0 <= selection < len(choices) else ("", None)
        plan = None
        if account is not None and account.id is not None:
            plan = agent_backends.PlanAccount(account_id=int(account.id), name=account.name)
        # One small settings file, read and written whole and moved into place,
        # on this thread: ADR 0001 allows a small bounded filesystem operation
        # in a GUI callback, and the window's own menu handlers write this same
        # file the same way. Nothing here waits on anything off this machine.
        said = (
            tr("Codex will use the ChatGPT plan Account {label}.", label=label)
            if plan is not None
            else tr(CODEX_OWN_LOGIN_AGAIN)
        )
        switch = agent_backends.switch_codex_plan_account(plan)
        if switch.waited:
            # A turn is running on the Account being left, so nothing has been
            # saved yet: it finishes on that Account, which is what switching
            # promises, and the switch happens once it has. Said, because a
            # switch that silently waits is one nobody knows to wait for.
            if previous is not None:
                said += " " + tr(CODEX_SWITCH_WAITS, label=previous.label)
        elif switch.saved:
            logger.info(
                "Codex backend Account is now name=%s", plan.name if plan else CODEX_LOGIN_LABEL
            )
        else:
            # What the choice shows goes back to what is actually saved.
            self._sync_codex_account()
            said = tr(CODEX_SAVE_FAILED)
        self._say(said)
        event.Skip()

    def on_add(self, event: wx.CommandEvent) -> None:
        dialog = AccountEditorDialog(self, self.db, self.credentials)
        try:
            if dialog.ShowModal() == wx.ID_OK:
                self.reload(dialog.account.id)
        finally:
            dialog.Destroy()

    def on_edit(self, event: wx.CommandEvent) -> None:
        account = self.selected()
        if not account:
            return
        dialog = AccountEditorDialog(self, self.db, self.credentials, account)
        try:
            dialog.ShowModal()
            # Cancelled as well. A sign-out inside the editor happens whether or
            # not the Account is kept, and can take the Account Codex was set to
            # use with it; and a save refused for its name has already changed
            # the Account held here. The list has to say what is saved.
            self.reload(account.id)
        finally:
            dialog.Destroy()

    def on_delete(self, event: wx.CommandEvent) -> None:
        import agent_backends

        account = self.selected()
        if not account or account.id is None:
            return
        answer = wx.MessageBox(
            tr("Delete account '{name}'?", name=account.name),
            tr("Delete Account"),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            self,
        )
        if answer != wx.YES:
            return
        waited = False
        if account.provider == PROVIDER_CHATGPT:
            try:
                session = chatgpt.load_session(self.credentials, int(account.id))
            except CredentialStoreError:
                session = {}
            threading.Thread(target=chatgpt.revoke, args=(session,), daemon=True).start()
            # The Account is gone, so Codex cannot run on it whatever was
            # saved: letting it go also puts the choice back on Codex's own
            # login, which is what the control below will then show.
            waited = agent_backends.forget_codex_plan_account(int(account.id)).waited
        try:
            self.credentials.delete_api_key(int(account.id))
        except CredentialStoreError:
            logger.exception(
                "Could not remove credentials for deleted account name=%s", account.name
            )
        self.db.delete_account(int(account.id))
        logger.info("Deleted account name=%s provider=%s", account.name, account.provider)
        self.reload()
        # The focused row is gone. Move focus somewhere real and say both what
        # was deleted and what the list holds now, rather than leaving the
        # reader on a row the reload silently replaced.
        self.listbox.SetFocus()
        remaining = self.selected()
        self._say(
            tr("Deleted {name}.", name=account.name)
            if remaining is None
            else tr(
                "Deleted {name}. {remaining} is selected.",
                name=account.name,
                remaining=remaining.name,
            )
        )
        if waited:
            self._say(tr(CODEX_TURN_WAIT, label=account.name))

    def _run_model_action(self, success: Callable[[int], str]) -> None:
        if self.model_action_running:
            return
        account = self.selected()
        if not account:
            return
        self._set_busy(True)

        def work() -> None:
            try:
                models = self.model_service.refresh_models(account)
                wx.CallAfter(self._model_action_done, success(len(models)))
            except Exception as exc:
                logger.exception("Model action failed for account name=%s", account.name)
                wx.CallAfter(self._model_action_done, tr("Error: {error}", error=exc), True)

        threading.Thread(target=work, daemon=True).start()

    def _set_busy(self, busy: bool) -> None:
        """Hold the whole dialog while a test or refresh talks to the provider."""
        self.model_action_running = busy
        for control in (
            self.add_button,
            self.edit_button,
            self.delete_button,
            self.test_button,
            self.refresh_button,
            self.close_button,
        ):
            control.Enable(not busy)

    def _model_action_done(self, message: str, is_error: bool = False) -> None:
        self._set_busy(False)
        wx.MessageBox(
            message,
            tr("Accounts"),
            wx.OK | (wx.ICON_ERROR if is_error else wx.ICON_INFORMATION),
            self,
        )

    def on_close(self, event: wx.CloseEvent) -> None:
        if self.model_action_running:
            wx.MessageBox(
                tr(
                    "Wait for the account test or model refresh to finish before closing this window."
                ),
                tr("Accounts"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            event.Veto()
            return
        event.Skip()

    def on_test(self, event: wx.CommandEvent) -> None:
        self._run_model_action(
            lambda count: tr(
                "Connection succeeded. The provider returned {count} models.", count=count
            )
        )

    def on_refresh(self, event: wx.CommandEvent) -> None:
        self._run_model_action(
            lambda count: tr("Model list refreshed with {count} models.", count=count)
        )
