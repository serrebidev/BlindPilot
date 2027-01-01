"""The second half of BlindPilot's Codex slash commands, and Prompt History.

Plain functions and small dialogs that take the SessionPanel, in the style
of `SessionPanel._codex_command`: Codex's terminal commands never reach its
app-server, so each one is run here through the request behind it. Every
request runs on a worker thread and its answer returns through
``_call_after_alive``; GUI callbacks never wait. Parsing and wording live in
pure functions so they can be tested without a server or a window.
"""

from __future__ import annotations

import datetime
import sys
import threading
import webbrowser
from typing import Any, Callable

import wx

from localization import tr

import agent_backends

#: Config key paths whose values are never shown, at any depth.
_SENSITIVE_WORDS = ("key", "token", "secret", "password", "auth", "env", "headers")

_WEB_SEARCH_VALUES = {"cached": "cached", "live": "live", "off": "disabled"}


def _announce(panel: Any, text: str) -> None:
    announce = getattr(panel, "_announce", None)
    if callable(announce):
        announce(text)


def _refocus(panel: Any) -> None:
    prompt = getattr(panel, "prompt", None)
    if prompt is not None:
        prompt.SetFocus()


def _read_view(panel: Any, text: str, title: str) -> None:
    """Show `text` in BlindPilot's read-only viewer, then refocus the prompt."""
    import blindpilot_app

    with blindpilot_app.ReadView(panel, text, title) as dialog:
        dialog.ShowModal()
    _refocus(panel)


def codex_account_ask(
    panel: Any, method: str, params: dict, done: Callable[[object], None]
) -> None:
    """Ask Codex an account question (no threadId) on a worker thread.

    The sibling of `SessionPanel._codex_ask` for the requests that are
    about the account or the installation rather than this conversation:
    config, usage, feedback, sandbox setup and the like. Errors are
    announced as "Error: ...", as everywhere else.
    """
    import blindpilot_app

    account_of = getattr(panel, "_codex_conversation_account", None)
    account = account_of() if callable(account_of) else None
    on_credits = bool(getattr(panel, "api_credits", False))

    def work() -> None:
        key = ""
        if on_credits:
            import api_credits

            key = api_credits.get_key("codex")
        result, error = agent_backends.codex_conversation_call(method, params, account, key)
        blindpilot_app._call_after_alive(answered, result, error)

    def answered(result: object, error: str) -> None:
        if not panel:
            return
        if error:
            _announce(panel, tr("Error: {error}", error=error))
        else:
            done(result)

    threading.Thread(target=work, daemon=True).start()


def _write_config(panel: Any, edits: list[dict], said: str) -> None:
    """Write config edits in one batch, then say `said`."""
    if not edits:
        _announce(panel, said)
        return
    codex_account_ask(
        panel,
        "config/batchWrite",
        {"edits": edits},
        lambda _result: _announce(panel, said),
    )


# ----- /debug-config -----


def _config_keys(config: object, prefix: str = "") -> list[str]:
    """Dotted leaf keys, stopping at sections that may name credentials."""
    if (
        isinstance(config, dict)
        and config
        and not any(word in prefix.lower() for word in _SENSITIVE_WORDS)
    ):
        rows = []
        for key in sorted(config, key=str):
            path = f"{prefix}.{key}" if prefix else str(key)
            rows.extend(_config_keys(config[key], path))
        return rows
    return [prefix] if prefix else []


def _layer_name(layer: dict) -> str:
    name = layer.get("name")
    if isinstance(name, dict):
        return str(name.get("type") or name.get("name") or "layer")
    if name:
        return str(name)
    source = layer.get("source")
    if isinstance(source, dict):
        return str(source.get("type") or "layer")
    return str(source or "layer")


def _layer_source(layer: dict) -> str:
    source = layer.get("source") or (
        layer.get("name") if isinstance(layer.get("name"), dict) else None
    )
    if isinstance(source, dict):
        parts = [str(source[key]) for key in ("path", "file", "dotCodexFolder") if source.get(key)]
        return ": ".join(parts)
    return str(source or "")


