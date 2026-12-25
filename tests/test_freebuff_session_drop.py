"""Two ways FreeBuff 0.0.168 loses a message without ever saying so.

The first was found on a real welcome screen: the release stopped drawing the
``›`` focus marker its predecessor used, so the adapter's reader found no
focused row, never trusted the highlight it could not see, pressed Enter on
the recommended card regardless, and ran the turn on GPT-5.6 Luna when GLM
5.3 Flash had been chosen. The welcome screen in ``V168_WELCOME`` below is
that screen, captured from the release itself.

The second was found in the release's own logs: a brand-new chat whose first
line reads "Freebuff session over; holding queued messages until rejoin".
The CLI stays up and paints its composer, the message is accepted, and
nothing ever answers it. On screen there is nothing to see, so the turn sat
for its whole hour. The chat log is the only place the drop is written down.
"""

from __future__ import annotations

from backend_workers.freebuff_worker import FreebuffWorker
import agent_backends
import json
import pytest
from agent_backends import (
    _freebuff_picker_options,
    _freebuff_run_status,
)

CATALOG = [
    "z-ai/glm-5.3-flash",
    "openai/gpt-5.6-luna",
    "deepseek/deepseek-v4-flash",
    "mimo/mimo-v2.5",
    "upstage/solar-pro4",
]

# FreeBuff 0.0.168's welcome screen, captured live on darwin-arm64. Five
# model cards, no ``›`` anywhere, and the highlight sitting on the first card.
V168_WELCOME = """
Start coding for free   5 day streak  ●●●●●○○
┌───────────────────────────────────────────────────────────────────────────┐
│   GPT-5.6 Luna             Strong all-around · Reasoning: high · Images   │
└───────────────────────────────────────────────────────────────────────────┘
UNLIMITED
┌───────────────────────────────────────────────────────────────────────────┐
│   DeepSeek V4 Flash 07/31  Smart & Fast · Reasoning: high · NEW           │
│                       May use data for AI training                        │
└───────────────────────────────────────────────────────────────────────────┘
┌───────────────────────────────────────────────────────────────────────────┐
│   GLM 5.3 Flash            Deep reasoning · Reasoning: max · Images · NEW │
└───────────────────────────────────────────────────────────────────────────┘
┌───────────────────────────────────────────────────────────────────────────┐
│   MiMo 2.5                 Balanced · Images                              │
└───────────────────────────────────────────────────────────────────────────┘
┌───────────────────────────────────────────────────────────────────────────┐
│   Solar Pro 4              Limited-time trial · TEST                      │
└───────────────────────────────────────────────────────────────────────────┘
FREE · today 0 of 4 · week 0.2 of 14 · month 0.2 of 40
↑  Show fewer
╭─────────────────────────────────────────────────────────────────────────╮╭─────────────────────────────────────────────────────────────────────────╮
│ Your AI Agent's Data Layer, Built on MongoDB Atlas                    Ad ││ Measure Developer Productivity and AI Impact                          Ad │
╰─────────────────────────────────────────────────────────────────────────╯╰─────────────────────────────────────────────────────────────────────────╯
""".strip()

# The same screen as the previous release painted it: a marker on the third
# card instead of nothing at all.
V167_WELCOME = V168_WELCOME.replace("│   GLM 5.3 Flash  ", "│ › GLM 5.3 Flash  ")

# 0.0.168 says this under the cards: the expanded list is already on screen,
# so there is no "See all models" entry to open before navigating.
assert "Show fewer" in V168_WELCOME

READY = "Describe your task"
WORKING = "do the work\nHere is the answer.\nEsc to stop"
# Once the turn is over the screen holds the exchange above the composer.
DONE = "do the work\nHere is the answer.\nDescribe your task"

# FreeBuff's TUI repaints: every frame clears what was on screen before it.
# Feeding bare text instead would let "Esc to stop" pile up forever and the
# turn would never be seen to end. Lines are joined with \r\n as a terminal
# really receives them: a bare \n moves down without returning the carriage,
# and every line after the first would paint one column too far right until
# the cards wrap and fragment.
_FRAME_PREFIX = "\x1b[2J\x1b[H"


def _frame(text: str) -> str:
    return _FRAME_PREFIX + text.replace("\n", "\r\n") + "\r\n"


