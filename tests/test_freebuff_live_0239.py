"""What driving FreeBuff 0.2.39 showed on 2026-12-25, kept from coming back."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest

import agent_backends as ab
import process_utils
from backend_workers import freebuff_worker
from backend_workers.freebuff_worker import FreebuffWorker

STATUS = " DeepSeek V4.1 Flash Fast • Balanced · ~\\p · /model to change · Chat: New chat"
COMPOSER = ["╭──────╮", "│  Enter a coding task or / for commands  │", "╰──────╯", STATUS]
LIVE = [
    {"id": "deepseek/fast", "key": "m-fast", "name": "DeepSeek V4.1 Flash Fast"},
    {"id": "upstage/solar", "key": "m-solar", "name": "Solar Mini 4.5"},
]


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    monkeypatch.setattr(ab.Path, "home", classmethod(lambda _cls: tmp_path))


def _worker(prompt="hello", **callbacks):
    heard: list[tuple[str, str]] = []
    names = ("on_session", "on_started", "on_complete", "on_failed")
    ignored = {name: (lambda *_: None) for name in names} | {"on_done": lambda: None}
    ignored["on_activity"] = lambda kind, text: heard.append((kind, text))
    worker = FreebuffWorker(prompt, None, ".", "default", **(ignored | callbacks))
    return worker, heard


# ----- what is typed -----


@pytest.mark.parametrize(
    "prompt, typed",
    [
        ("look at @notes.txt", "look at @notes.txt "),
        ("look at @notes.txt please", "look at @notes.txt please"),
        ("help", "help."),
        ("Exit", "Exit."),
        ("help me", "help me"),
        ("/review", "/review the current changes"),
        ("/review the tests", "/review the tests"),
        ("!git status", "Run this command and show me its output: git status"),
        ("!", "!"),
        ("plain words", "plain words"),
        ("", ""),
    ],
)
def test_a_message_the_composer_would_take_as_something_else_is_still_sent(prompt, typed):
    assert ab._freebuff_typed(prompt) == typed


# ----- a turn against a painted screen -----


def _run(monkeypatch, tmp_path, prompt, after, log=(), messages=None, first=None, opens=True):
    """Run one turn. ``after`` is what the terminal paints once it is given it.

    ``first`` is a screen shown before the composer, which a click leaves if ``opens``.
    """
    chat = tmp_path / "chat"
    chat.mkdir()
    (chat / "log.jsonl").write_text("")
    typed: list[str] = []
    frames = ["\r\n".join(first or COMPOSER)]

    class Terminal:
        pid = 0

        def write(self, text):
            typed.append(text)
            if text.startswith("\x1b[<") and opens:
                frames.append("\x1b[2J\x1b[H" + "\r\n".join(COMPOSER))
            if text != "\r":
                return
            frames.append("\x1b[2J\x1b[H" + "\r\n".join([*after, *COMPOSER]))
            (chat / "log.jsonl").write_text(
                "\n".join(json.dumps(m if isinstance(m, dict) else {"msg": m}) for m in log) + "\n"
            )
            if messages is not None:
                (chat / "chat-messages.json").write_text(json.dumps(messages))

        def terminate(self, force=False): ...

        def close(self, force=False): ...

    # The worker's own view of agent_backends, so nothing else sees the stand-ins.
    class Backends:
        find_backend_cli = staticmethod(lambda _b: "freebuff")
        set_freebuff_model = staticmethod(lambda _m: None)
        prewarm_freebuff = staticmethod(lambda *_a, **_k: None)

        def __getattr__(self, name):
            return getattr(ab, name)

    monkeypatch.setattr(freebuff_worker, "ab", Backends())
    monkeypatch.setattr(ab, "_take_freebuff_prewarm", lambda *_a: None)
    monkeypatch.setattr(ab, "_freebuff_chat_dirs", lambda _c: {})
    monkeypatch.setattr(ab, "_freebuff_chat_path", lambda _c, sid: chat if sid else None)
    monkeypatch.setattr(ab, "_freebuff_new_chat_path", lambda *_a: chat)
    monkeypatch.setattr(ab, "_freebuff_boot_ready", lambda *_a: True)
    monkeypatch.setattr(ab, "_FREEBUFF_COMMAND_SECONDS", 0.2)
    monkeypatch.setattr(ab, "_FREEBUFF_STARTUP_SILENCE_SECONDS", 0.6)

    def spawn(self, _args):
        self._pty = Terminal()
        return lambda _wait: frames.pop(0) if frames else ""

    monkeypatch.setattr(freebuff_worker.FreebuffWorker, "_spawn_pty", spawn)
    ends: list[tuple[str, str]] = []
    done = threading.Event()
    worker, heard = _worker(
        prompt,
        on_complete=lambda text: ends.append(("complete", text)),
        on_failed=lambda text: ends.append(("failed", text)),
        on_done=done.set,
    )
    worker.start()
    assert done.wait(20), "the turn never ended"
    return ends, heard, typed


def test_a_command_that_only_prints_ends_the_turn_with_what_it_printed(monkeypatch, tmp_path):
    after = ["│ an advertisement │", "  FreeBuff process diagnostics", "  - Version: 0.2.39"]
    ends, _heard, _typed = _run(monkeypatch, tmp_path, "/diagnostics", after)
    assert ends == [("complete", "FreeBuff process diagnostics\n- Version: 0.2.39")]


def test_a_command_that_prints_nothing_says_so(monkeypatch, tmp_path):
    ends, _heard, _typed = _run(monkeypatch, tmp_path, "/plan", [])
    assert ends[0][0] == "failed" and "/plan" in ends[0][1]


def test_a_message_nothing_picks_up_is_reported_not_waited_out(monkeypatch, tmp_path):
    ends, _heard, _typed = _run(monkeypatch, tmp_path, "hello", [])
    assert ends == [("failed", ab._FREEBUFF_REJOIN_MESSAGE)]


def test_the_services_own_error_is_what_is_heard(monkeypatch, tmp_path):
    said = "Your free session ended before this message was processed."
    messages = [
        {"id": "u", "variant": "user", "content": "hello"},
        {"id": "a", "variant": "ai", "blocks": [], "userError": said, "isComplete": True},
    ]
    ends, _heard, _typed = _run(
        monkeypatch, tmp_path, "hello", [], log=["Main prompt finished"], messages=messages
    )
    assert ends == [("failed", f"FreeBuff: {said}")]


def _ended(text, agent="main-agent"):
    return {"msg": f"End agent {agent} step 1", "data": {"agentId": agent, "fullResponse": text}}


@pytest.mark.parametrize("saved", ["Yes.\n\nReleased as `", "", None])
def test_an_answer_whose_last_save_failed_is_completed_from_the_log(monkeypatch, tmp_path, saved):
    whole = "Yes.\n\nReleased as `v1`.\n\n- One\n- Two"
    blocks = [{"type": "text", "content": text} for text in ("I will release it.", saved) if text]
    messages = [{"id": "a", "variant": "ai", "blocks": blocks}]
    log = [_ended("I will release it."), _ended(whole), _ended("aside", "helper")]
    ends, _heard, _typed = _run(
        monkeypatch,
        tmp_path,
        "hello",
        [],
        log=[*log, "Main prompt finished"],
        messages=messages if saved is not None else None,
    )
    assert ends == [("complete", whole if saved is None else f"I will release it.\n\n{whole}")]


def test_a_growing_log_does_not_open_the_chat_file_again(monkeypatch, tmp_path):
    """Opened then, it stops FreeBuff replacing it with the finished answer."""
    messages = [{"id": "a", "variant": "ai", "blocks": [{"type": "text", "content": "Done."}]}]
    reads = []
    snapshot = ab._freebuff_chat_snapshot
    status = ab._freebuff_run_status

    def grow(chat, offset=0):
        if len(checks) < 3:
            checks.append(1)
            with (chat / "log.jsonl").open("a") as handle:
                handle.write(json.dumps({"msg": "Start agent"}) + "\n")
            return ""
        return status(chat, offset)

    checks: list[int] = []
    monkeypatch.setattr(ab, "_freebuff_run_status", grow)
    monkeypatch.setattr(
        ab, "_freebuff_chat_snapshot", lambda chat: reads.append(1) or snapshot(chat)
    )
    log = ["Start agent main step 1", "Main prompt finished"]
    ends, _heard, _typed = _run(monkeypatch, tmp_path, "hello", [], log=log, messages=messages)
    assert ends == [("complete", "Done.")]
    assert len(checks) == 3
    # The empty chat before the message, then the one save.
    assert len(reads) <= 2


# ----- what is read -----


def test_only_what_was_never_read_is_read_at_the_end():
    answer = (
        "Here is code.\n\n```python\nprint(1)\n```\n\n| Name | Value |\n|---|---|\n| a | b |\n\n"
        "See [the docs](https://example.com). Done."
    )
    heard = "Replying with the Markdown requested.\nHere is code.\n// python\nprint(1)"
    assert ab._unspoken_parts(heard, answer) == [
        "| Name | Value |\n|---|---|\n| a | b |\n\nSee [the docs](https://example.com). Done."
    ]
    assert ab._unspoken_parts(heard + "\nSee the docs. Done.", answer) == [
        "| Name | Value |\n|---|---|\n| a | b |"
    ]


def test_an_answer_named_in_the_progress_line_is_still_read():
    assert ab._unspoken_parts("Replying with the single word pong.", "pong") == ["pong"]


def test_a_paragraph_read_halfway_is_finished_not_restarted():
    assert ab._unspoken_parts("Checking.\nIt rains.", "It rains. It stops.") == ["It stops."]


def test_a_table_and_the_scroll_bar_are_not_read_off_the_screen():
    worker, _ = _worker()
    bar = " " * 40 + "█"
    lines = [
        "   hello",
        "  One line." + bar,
        "  ┌───┬───┐" + bar,
        "  │ a │ b │" + bar,
        "  └───┴───┘",
    ]
    assert worker._freebuff_sections("\n".join(lines + COMPOSER)) == ("", "One line.")


def test_an_answer_under_reasoning_at_the_top_of_the_screen_is_not_reasoning():
    worker, _ = _worker()
    text = ab._screen_text(
        ["", "  • Thinking", "    Count.", "", "  1 item", "  2 item", *COMPOSER, ""]
    )
    assert worker._freebuff_sections(text) == ("Count.", "1 item\n2 item")


# ----- the model -----


def test_models_are_matched_to_the_accounts_list_by_freebuffs_own_digest():
    # The digest FreeBuff's server sent for this id.
    assert ab._freebuff_model_digest("deepseek/deepseek-v4-flash") == "1e303ac563a6f9cc"
    rows = [
        {
            "key": "m-1",
            "displayName": "One",
            "access": "open",
            "legacyDigests": [ab._freebuff_model_digest("a/one")],
        },
        {
            "key": "m-2",
            "displayName": "Two",
            "access": "open",
            "legacyDigests": [ab._freebuff_model_digest("a/two")],
        },
        {
            "key": "m-3",
            "displayName": "Paid",
            "access": "locked",
            "legacyDigests": [ab._freebuff_model_digest("a/paid")],
        },
        {"key": "m-4", "displayName": "Unknown", "access": "open"},
        "not a row",
    ]
    found = ab._freebuff_match_models(
        {"rows": rows, "recommendedKey": "m-2"}, ["a/one", "a/two", "a/paid"]
    )
    assert [entry["id"] for entry in found] == ["a/two", "a/one"]
    assert ab._freebuff_match_models({"rows": None}, ["a/one"]) == []


def test_choosing_a_model_writes_the_key_freebuff_goes_by(monkeypatch, fake_home, tmp_path):
    settings = tmp_path / ".config" / "manicode" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"adsEnabled": True, "freebuffModelKey": "m-fast"}))
    monkeypatch.setattr(ab, "_freebuff_live_models", lambda *_a, **_k: LIVE)

    ab.set_freebuff_model("upstage/solar")
    saved = json.loads(settings.read_text())
    assert (saved["freebuffModel"], saved["freebuffModelKey"]) == ("upstage/solar", "m-solar")
    assert saved["adsEnabled"] is True

    ab.set_freebuff_model("other/unlisted")
    assert "freebuffModelKey" not in json.loads(settings.read_text())


def test_a_closed_terminals_session_does_not_bring_its_model_back(fake_home, tmp_path):
    folder = tmp_path / ".config" / "manicode"
    folder.mkdir(parents=True)
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()

    def record(name, model, owner):
        path = folder / f"freebuff-live-{name}.json"
        path.write_text(json.dumps({"model": model, "ownerPid": owner}))
        return path

    old = record("1", "m-solar", ended.pid)
    same = record("2", "m-fast", ended.pid)
    running = record("3", "m-solar", os.getpid())
    ab._forget_freebuff_sessions("m-fast")
    assert (old.exists(), same.exists(), running.exists()) == (False, True, True)


def test_a_process_is_known_to_run_until_it_ends():
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert process_utils.process_running(child.pid)
    child.communicate(b"\n")
    assert not process_utils.process_running(child.pid)


def test_a_model_no_longer_offered_gives_way_to_the_recommended_one(monkeypatch):
    monkeypatch.setattr(ab, "_freebuff_live_models", lambda *_a, **_k: LIVE)
    assert ab._freebuff_launch_model("z-ai/gone") == "deepseek/fast"
    assert ab._freebuff_launch_model("upstage/solar") == "upstage/solar"
    monkeypatch.setattr(ab, "_freebuff_live_models", lambda *_a, **_k: [])
    assert ab._freebuff_launch_model("z-ai/gone") == "z-ai/gone"


def test_a_swap_inside_one_family_is_said_when_the_name_is_known(monkeypatch):
    listed = [{"id": "deepseek/slow", "key": "m-slow", "name": "DeepSeek V4.1 Flash"}, *LIVE]
    monkeypatch.setattr(ab, "_freebuff_live_models", lambda *_a, **_k: listed)
    monkeypatch.setattr(ab, "_freebuff_model_told", ("", ""))
    worker, heard = _worker(model="deepseek/fast")
    worker._tell_swapped_model(STATUS)
    assert heard == []
    worker._model = "deepseek/slow"
    worker._tell_swapped_model(STATUS)
    assert len(heard) == 1 and "DeepSeek V4.1 Flash Fast" in heard[0][1]


def test_an_unreachable_list_keeps_the_last_one_and_is_not_asked_every_turn(monkeypatch):
    asked = []
    monkeypatch.setattr(ab, "_freebuff_get", lambda path, _t: asked.append(path))
    monkeypatch.setattr(ab, "_freebuff_live_cache", (0.0, LIVE))
    assert ab._freebuff_live_models() == LIVE
    assert ab._freebuff_live_models() == LIVE
    assert len(asked) == 1


# ----- the project folder screen -----

FOLDERS = [
    "      Navigate to your project folder and press Open.",
    "│ 📁   Open source   │",
    "│ Open │",
    "                 ┌────────┐",
    "  ~              │  Open  │",
    "                 └────────┘",
]


def test_the_folder_screen_of_a_home_folder_is_opened_by_its_button(monkeypatch, tmp_path):
    """No key presses Open, so every message sent from the home folder was lost."""
    ends, _heard, typed = _run(
        monkeypatch,
        tmp_path,
        "hello",
        [],
        log=[_ended("Hi."), "Main prompt finished"],
        first=FOLDERS,
    )
    assert ends == [("complete", "Hi.")]
    assert typed[0] == "\x1b[<0;22;5M\x1b[<0;22;5m"
    assert len([text for text in typed if text.startswith("\x1b[<")]) == 1


def test_a_folder_screen_that_will_not_open_is_said_at_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ab, "_FREEBUFF_FOLDER_PATIENCE_SECONDS", 0.2)
    ends, _heard, _typed = _run(monkeypatch, tmp_path, "hello", [], first=FOLDERS, opens=False)
    assert ends == [("failed", ab._FREEBUFF_FOLDER_MESSAGE)]


def test_an_open_button_anywhere_else_is_left_alone():
    assert ab._freebuff_open_click(["│  Open  │", *COMPOSER]) == ""