def config_layer_lines(result: object) -> list[str]:
    """One layer per block: its name and source, then the keys it sets.

    Keys alone are displayed, since config values can carry credentials.
    """
    layers = result.get("layers") if isinstance(result, dict) else None
    lines: list[str] = []
    for layer in layers if isinstance(layers, list) else []:
        if not isinstance(layer, dict):
            continue
        source = _layer_source(layer)
        lines.append(f"{_layer_name(layer)} ({source})" if source else _layer_name(layer))
        config = layer.get("config")
        if not isinstance(config, dict) or not config:
            lines.append(tr("  (sets no keys)"))
        lines.extend(f"  {path}" for path in _config_keys(config))
    return lines


# ----- /experimental and /memories -----


def experimental_rows(result: object) -> list[tuple[str, bool]]:
    """(name, enabled) for the beta features in one `experimentalFeature/list` page."""
    data = result.get("data") if isinstance(result, dict) else None
    rows: list[tuple[str, bool]] = []
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict) or row.get("stage") != "beta":
            continue
        name = str(row.get("name") or "")
        if name:
            rows.append((name, row.get("enabled") is True))
    return rows


def feature_edits(rows: list[tuple[str, bool]], chosen: set[str]) -> list[dict]:
    """The batchWrite edits that make the ticked features the chosen ones."""
    return [
        {"keyPath": f"features.{name}", "value": name in chosen, "mergeStrategy": "upsert"}
        for name, enabled in rows
        if (name in chosen) != enabled
    ]


def _merged_config(result: object) -> dict:
    config = result.get("config") if isinstance(result, dict) else None
    return config if isinstance(config, dict) else {}


def memory_rows(result: object) -> list[tuple[str, str, bool]]:
    """(label, keyPath, on) for the three memory switches in a config read."""
    config = _merged_config(result)
    memories = config.get("memories")
    memories = memories if isinstance(memories, dict) else {}
    features = config.get("features")
    features = features if isinstance(features, dict) else {}
    return [
        (
            tr("Use memories in new conversations"),
            "memories.use_memories",
            memories.get("use_memories") is True,
        ),
        (
            tr("Generate memories from conversations"),
            "memories.generate_memories",
            memories.get("generate_memories") is True,
        ),
        (tr("Memories feature"), "features.memories", features.get("memories") is True),
    ]


def memory_edits(rows: list[tuple[str, str, bool]], chosen: set[int]) -> list[dict]:
    """The batchWrite edits for the memory switches whose tick changed."""
    return [
        {"keyPath": path, "value": index in chosen, "mergeStrategy": "upsert"}
        for index, (_label, path, on) in enumerate(rows)
        if (index in chosen) != on
    ]


# ----- /skills -----


def skill_rows(result: object) -> list[tuple[str, str, bool]]:
    """(name, path, enabled) for every skill in a `skills/list` answer."""
    data = result.get("data") if isinstance(result, dict) else None
    rows: list[tuple[str, str, bool]] = []
    seen: set[str] = set()
    for entry in data if isinstance(data, list) else []:
        skills = entry.get("skills") if isinstance(entry, dict) else None
        for skill in skills if isinstance(skills, list) else []:
            if not isinstance(skill, dict):
                continue
            name, path = str(skill.get("name") or ""), str(skill.get("path") or "")
            if not name or not path or path in seen:
                continue
            seen.add(path)
            rows.append((name, path, skill.get("enabled") is True))
    return rows


def skill_changes(rows: list[tuple[str, str, bool]], chosen: set[int]) -> list[tuple[str, bool]]:
    """(path, enabled) for each skill whose tick changed."""
    return [
        (path, index in chosen)
        for index, (_name, path, enabled) in enumerate(rows)
        if (index in chosen) != enabled
    ]


# ----- /unarchive -----


def thread_rows(result: object) -> list[tuple[str, str]]:
    """(id, label) for each thread in a `thread/list` answer."""
    data = result.get("data") if isinstance(result, dict) else None
    rows: list[tuple[str, str]] = []
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict):
            continue
        thread_id = str(row.get("id") or "")
        if not thread_id:
            continue
        label = str(row.get("name") or row.get("title") or row.get("preview") or thread_id)
        rows.append((thread_id, " ".join(label.split())[:120]))
    return rows