REJOIN_LOG = (
    '{"level":"INFO","msg":"[chat-runtime] Freebuff session over; '
    'holding queued messages until rejoin"}\n'
)


@pytest.mark.parametrize(
    "quoted_event",
    ["Main prompt finished", "Agent run cancelled by user", "session over"],
)
def test_prompt_and_answer_text_cannot_end_a_turn(tmp_path, quoted_event):
    log = tmp_path / "log.jsonl"
    log.write_text(
        json.dumps({"msg": "Sending message", "data": {"prompt": quoted_event}}) + "\n",
        encoding="utf-8",
    )
    assert _freebuff_run_status(tmp_path) == ""


def test_a_boot_with_only_the_drop_line_is_not_ready(tmp_path):
    """0.2.26 writes "session over" at boot and no reconnection line at all."""
    (tmp_path / "log.jsonl").write_text(REJOIN_LOG, encoding="utf-8")
    assert not agent_backends._freebuff_boot_ready(".", {}, tmp_path, 0)


def test_a_boot_that_reached_the_fingerprint_is_ready(tmp_path):
    """The fingerprint line is the last boot milestone both releases write.

    Measured live against 0.2.26: keystrokes sent 1.4 seconds after launch
    (before it) vanish; the same send after it is answered. Older boots gain
    "Reconnection detected" a moment later, which also releases the hold.
    """
    (tmp_path / "log.jsonl").write_text(
        REJOIN_LOG + json.dumps({"msg": "Enhanced CLI fingerprint generated successfully"}) + "\n",
        encoding="utf-8",
    )
    assert agent_backends._freebuff_boot_ready(".", {}, tmp_path, 0)


LEGACY_BOOT = [
    "Enhanced CLI fingerprinting failed, using legacy fallback",
    "Legacy fingerprint generated successfully as fallback",
    "[chat-runtime] Freebuff session over; holding queued messages until rejoin",
]


def test_a_boot_on_the_fallback_fingerprint_is_ready(tmp_path):
    """Measured on 0.2.39 with the machine ID unreadable, in this order.

    The fallback is quick, so the boot's own "session over" lands after it.
    Neither line may hold the message, and that one is not a drop.
    """
    log = tmp_path / "log.jsonl"
    log.write_text("".join(json.dumps({"msg": m}) + "\n" for m in LEGACY_BOOT), encoding="utf-8")
    assert agent_backends._freebuff_boot_ready(".", {}, tmp_path, 0)
    assert _freebuff_run_status(tmp_path) == ""
    with log.open("a", encoding="utf-8") as handle:
        handle.write(REJOIN_LOG)
    assert _freebuff_run_status(tmp_path) == "disconnected"


def test_a_launch_with_no_chat_yet_is_not_ready(monkeypatch):
    """The chat is created when the terminal starts; none yet means booting.

    Taking a missing chat as ready was the hole a 1.4-second send fell
    through: the composer was already painted, the runtime behind it was
    not, and the message was lost with nothing in the log to show for it.
    """
    monkeypatch.setattr(agent_backends, "_freebuff_new_chat_log", lambda *_a: None)
    assert not agent_backends._freebuff_boot_ready(".", {}, None, 0)


def test_quoted_reconnection_cannot_release_a_held_message(tmp_path):
    (tmp_path / "log.jsonl").write_text(
        REJOIN_LOG
        + json.dumps({"msg": "Diagnostic", "data": {"text": "Reconnection detected"}})
        + "\n",
        encoding="utf-8",
    )
    assert not agent_backends._freebuff_boot_ready(".", {}, tmp_path, 0)


