# SPDX-License-Identifier: MIT
"""Every muse.ai account area is a list a screen reader can use, and its
actions run the command they name, once."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import blindpilot_app as app
import museai_backend
import museai_features as features


@pytest.fixture
def cli(monkeypatch):
    """Answers keyed by command; a tuple is (exit code, output)."""
    answers, calls = {}, []

    def probe(_binary, args, _timeout):
        calls.append(args)
        answer = answers[args[1] if args[0] == "raw" else args[0]]
        return answer if isinstance(answer, tuple) else (0, json.dumps(answer))

    stand_in = SimpleNamespace(
        BACKEND_MUSEAI="museai", find_backend_cli=lambda _backend: "muse-cli", _probe_backend=probe
    )
    monkeypatch.setattr(features, "agent_backends", stand_in)
    monkeypatch.setattr(museai_backend, "agent_backends", stand_in)
    return answers, calls


def _action(view, label):
    actions = view.actions if isinstance(view, features.View) else view
    return next(a for a in actions if a.label.replace("&", "").startswith(label))


def _labels(view, item):
    return [a.label.replace("&", "") for a in view.actions if not a.for_item or a.when(item)]


def _wait(predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        app.wx.GetApp().Yield()
        time.sleep(0.01)
    assert predicate()


def test_every_menu_view_opens():
    for name in features.VIEW_NAMES:
        assert features.open_view(name, "c1").title
    assert features.open_view("feed") is None


def test_the_main_chat_cannot_be_renamed_or_deleted(cli):
    answers, calls = cli
    answers["threads"] = [
        {"session_id": "m", "title": "Latest topic", "thread": False},
        {"session_id": "s", "title": "Trip", "thread": True, "pinned": True, "archived": False},
    ]
    view = features.open_view("chats")
    main, side = view.load("")
    assert view.name(main) == "Main chat" and view.name(side) == "Pinned: Trip"
    assert _labels(view, main) == ["Open chat", "Mark as read"]
    assert "Unpin" in _labels(view, side) and "Pin" not in _labels(view, side)
    answers["session-rename"] = {}
    _action(view, "Rename").run(side, "-New")
    assert calls[-1] == ["session-rename", "--", "s", "-New"]
    with pytest.raises(ValueError):
        _action(view, "Rename").run(side, "  ")


def test_messages_are_newest_first_and_can_be_answered_or_deleted(cli):
    answers, calls = cli

    def event(name, message_id, text, **extra):
        body = {"message_id": message_id, "content": text, **extra}
        return {"event_name": name, "payload": body}

    answers["history"] = {
        "chat_events": [
            event(
                "message.user",
                "u1",
                "See this\n[file:text/plain workspace/user/files/a_1.txt]",
                metadata={"attachments": [{"filename": "a.txt"}]},
            ),
            event("agent.status", "x", "ignored"),
            event("message.assistant", "a1", "Read it."),
        ]
    }
    view = features.open_view("messages", "c1")
    rows = view.load("")
    assert [view.name(r) for r in rows] == ["Muse: Read it.", "You: See this Attached: a.txt"]
    assert _action(view, "Reply").run(rows[0], "") == features.Go("reply", "a1", "Read it.")
    answers["delete-turn"] = {"ok": True}
    delete = _action(view, "Delete message")
    assert delete.confirm
    delete.run(rows[0], "")
    assert calls[-1] == ["delete-turn", "a1", "--thread", "c1"]


def test_a_file_is_saved_to_downloads_and_its_place_is_said(cli, monkeypatch, tmp_path):
    answers, calls = cli
    monkeypatch.setattr(features, "save_folder", lambda: tmp_path / "muse.ai")
    answers["files"] = [{"path": "sandbox://workspace/a.pdf", "kind": "file", "label": None}]
    answers["download"] = [{"path": "sandbox://workspace/a.pdf", "file": "/d/a.pdf"}]
    view = features.open_view("files", "c1")
    (row,) = view.load("")
    assert view.name(row) == "a.pdf, file"
    assert _action(view, "Save").run(row, "") == "Saved: /d/a.pdf"
    assert calls[-1][:2] == ["download", "sandbox://workspace/a.pdf"]
    answers["download"] = (3, json.dumps([{"path": "x", "error": "gone"}]))
    with pytest.raises(ValueError, match="gone"):
        _action(view, "Save").run(row, "")


def test_saving_a_space_again_does_not_replace_the_first(cli, monkeypatch, tmp_path):
    answers, calls = cli
    monkeypatch.setattr(features, "save_folder", lambda: tmp_path)
    (tmp_path / "trip.html").write_text("mine", encoding="utf-8")
    answers["space-export"] = {"file": "saved"}
    view = features.open_view("spaces", "")
    _action(view, "Save").run({"slug": "trip"}, "")
    assert Path(calls[-1][-1]) != tmp_path / "trip.html"
    assert "Link it to the current chat" not in _labels(view, {"slug": "trip"})


def test_a_service_with_two_accounts_asks_which_to_sign_in_again(cli):
    answers, calls = cli
    row = {"id": "mail", "name": "Mail", "state": "connected", "supports_multiple_accounts": True}
    answers["connectors"] = [{"id": "z", "name": "A", "state": "disconnected"}, row]
    answers["connector"] = {
        "accounts": [
            {"account_id": "1", "display_name": "Home"},
            {"account_id": "2", "display_name": "Work"},
        ]
    }
    answers["connector-reconnect"] = {"result": {"url": "https://example.com/sign-in"}}
    view = features.open_view("connectors")
    assert [view.name(r) for r in view.load("")] == ["Mail: connected", "A: disconnected"]
    pick = _action(view, "Sign in").run(row, "")
    assert [label for label, _run in pick.options] == ["Home", "Work"]
    assert pick.options[1][1]() == features.Link("https://example.com/sign-in")
    assert calls[-1] == ["connector-reconnect", "mail", "--account", "2"]


def test_mail_says_why_there_is_none(cli):
    answers, _calls = cli
    answers["email"] = (3, 'gateway error: {"type":"emailMailboxNotFound"}')
    with pytest.raises(ValueError, match="no Muse Mail mailbox"):
        features.open_view("mail").load("")


def test_mail_reads_every_page_and_saves_attachments(cli, monkeypatch, tmp_path):
    answers, calls = cli
    monkeypatch.setattr(features, "save_folder", lambda: tmp_path)
    pages = iter(
        [
            {"threads": [{"id": "t1", "subject": "Hi"}], "next_cursor": "n"},
            {"threads": [{"id": "t2", "subject": "Bye"}], "next_cursor": None},
        ]
    )
    real = features.agent_backends._probe_backend
    features.agent_backends._probe_backend = lambda b, args, t: (
        (0, json.dumps(next(pages))) if args[0] == "email" else real(b, args, t)
    )
    answers["email-thread"] = [
        {"id": "m1", "from": "Sam", "text": "Hello", "attachments": [{"index": 0, "filename": "a"}]}
    ]
    answers["email-attachment"] = {"file": "/d/a"}
    view = features.open_view("mail")
    first, _second = view.load("")
    text = view.read(first)
    assert "From: Sam" in text and "Attachments: a" in text and "Hello" in text
    assert _action(view, "Save").run(first, "") == "Saved: /d/a"
    assert calls[-1][:3] == ["email-attachment", "m1", "0"]


def test_people_offer_only_what_each_entry_can_do(cli):
    answers, calls = cli
    answers["peers"] = {"availability": "enabled", "peers": {"items": []}}
    answers["peers-inbox"] = {"items": [{"delivery_id": "d1", "display_name": "Sam"}]}
    answers["peers-suggestions"] = {"people": [{"display_name": "Kim"}]}
    view = features.open_view("people")
    sam, kim = view.load("")
    assert [view.name(sam), view.name(kim)] == ["Invitation: Sam", "Suggestion: Kim"]
    assert _labels(view, sam) == ["Accept invitation…", "Search people…"]
    assert _labels(view, kim) == ["Search people…"]
    answers["peers-accept"] = {}
    _action(view, "Accept").run(sam, "")
    assert calls[-1] == ["peers-accept", "d1"]


def test_voices_reads_all_pages_and_saves_the_choice(cli):
    answers, calls = cli
    answers["voices"] = {"total": 2, "voices": [{"id": "v1", "name": "Ash", "selected": True}]}
    answers["voice.active_voice.save"] = {"ok": True, "result": {}}
    view = features.open_view("voices")
    rows = view.load("")
    assert len(rows) == 2 and view.name(rows[0]) == "In use: Ash"
    _action(view, "Use").run({"id": "v2", "name": "Bo"}, "")
    assert json.loads(calls[-1][-1]) == {"voice_id": "v2", "source": "settings"}


def test_schedules_offer_pause_or_resume_never_both():
    actions = features.extra_actions("schedules")

    def offered(item):
        return [a.label.replace("&", "") for a in actions if a.when(item)]

    assert offered({"id": "1", "enabled": True, "pausable": True}) == [
        "Pause",
        "Recent runs",
        "Delete schedule…",
    ]
    assert offered({"id": "1", "enabled": False, "pausable": True}) == [
        "Resume",
        "Recent runs",
        "Delete schedule…",
    ]
    assert offered({"id": "heartbeat", "is_heartbeat": True, "enabled": True}) == ["Recent runs"]


def test_an_expired_sign_in_is_renewed_and_only_a_read_runs_again(cli, monkeypatch):
    answers, calls = cli
    expired = (2, "auth error: api/session -> 401 (cookies expired? re-export)")
    answers["spaces"] = expired

    def renew(binary=None):
        answers["spaces"] = []
        return True, "renewed"

    monkeypatch.setattr(museai_backend, "maybe_refresh_museai_cookies", renew)
    assert features.open_view("spaces").load("") == []
    assert len(calls) == 2
    answers["session-delete"] = expired
    with pytest.raises(ValueError, match="Try again"):
        _action(features.open_view("chats"), "Delete").run({"session_id": "s"}, "")
    assert [c[0] for c in calls].count("session-delete") == 1


def test_too_many_requests_is_said_in_words(cli):
    answers, _calls = cli
    answers["nodes"] = (3, "gateway error: gateway status=429 payload={'error': \"x (HTTP 429)\"}")
    with pytest.raises(ValueError, match="Wait a moment"):
        features.open_view("devices").load("")


def test_details_leave_out_ids_and_pictures_and_speak_times():
    text = "\n".join(
        features.spell(
            {
                "node_id": "abc",
                "photo_url": "https://x",
                "can_rename": False,
                "empty": None,
                "updated_at_ms": 1_795_128_579_000,
                "nested": {"display_state": "on_line"},
            }
        )
    )
    assert "abc" not in text and "https" not in text and "1795128579" not in text
    assert "Can rename: No" in text and "Updated at: " in text and "Display state: on_line" in text


def test_the_window_runs_an_action_and_says_what_happened(frame, cli, monkeypatch):
    answers, calls = cli
    spoken: list[str] = []
    monkeypatch.setattr(app, "announce", spoken.append)
    answers["threads"] = [
        {"session_id": "a", "title": "One", "thread": True},
        {"session_id": "b", "title": "Two", "thread": True},
    ]
    answers["session-pin"] = answers["session-delete"] = {}
    view = features.open_view("chats")
    dialog = app.MuseAiDialog(frame, "chats", feature=view)
    try:
        _wait(lambda: not dialog._busy)
        assert dialog.more.IsEnabled() and dialog.discuss is None
        assert spoken[-1] == "Chats: 2. Enter reads one."
        dialog.list.SetSelection(1)
        dialog._act(_action(view, "Pin"))
        _wait(lambda: not dialog._busy and spoken[-1].startswith("Pinned."))
        assert ["session-pin", "b"] in calls
        assert dialog.list.GetSelection() == 1
        # Saying no to the question changes nothing.
        monkeypatch.setattr(app.wx, "MessageBox", lambda *_a: app.wx.NO)
        dialog._act(_action(view, "Delete"))
        assert not any(c[0] == "session-delete" for c in calls)
        ended: list[int] = []
        monkeypatch.setattr(dialog, "EndModal", ended.append)
        dialog._act(_action(view, "Open"))
        _wait(lambda: bool(ended))
        assert dialog.chat_request == ("open", "b", "Two")
    finally:
        dialog.Destroy()


def test_loading_leaves_the_list_enabled_so_focus_stays_in_it(frame, cli, monkeypatch):
    answers, calls = cli
    answers["threads"] = [{"session_id": "a", "title": "One", "thread": True}]
    dialog = app.MuseAiDialog(frame, "chats", feature=features.open_view("chats"))
    try:
        assert dialog._busy and dialog.list.IsEnabled()
        # What a key could still reach does nothing until the work ends.
        dialog._start_action("Second", lambda: calls.append(["second"]), lambda _r: None)
        _wait(lambda: not dialog._busy)
        assert ["second"] not in calls
        focused: list[bool] = []
        monkeypatch.setattr(app.wx.Window, "FindFocus", staticmethod(lambda: dialog.more))
        monkeypatch.setattr(dialog.list, "SetFocus", lambda: focused.append(True))
        dialog._refresh()
        assert focused == [True]
        _wait(lambda: not dialog._busy)
    finally:
        dialog.Destroy()


def test_a_goal_without_a_description_is_not_edited_as_none(frame, cli, monkeypatch):
    answers, _calls = cli
    answers["goals.list"] = {"goals": []}
    shown: list[str] = []

    class Entry:
        def __init__(self, _parent, _message, _caption, value="", style=0):
            shown.append(value)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return app.wx.ID_OK

        def GetValue(self):
            return "Title"

    dialog = app.MuseAiDialog(frame, "goals")
    try:
        _wait(lambda: not dialog._busy)
        monkeypatch.setattr(app.wx, "TextEntryDialog", Entry)
        monkeypatch.setattr(dialog, "_start_action", lambda *_args: None)
        dialog._edit_goal({"goal_id": "g", "title": "T", "description": None})
        assert shown == ["T", ""]
    finally:
        dialog.Destroy()