# ----- /usage -----


def _buckets(payload: object) -> list[tuple[datetime.date, float]]:
    rows: list[tuple[datetime.date, float]] = []
    raw = payload.get("dailyUsageBuckets") if isinstance(payload, dict) else None
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        tokens = agent_backends._as_number(row.get("tokens"))
        start = row.get("startDate")
        if tokens is None or not isinstance(start, str):
            continue
        try:
            rows.append((datetime.date.fromisoformat(start.strip()), tokens))
        except ValueError:
            continue
    return sorted(rows)


def usage_lines(payload: object, period: str) -> list[str]:
    """Short spoken token-usage lines for one period of `account/usage/read`."""
    if not isinstance(payload, dict):
        return []
    summary = payload.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    buckets = _buckets(payload)
    if period == "daily":
        return [f"{day.isoformat()}: {int(tokens):,} tokens" for day, tokens in buckets[-7:]][::-1]
    if period == "weekly":
        weeks: dict[datetime.date, float] = {}
        for day, tokens in buckets:
            monday = day - datetime.timedelta(days=day.weekday())
            weeks[monday] = weeks.get(monday, 0.0) + tokens
        return [
            tr(
                "Week of {monday}: {value} tokens",
                monday=monday.isoformat(),
                value=f"{int(weeks[monday]):,}",
            )
            for monday in sorted(weeks)[-4:]
        ][::-1]
    lines: list[str] = []
    lifetime = agent_backends._as_number(summary.get("lifetimeTokens"))
    if lifetime is not None:
        lines.append(tr("Tokens, lifetime: {lifetime}", lifetime=f"{int(lifetime):,}"))
    if buckets:
        total = int(sum(tokens for _day, tokens in buckets))
        lines.append(tr("Tokens in all: {tokens}", tokens=f"{total:,}"))
        day, tokens = max(buckets, key=lambda item: item[1])
        lines.append(
            tr(
                "Busiest day: {day}, {tokens} tokens",
                day=day.isoformat(),
                tokens=f"{int(tokens):,}",
            )
        )
    else:
        peak = agent_backends._as_number(summary.get("peakDailyTokens"))
        if peak is not None:
            lines.append(tr("Busiest day: {peak} tokens", peak=f"{int(peak):,}"))
    streak = agent_backends._as_number(summary.get("currentStreakDays"))
    if streak is not None:
        lines.append(
            tr("Current streak: 1 day")
            if streak == 1
            else tr("Current streak: {days} days", days=int(streak))
        )
    return lines


# ----- /search -----


def web_search_mode(result: object) -> str:
    """The `web_search` value in a config read, in the words /search uses."""
    value = str(_merged_config(result).get("web_search") or "cached")
    return {"cached": "cached", "live": "live", "disabled": "off"}.get(value, value)


# ----- /feedback -----


def feedback_thread_id(result: object, fallback: str = "") -> str:
    """The thread id a `feedback/upload` answer names, or the fallback."""
    if isinstance(result, dict):
        return str(result.get("threadId") or result.get("thread_id") or fallback)
    if isinstance(result, str) and result:
        return result
    return fallback