def test_partial_log_line_cannot_complete_a_turn(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"msg":"Main prompt finished"', encoding="utf-8")
    assert _freebuff_run_status(tmp_path) == ""
    with log.open("a", encoding="utf-8") as handle:
        handle.write("}\n")
    assert _freebuff_run_status(tmp_path) == "complete"


def test_prompt_preview_in_event_name_is_not_a_disconnect(tmp_path):
    (tmp_path / "log.jsonl").write_text(
        json.dumps({"msg": "Start agent base step 1 (abc - Prompt: session over)"}) + "\n",
        encoding="utf-8",
    )
    assert _freebuff_run_status(tmp_path) == ""


def test_the_v168_welcome_screen_is_read_without_a_focus_marker():
    """No ``›`` anywhere: the first card is where the highlight starts."""
    options, focused = _freebuff_picker_options(V168_WELCOME, CATALOG)

    assert focused == 0
    assert options[0] == "openai/gpt-5.6-luna"
    assert "z-ai/glm-5.3-flash" in options


def test_a_welcome_screen_that_still_draws_the_marker_keeps_using_it():
    """A release that marks the focus is read from the marker, not from the
    top: here the marker sits on the third painted card and wins over the
    first-card reading the marker-less screen falls back to."""
    options, focused = _freebuff_picker_options(V167_WELCOME, CATALOG)

    assert options[focused] == "z-ai/glm-5.3-flash"
    assert focused == 2


def test_a_degraded_catalog_does_not_guess_where_the_focus_is():
    """Five cards are painted but only one model is known, so the matched
    row need not be where the highlight is: no position is guessed at all."""
    options, focused = _freebuff_picker_options(V168_WELCOME, ["z-ai/glm-5.3-flash"])

    assert options == ["z-ai/glm-5.3-flash"]
    assert focused == -1


def test_a_catalog_that_lost_a_later_model_still_finds_the_focus():
    """The highlight starts on the first card regardless of how many models
    the catalog knows, so a cache that missed one of the later cards — the
    state a real installation was found in — still knows where the focus is."""
    missing_deepseek = [m for m in CATALOG if m != "deepseek/deepseek-v4-flash"]
    options, focused = _freebuff_picker_options(V168_WELCOME, missing_deepseek)

    assert focused == 0
    assert options[focused] == "openai/gpt-5.6-luna"


def test_a_catalog_that_lost_the_first_model_reports_no_focus():
    """The rule names the first card's row only when that row was matched;
    a catalog without the recommended model cannot say where the highlight
    is, and guessing would send the message to some other model."""
    missing_luna = [m for m in CATALOG if m != "openai/gpt-5.6-luna"]
    options, focused = _freebuff_picker_options(V168_WELCOME, missing_luna)

    assert focused == -1
    assert "z-ai/glm-5.3-flash" in options


class _Turn:
    def __init__(self):
        self.activity: list[tuple[str, str]] = []
        self.completed: list[str] = []
        self.failures: list[str] = []


def _worker(turn: _Turn, model: str = "") -> FreebuffWorker:
    return FreebuffWorker(
        "do the work",
        None,
        ".",
        "default",
        model=model,
        on_session=lambda _s: None,
        on_started=lambda: None,
        on_activity=lambda kind, text: turn.activity.append((kind, text)),
        on_complete=turn.completed.append,
        on_failed=turn.failures.append,
        on_done=lambda: None,
    )


def _stub_cli(monkeypatch):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(agent_backends, "set_freebuff_model", lambda _model: None)


def _dead_terminal(worker: FreebuffWorker):
    """A terminal that ends its stream the moment it is read."""

    def spawn(_args):
        def read(_timeout):
            return ""

        worker._stream_ended.set()
        return read

    return spawn


def test_a_terminal_that_dies_over_a_dropped_session_says_so(monkeypatch, tmp_path):
    """EOF before any prompt, and a new chat logging the drop: the log wins."""
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    chat = tmp_path / "chat-drop"
    chat.mkdir()
    (chat / "log.jsonl").write_text(REJOIN_LOG, encoding="utf-8")
    polls = {"n": 0}

    def dirs(_cwd):
        polls["n"] += 1
        return {} if polls["n"] == 1 else {"chat-drop": 1.0}

    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", dirs)
    monkeypatch.setattr(agent_backends, "_freebuff_chat_path", lambda _cwd, _sid: chat)
    worker._write = lambda _text: True
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(_dead_terminal(worker)))

    worker._do_run()

    assert turn.failures, turn.completed
    assert turn.failures[0] == agent_backends._FREEBUFF_REJOIN_MESSAGE, turn.failures


def test_an_ordinary_death_still_reports_its_own_words(monkeypatch):
    """No new chat, no drop logged: the launch-failure reading stands."""
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {})
    worker._write = lambda _text: True
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(_dead_terminal(worker)))

    worker._do_run()

    assert turn.failures == [
        "FreeBuff's terminal closed before it was ready for a prompt, "
        "without saying why. Check that FreeBuff runs in a terminal, then "
        "try again."
    ], turn.failures


def test_a_silent_welcome_screen_over_a_dropped_session_does_not_wait(monkeypatch, tmp_path):
    """The composer never arrives and nothing ever dies: the log still ends
    the wait instead of the two-minute silence or the hour."""
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    chat = tmp_path / "chat-drop"
    chat.mkdir()
    (chat / "log.jsonl").write_text(REJOIN_LOG, encoding="utf-8")
    polls = {"n": 0}

    def dirs(_cwd):
        polls["n"] += 1
        return {} if polls["n"] == 1 else {"chat-drop": 1.0}

    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", dirs)
    monkeypatch.setattr(agent_backends, "_freebuff_chat_path", lambda _cwd, _sid: chat)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_STARTUP_SILENCE_SECONDS", 0.2)

    def spawn(_args):
        def read(_timeout):
            return ""

        return read

    worker._write = lambda _text: True
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(spawn))

    worker._do_run()

    assert turn.failures, turn.completed
    assert turn.failures[0] == agent_backends._FREEBUFF_REJOIN_MESSAGE, turn.failures


def test_a_welcome_turn_still_reaches_its_answer(monkeypatch):
    """The whole happy path on the marker-less screen: accept the recommended
    card, send, read the answer."""
    turn = _Turn()
    worker = _worker(turn, model="openai/gpt-5.6-luna")
    _stub_cli(monkeypatch)
    _stub_boot_ready(monkeypatch, lambda: True)
    monkeypatch.setattr(
        agent_backends,
        "freebuff_model_options",
        lambda: (list(CATALOG), CATALOG[0], ""),
    )
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {})
    state = {"sent": False, "enters": 0, "downs": 0, "phase": 0}

    def write(text):
        if text == "\x1b[200~do the work\x1b[201~":
            state["sent"] = True
        if text == "\r":
            state["enters"] += 1
        if text == "\x1b[B":
            state["downs"] += 1
        return True

    def spawn(_args):
        def read(timeout):
            if timeout == 0:
                return ""  # nothing is pending between frames
            if not state["sent"]:
                if state["enters"] == 0:
                    return _frame(V168_WELCOME)
                return _frame(READY)
            state["phase"] += 1
            return _frame(WORKING) if state["phase"] <= 5 else _frame(DONE)

        return read

    worker._write = write
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(spawn))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)

    worker._do_run()

    assert turn.completed == ["Here is the answer."], turn.failures
    assert turn.failures == []
    assert state["enters"] == 2, state  # picker Enter, then the send's Enter
    assert state["downs"] == 0, state  # no "See all models" step on 0.0.168


def test_the_chosen_model_is_reached_on_the_marker_less_screen(monkeypatch):
    """GLM chosen, Luna recommended and focused: one Down to GLM, one Enter."""
    turn = _Turn()
    worker = _worker(turn, model="z-ai/glm-5.3-flash")
    _stub_cli(monkeypatch)
    _stub_boot_ready(monkeypatch, lambda: True)
    monkeypatch.setattr(
        agent_backends,
        "freebuff_model_options",
        lambda: (list(CATALOG), CATALOG[0], ""),
    )
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {})
    state = {"sent": False, "enters": 0, "downs": 0, "phase": 0}

    def write(text):
        if text == "\x1b[200~do the work\x1b[201~":
            state["sent"] = True
        if text == "\r":
            state["enters"] += 1
        if text == "\x1b[B":
            state["downs"] += 1
        return True

    def spawn(_args):
        def read(timeout):
            if timeout == 0:
                return ""  # nothing is pending between frames
            if not state["sent"]:
                if state["enters"] == 0:
                    return _frame(V168_WELCOME)
                return _frame(READY)
            state["phase"] += 1
            return _frame(WORKING) if state["phase"] <= 5 else _frame(DONE)

        return read

    worker._write = write
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(spawn))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)

    worker._do_run()

    assert state["downs"] == 2, state  # Luna is focused; GLM is two rows down
    assert state["enters"] == 2, state  # picker Enter, then the send's Enter
    assert turn.completed == ["Here is the answer."], turn.failures