class FeedbackDialog(wx.Dialog):
    """Send feedback to OpenAI: a category, an optional note, optional logs.

    Nothing is sent by closing the dialog; only OK sends. The logs checkbox
    starts off.
    """

    CATEGORIES = ("bug", "bad_result", "good_result", "safety_check", "other")

    def __init__(self, parent: Any):
        super().__init__(
            parent,
            title=tr("Send Feedback to OpenAI"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.category = ""
        self.reason = ""
        self.include_logs = False
        note = wx.StaticText(
            self, label=tr("This feedback goes to OpenAI."), name=tr("Feedback destination")
        )
        category_label = wx.StaticText(self, label=tr("&Category:"))
        self.category_choice = wx.Choice(
            self, choices=[tr(c) for c in self.CATEGORIES], name=tr("Category")
        )
        self.category_choice.SetSelection(0)
        reason_label = wx.StaticText(self, label=tr("&Description (optional):"))
        self.reason_text = wx.TextCtrl(self, style=wx.TE_MULTILINE, name=tr("Description"))
        self.logs_check = wx.CheckBox(self, label=tr("Include &logs"), name=tr("Include logs"))
        self.logs_check.SetValue(False)
        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, tr("&Send"))
        cancel = wx.Button(self, wx.ID_CANCEL, tr("Cancel"))
        buttons.AddButton(ok)
        buttons.AddButton(cancel)
        buttons.Realize()
        sizer = wx.BoxSizer(wx.VERTICAL)
        for control in (
            note,
            category_label,
            self.category_choice,
            reason_label,
            self.reason_text,
            self.logs_check,
        ):
            sizer.Add(control, 0, wx.EXPAND | wx.ALL, self.FromDIP(6))
        sizer.Add(buttons, 0, wx.EXPAND | wx.ALL, self.FromDIP(6))
        self.SetSizerAndFit(sizer)
        self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.category_choice.SetFocus()
        self.CentreOnParent()

    def _on_ok(self, _event: wx.CommandEvent) -> None:
        self.category = self.CATEGORIES[self.category_choice.GetSelection()]
        self.reason = self.reason_text.GetValue().strip()
        self.include_logs = bool(self.logs_check.GetValue())
        self.EndModal(wx.ID_OK)

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        event.Skip()


# ----- Prompt History (every backend) -----


def prompt_history(panel: Any) -> list[str]:
    """This conversation's own prompts, newest first."""
    prompts: list[str] = []
    for turn in reversed(getattr(panel, "_turns", []) or []):
        text = str(getattr(turn, "prompt", "") or "")
        if text.strip():
            prompts.append(text)
    if not prompts:
        for row in reversed(getattr(panel, "_rows", []) or []):
            if getattr(row, "kind", "") == "you":
                text = str(getattr(row, "payload", "") or "")
                if text.strip():
                    prompts.append(text)
    return prompts


class PromptHistoryDialog(wx.Dialog):
    """This conversation's prompts, newest first, with a filter box.

    Enter (or double-click) closes with `chosen` set; the caller puts it in
    the prompt unsent. Escape closes and chooses nothing.
    """

    def __init__(self, parent: Any, prompts: list[str]):
        super().__init__(
            parent, title=tr("Prompt History"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        )
        self.prompts = prompts
        self.shown: list[str] = list(prompts)
        self.chosen = ""
        filter_label = wx.StaticText(self, label=tr("&Filter:"))
        self.filter = wx.TextCtrl(self, name=tr("Filter"))
        list_label = wx.StaticText(self, label=tr("&Prompts:"))
        self.list_box = wx.ListBox(self, name=tr("Prompts"))
        close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
        sizer = wx.BoxSizer(wx.VERTICAL)
        pad = self.FromDIP(6)
        sizer.Add(filter_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        sizer.Add(self.filter, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        sizer.Add(list_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        sizer.Add(self.list_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        sizer.Add(close, 0, wx.ALIGN_RIGHT | wx.ALL, pad)
        self.list_box.SetMinSize(self.FromDIP(wx.Size(520, 220)))
        self.SetSizerAndFit(sizer)
        self.filter.Bind(wx.EVT_TEXT, lambda _event: self._refresh())
        self.list_box.Bind(wx.EVT_LISTBOX_DCLICK, lambda _event: self._use())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self._refresh()
        self.filter.SetFocus()
        self.CentreOnParent()

    def _refresh(self) -> None:
        needle = self.filter.GetValue().lower()
        self.shown = [text for text in self.prompts if needle in text.lower()]
        self.list_box.Set([" ".join(text.split())[:120] for text in self.shown])
        if self.shown:
            self.list_box.SetSelection(0)

    def _use(self) -> None:
        index = self.list_box.GetSelection()
        if 0 <= index < len(self.shown):
            self.chosen = self.shown[index]
            self.EndModal(wx.ID_OK)

    def _on_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() is self.list_box:
            self._use()
            return
        event.Skip()


def open_prompt_history(panel: Any) -> None:
    """Insert a past prompt at the cursor while preserving the draft."""
    prompts = prompt_history(panel)
    if not prompts:
        _announce(panel, tr("No prompts in this conversation yet"))
        _refocus(panel)
        return
    prompt = panel.prompt
    at = prompt.GetInsertionPoint()
    dialog = PromptHistoryDialog(panel, prompts)
    try:
        chosen = dialog.chosen if dialog.ShowModal() == wx.ID_OK else ""
    finally:
        dialog.Destroy()
    prompt.SetFocus()
    if not chosen:
        return
    value = prompt.GetValue()
    prompt.ChangeValue(value[:at] + chosen + value[at:])
    panel._prompt_text = prompt.GetValue()
    prompt.SetInsertionPoint(at + len(chosen))
    _announce(panel, tr("Prompt inserted. Edit if needed, then press Enter to send."))


# ----- the commands themselves -----


def _show_warnings(panel: Any) -> None:
    notices = [str(text) for text in getattr(panel, "_codex_notices", []) or []]
    if not notices:
        _announce(panel, tr("No Codex warnings or notices in this tab yet"))
        return
    _read_view(panel, "\n".join(reversed(notices)), tr("Codex Warnings and Notices"))


def _show_debug_config(panel: Any) -> None:
    def done(result: object) -> None:
        lines = config_layer_lines(result)
        _read_view(
            panel,
            "\n".join(lines) if lines else tr("Codex reported no configuration layers."),
            tr("Codex Configuration"),
        )

    codex_account_ask(
        panel,
        "config/read",
        {"cwd": str(getattr(panel, "cwd", "") or ""), "includeLayers": True},
        done,
    )


def _show_experimental(panel: Any) -> None:
    rows: list[tuple[str, bool]] = []

    def fetched(result: object) -> None:
        rows.extend(experimental_rows(result))
        cursor = result.get("nextCursor") if isinstance(result, dict) else None
        if cursor:
            codex_account_ask(panel, "experimentalFeature/list", {"cursor": str(cursor)}, fetched)
            return
        if not rows:
            _announce(panel, tr("No beta experimental features are offered"))
            return
        with wx.MultiChoiceDialog(
            panel,
            tr("Beta experimental features. Changes apply to new conversations."),
            tr("Experimental Features"),
            [name for name, _on in rows],
        ) as dialog:
            dialog.SetSelections([i for i, (_n, on) in enumerate(rows) if on])
            if dialog.ShowModal() != wx.ID_OK:
                _refocus(panel)
                return
            chosen = {rows[i][0] for i in dialog.GetSelections()}
        _write_config(
            panel,
            feature_edits(rows, chosen),
            tr("Experimental features updated. Changes apply to new conversations."),
        )
        _refocus(panel)

    codex_account_ask(panel, "experimentalFeature/list", {}, fetched)


def _show_memories(panel: Any) -> None:
    def done(result: object) -> None:
        rows = memory_rows(result)
        with wx.MultiChoiceDialog(
            panel,
            tr("Codex memories for new conversations."),
            tr("Memories"),
            [label for label, _path, _on in rows],
        ) as dialog:
            dialog.SetSelections([i for i, (_l, _p, on) in enumerate(rows) if on])
            if dialog.ShowModal() != wx.ID_OK:
                _refocus(panel)
                return
            chosen = set(dialog.GetSelections())
        _write_config(panel, memory_edits(rows, chosen), tr("Memory settings updated"))
        _refocus(panel)

    codex_account_ask(
        panel,
        "config/read",
        {"cwd": str(getattr(panel, "cwd", "") or ""), "includeLayers": False},
        done,
    )


def _show_skills(panel: Any) -> None:
    def done(result: object) -> None:
        rows = skill_rows(result)
        if not rows:
            _announce(panel, tr("No Codex skills in this folder"))
            return
        with wx.MultiChoiceDialog(
            panel,
            tr("Skills Codex can use in this folder."),
            tr("Skills"),
            [name for name, _path, _on in rows],
        ) as dialog:
            dialog.SetSelections([i for i, (_n, _p, on) in enumerate(rows) if on])
            if dialog.ShowModal() != wx.ID_OK:
                _refocus(panel)
                return
            chosen = set(dialog.GetSelections())
        changes = skill_changes(rows, chosen)

        def step(left: list[tuple[str, bool]]) -> None:
            if not left:
                agent_backends._codex_skill_lists.clear()
                _announce(panel, tr("Skills updated"))
                return
            path, enabled = left[0]
            codex_account_ask(
                panel,
                "skills/config/write",
                {"path": path, "enabled": enabled},
                lambda _result: step(left[1:]),
            )

        step(changes)
        _refocus(panel)

    codex_account_ask(panel, "skills/list", {"cwds": [str(getattr(panel, "cwd", "") or "")]}, done)


def _archive_or_delete(panel: Any, verb: str) -> None:
    thread_id = getattr(panel, "_session_id", None)
    if not thread_id:
        _announce(panel, tr("Error: There is no Codex conversation here yet"))
        return
    running = getattr(panel, "_run_in_progress", None)
    if callable(running) and running():
        _announce(
            panel, tr("Error: Wait for the running task to finish, then use /{verb}", verb=verb)
        )
        return
    if verb == "archive":
        title = tr("Archive conversation")
        said = tr("Conversation archived. New conversation started")
        question = tr("Archive this conversation? It can be brought back with /unarchive.")
    else:
        title = tr("Delete conversation")
        said = tr("Conversation deleted. New conversation started")
        question = tr(
            "Delete this conversation permanently? This cannot be undone, "
            "and it removes the agent threads in it too."
        )
    answer = wx.MessageBox(
        question,
        title,
        wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
        panel,
    )
    if answer != wx.YES:
        _refocus(panel)
        return

    def done(_result: object) -> None:
        panel.clear_conversation(said)

    panel._change_codex_thread(lambda ask: ask(f"thread/{verb}", {"threadId": thread_id}), done)


def _unarchive(panel: Any) -> None:
    def done(result: object) -> None:
        rows = thread_rows(result)
        if not rows:
            _announce(panel, tr("No archived conversations"))
            return
        with wx.SingleChoiceDialog(
            panel,
            tr("Choose the conversation to bring back."),
            tr("Unarchive Conversation"),
            [label for _id, label in rows],
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                _refocus(panel)
                return
            thread_id = rows[dialog.GetSelection()][0]
        codex_account_ask(
            panel,
            "thread/unarchive",
            {"threadId": thread_id},
            lambda _result: _announce(panel, tr("Conversation unarchived")),
        )
        _refocus(panel)

    codex_account_ask(panel, "thread/list", {"archived": True, "limit": 100}, done)


def _feedback(panel: Any) -> None:
    dialog = FeedbackDialog(panel)
    try:
        if dialog.ShowModal() != wx.ID_OK:
            _refocus(panel)
            return
        category, reason, include_logs = dialog.category, dialog.reason, dialog.include_logs
    finally:
        dialog.Destroy()
    thread_id = str(getattr(panel, "_session_id", "") or "")

    def done(result: object) -> None:
        said = feedback_thread_id(result, thread_id)
        _announce(
            panel,
            tr("Feedback sent to OpenAI. Thread id: {said}", said=said)
            if said
            else tr("Feedback sent to OpenAI"),
        )

    codex_account_ask(
        panel,
        "feedback/upload",
        {
            "classification": category,
            "reason": reason,
            "threadId": thread_id or None,
            "includeLogs": include_logs,
        },
        done,
    )
    _refocus(panel)


def _sandbox_ready(result: object) -> bool:
    if isinstance(result, dict):
        if isinstance(result.get("ready"), bool):
            return bool(result["ready"])
        return str(result.get("status") or "") == "ready"
    return False


def _setup_sandbox(panel: Any) -> None:
    if sys.platform != "win32":
        _announce(panel, tr("Error: Setting up the default sandbox is Windows only"))
        return

    def done(result: object) -> None:
        if _sandbox_ready(result):
            _announce(panel, tr("The Windows sandbox is ready"))
            return
        answer = wx.MessageBox(
            tr("The Windows sandbox is not ready. Set it up now? It needs administrator approval."),
            tr("Set Up Windows Sandbox"),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            panel,
        )
        if answer != wx.YES:
            _refocus(panel)
            return
        codex_account_ask(
            panel,
            "windowsSandbox/setupStart",
            {"mode": "elevated"},
            lambda _result: _announce(
                panel, tr("Windows sandbox setup started; it continues in the background")
            ),
        )
        _refocus(panel)

    codex_account_ask(panel, "windowsSandbox/readiness", {}, done)


def _search(panel: Any, argument: str) -> None:
    mode = argument.lower()
    if not mode:
        codex_account_ask(
            panel,
            "config/read",
            {"cwd": str(getattr(panel, "cwd", "") or ""), "includeLayers": False},
            lambda result: _announce(panel, tr("Web search: {mode}", mode=web_search_mode(result))),
        )
        return
    if mode not in _WEB_SEARCH_VALUES:
        _announce(panel, tr("Error: Usage: /search, /search cached, /search live or /search off"))
        return
    codex_account_ask(
        panel,
        "config/value/write",
        {"keyPath": "web_search", "value": _WEB_SEARCH_VALUES[mode], "mergeStrategy": "upsert"},
        lambda _result: _announce(panel, tr("Web search set to {mode}", mode=mode)),
    )


def show_usage(panel: Any, period: str) -> None:
    """One /usage period (daily, weekly, cumulative), Codex only, spoken."""
    codex_account_ask(
        panel,
        "account/usage/read",
        {},
        lambda result: _announce(
            panel, "\n".join(usage_lines(result, period)) or tr("No usage reported")
        ),
    )


def dispatch(panel: Any, name: str, argument: str) -> bool:
    """Run one of these commands. True when it was one of them."""
    if name == "/warnings" and not argument:
        _show_warnings(panel)
    elif name == "/debug-config" and not argument:
        _show_debug_config(panel)
    elif name == "/experimental" and not argument:
        _show_experimental(panel)
    elif name == "/memories" and not argument:
        _show_memories(panel)
    elif name == "/skills" and not argument:
        _show_skills(panel)
    elif name == "/archive" and not argument:
        _archive_or_delete(panel, "archive")
    elif name == "/delete" and not argument:
        _archive_or_delete(panel, "delete")
    elif name == "/unarchive" and not argument:
        _unarchive(panel)
    elif name in ("/pwd", "/cwd") and not argument:
        folder = getattr(panel, "cwd", "")
        _announce(
            panel,
            tr("Current folder: {folder}", folder=folder) if folder else tr("Current folder: none"),
        )
    elif name == "/app" and not argument:
        thread_id = str(getattr(panel, "_session_id", "") or "")
        if not thread_id:
            _announce(panel, tr("Error: There is no Codex conversation here yet"))
        else:
            threading.Thread(
                target=webbrowser.open, args=(f"codex://threads/{thread_id}",), daemon=True
            ).start()
            _announce(panel, tr("Opening this conversation in the Codex app"))
    elif name == "/logout" and not argument:
        answer = wx.MessageBox(
            tr("Sign out of Codex?"),
            tr("Sign Out"),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            panel,
        )
        if answer == wx.YES:
            codex_account_ask(
                panel,
                "account/logout",
                {},
                lambda _result: _announce(panel, tr("Signed out of Codex")),
            )
        _refocus(panel)
    elif name == "/feedback" and not argument:
        _feedback(panel)
    elif name == "/setup-default-sandbox" and not argument:
        _setup_sandbox(panel)
    elif name == "/search":
        _search(panel, argument)
    elif name in (
        "/warnings",
        "/debug-config",
        "/experimental",
        "/memories",
        "/skills",
        "/archive",
        "/delete",
        "/unarchive",
        "/pwd",
        "/cwd",
        "/mention",
        "/app",
        "/logout",
        "/feedback",
        "/setup-default-sandbox",
    ):
        _announce(panel, tr("Usage: {name} takes no arguments", name=name))
    else:
        return False
    return True