def test_a_dropped_session_logged_mid_turn_gets_patience_then_ends_the_turn(monkeypatch, tmp_path):
    """A resumed chat that logs the drop mid-turn is watched for a moment —
    the session can rejoin on its own — and only a drop that outlasts the
    patience ends the turn."""
    turn = _Turn()
    worker = _worker(turn, model="z-ai/glm-5.3-flash")
    _stub_cli(monkeypatch)
    monkeypatch.setattr(
        agent_backends,
        "freebuff_model_options",
        lambda: (list(CATALOG), CATALOG[0], ""),
    )
    chat = tmp_path / "chat"
    chat.mkdir()
    (chat / "log.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {"chat": 1.0})
    monkeypatch.setattr(agent_backends, "_freebuff_chat_path", lambda _cwd, _sid: chat)
    monkeypatch.setattr(agent_backends, "_freebuff_answer_id", lambda _p: "")
    monkeypatch.setattr(agent_backends, "_freebuff_chat_snapshot", lambda _p: ("", "", "", []))
    state = {"sent": False, "phase": 0}

    def stamp(_path):
        return (state["phase"],)

    def run_status(_chat_path, _offset=0):
        text = (chat / "log.jsonl").read_text(encoding="utf-8")
        return "disconnected" if "session over" in text else ""

    monkeypatch.setattr(agent_backends, "_freebuff_chat_stamp", stamp)
    monkeypatch.setattr(agent_backends, "_freebuff_run_status", run_status)

    def write(_text):
        state["sent"] = True
        return True

    def spawn(_args):
        def read(_timeout):
            if not state["sent"]:
                (chat / "log.jsonl").write_text(
                    '{"msg":"Enhanced CLI fingerprint generated successfully"}\n', encoding="utf-8"
                )
                return READY
            state["phase"] += 1
            if state["phase"] == 5:
                (chat / "log.jsonl").write_text(REJOIN_LOG, encoding="utf-8")
            return WORKING

        return read

    worker._write = write
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(spawn))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_DROP_PATIENCE_SECONDS", 0.05)

    worker._do_run()

    assert turn.failures, turn.completed
    assert turn.failures[0] == agent_backends._FREEBUFF_REJOIN_MESSAGE, turn.failures


def test_the_run_status_reader_still_recognises_an_ordinary_turn(tmp_path):
    """The drop is read out of the same log the complete/cancelled statuses
    come from, and none of the older readings moved."""
    chat = tmp_path / "chat"
    chat.mkdir()

    assert _freebuff_run_status(None) == ""
    assert _freebuff_run_status(chat) == ""

    (chat / "log.jsonl").write_text('{"msg":"Main prompt finished"}\n', encoding="utf-8")
    assert _freebuff_run_status(chat) == "complete"

    (chat / "log.jsonl").write_text('{"msg":"Agent run cancelled by user"}\n', encoding="utf-8")
    assert _freebuff_run_status(chat) == "cancelled"

    (chat / "log.jsonl").write_text(REJOIN_LOG, encoding="utf-8")
    assert _freebuff_run_status(chat) == "disconnected"


def _hold_turn_state():
    """State shared by the boot-hold tests."""
    return {"sent": False, "phase": 0}


def _hold_spawn(worker, state):
    """A fake terminal that paints a ready composer until the message is
    typed, then the working and done frames. The composer is up the whole
    time the hold is deciding — that is the point of the hold: 0.0.168
    paints it before the boot behind it is finished."""

    def write(text):
        if text == "\x1b[200~do the work\x1b[201~":
            state["sent"] = True
        return True

    worker._write = write

    def spawn(_args):
        def read(timeout):
            if timeout == 0:
                return ""  # nothing is pending between frames
            if not state["sent"]:
                return _frame(READY)
            state["phase"] += 1
            return _frame(WORKING) if state["phase"] <= 5 else _frame(DONE)

        return read

    return spawn


def _stub_boot_ready(monkeypatch, ready):
    """Stand in for the boot readiness check, which reads the chat's own log
    on a real run; ``ready`` says what that log would show."""
    monkeypatch.setattr(
        agent_backends,
        "_freebuff_boot_ready",
        lambda *_args: ready(),
    )
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {})
    monkeypatch.setattr(agent_backends, "_freebuff_chat_path", lambda _cwd, _sid: None)


def test_the_message_is_held_until_the_boot_reconnects(monkeypatch):
    """0.0.168 paints its composer before its runtime has reconnected, and a
    message given to that composer is lost silently. The composer being up
    therefore does not mean the message goes in: it is held, said out loud,
    and sent the moment the boot's reconnection is seen."""
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    state = _hold_turn_state()
    checks = {"n": 0}

    def reconnects_after_a_moment():
        # The reconnection line lands a beat after the composer: a few
        # readiness checks say no before the log finally says yes.
        checks["n"] += 1
        return checks["n"] > 3

    _stub_boot_ready(monkeypatch, reconnects_after_a_moment)
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(_hold_spawn(worker, state)))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)

    worker._do_run()

    assert turn.completed == ["Here is the answer."], turn.failures
    assert turn.failures == []
    assert any("holding the message" in text for _kind, text in turn.activity), turn.activity


def test_a_boot_the_log_never_finishes_is_sent_anyway(monkeypatch):
    """The composer is up, so an unknown log wording must not lose the message."""
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    state = _hold_turn_state()
    _stub_boot_ready(monkeypatch, lambda: False)
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(_hold_spawn(worker, state)))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_BOOT_HOLD_SECONDS", 0.1)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)

    worker._do_run()

    assert turn.completed == ["Here is the answer."], turn.failures
    assert any("holding the message" in text for _kind, text in turn.activity), turn.activity


def test_a_message_sent_anyway_and_never_picked_up_says_so(monkeypatch):
    turn = _Turn()
    worker = _worker(turn)
    _stub_cli(monkeypatch)
    _stub_boot_ready(monkeypatch, lambda: False)
    worker._write = lambda _text: True
    monkeypatch.setattr(
        FreebuffWorker,
        "_spawn_pty",
        staticmethod(lambda _args: lambda wait: _frame(READY) if wait else ""),
    )
    monkeypatch.setattr(agent_backends, "_FREEBUFF_BOOT_HOLD_SECONDS", 0.05)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_STARTUP_SILENCE_SECONDS", 0.2)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 20)

    worker._do_run()

    assert turn.failures == [agent_backends._FREEBUFF_REJOIN_MESSAGE], turn.completed


# 0.2.39, mid-turn: the composer's placeholder changes while a task runs, and a
# status line sits under it.
V239_WORKING = """
  do the work

  Here is the answer.

 thinking...  2s                                          ■ Esc
╭──────────────────────────────────────────────────────────────╮
│  ▍Add to the current task (/ for commands)                   │
╰──────────────────────────────────────────────────────────────╯
 DeepSeek V4.1 Flash Fast • Balanced · ~\\project · /model to change · Chat: New chat
 ← for history · ? for help
""".strip("\n")


def test_the_status_line_under_the_composer_is_not_the_answer():
    assert _worker(_Turn())._freebuff_sections(V239_WORKING) == ("", "Here is the answer.")


def test_a_model_freebuff_swapped_is_said_once(monkeypatch):
    monkeypatch.setattr(agent_backends, "_freebuff_model_told", ("", ""))
    turn = _Turn()
    for model in ("deepseek/deepseek-v4-flash", "z-ai/glm-5.3-flash", "z-ai/glm-5.3-flash"):
        _worker(turn, model)._tell_swapped_model(V239_WORKING)
    assert turn.activity == [
        (
            "notice",
            "FreeBuff is using DeepSeek V4.1 Flash Fast, not z-ai/glm-5.3-flash. "
            "It keeps one model for a whole session, and drops models between releases.",
        )
    ]


def test_a_normal_boot_does_not_hold_the_message(monkeypatch):
    """The line the hold watches for — "session over" — is also the first
    line of every healthy boot, answered within a second by "Reconnection
    detected". A boot like that sends straight away, with no hold notice."""
    turn = _Turn()
    worker = _worker(turn, model="z-ai/glm-5.3-flash")
    _stub_cli(monkeypatch)
    state = _hold_turn_state()
    _stub_boot_ready(monkeypatch, lambda: True)  # the reconnection is in the log
    monkeypatch.setattr(
        agent_backends,
        "freebuff_model_options",
        lambda: (list(CATALOG), CATALOG[0], ""),
    )
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(_hold_spawn(worker, state)))
    monkeypatch.setattr(agent_backends, "_FREEBUFF_TURN_SECONDS", 60)

    worker._do_run()

    assert turn.completed == ["Here is the answer."], turn.failures
    assert turn.failures == []
    assert not any("holding the message" in text for _kind, text in turn.activity)
