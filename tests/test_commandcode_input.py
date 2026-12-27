"""Queue and steering use the GUI's drained turn boundary, including late Enter."""

import queue
import threading
from types import MethodType, SimpleNamespace

import pytest

import blindpilot_app as app
import commandcode_backend
from test_send_race import _DeadWorker, _panel


def panel(backend=app.BACKEND_COMMANDCODE):
    tab = _panel()
    tab._session_backend = backend
    tab.selected_backend = lambda: backend
    tab._pending_messages = []
    tab._queue_paused = False
    tab._cli_effort = "high"
    tab.sent = []
    for name in (
        "_on_send",
        "_on_steer",
        "_queue_message",
        "_send_queued_message",
        "_commandcode_command",
        "_ask_commandcode_commands",
        "_commandcode_commands_known",
    ):
        setattr(tab, name, MethodType(getattr(app.SessionPanel, name), tab))
    tab._backend_uploads_attachments = lambda: False
    tab._build_send_text = MethodType(app.SessionPanel._build_send_text, tab)

    def launch(text, backend, extra):
        tab.sent.append((text, tab._session_id, backend, extra))
        tab._worker = _DeadWorker()

    tab._launch_turn = launch
    return tab


def finish(tab):
    app.SessionPanel._on_worker_finished(tab)


@pytest.mark.parametrize("backend", [app.BACKEND_COMMANDCODE, app.BACKEND_FREEBUFF])
def test_enter_in_completion_gap_queues_instead_of_overlapping(backend):
    tab = panel(backend)
    first = tab._worker
    tab._on_send()
    assert tab._worker is first
    assert tab.sent == []
    assert tab.prompt.GetValue() == ""
    assert len(tab._pending_messages) == 1
    finish(tab)
    assert tab.sent[0][:2] == ("the second question", "session-1")


def test_multiple_followups_keep_order_attachments_and_unsent_draft():
    tab = panel()
    tab._attachments = ["file one.txt"]
    tab._on_send()
    tab.prompt.SetValue("third question")
    tab._on_send()
    tab.prompt.SetValue("draft still being written")
    tab._attachments = ["draft.txt"]
    finish(tab)
    assert "file one.txt" in tab.sent[0][0]
    assert "draft.txt" not in tab.sent[0][0]
    assert tab.prompt.GetValue() == "draft still being written"
    assert tab._attachments == ["draft.txt"]
    assert len(tab._pending_messages) == 1
    finish(tab)
    assert tab.sent[1][0] == "third question"
    assert tab._pending_messages == []


@pytest.mark.parametrize("backend", [app.BACKEND_COMMANDCODE, app.BACKEND_FREEBUFF])
def test_steering_stops_once_and_waits_for_done_before_resuming(backend):
    tab = panel(backend)
    tab._worker.is_alive = lambda: True
    stopped = []
    tab._on_stop = lambda: (stopped.append(True), setattr(tab, "_stopping", True))
    tab._finish_stopped_turn = lambda: None
    tab.prompt.SetValue("ordinary followup")
    tab._on_send()
    tab.prompt.SetValue("use the other approach")
    tab._on_steer()
    assert stopped == [True]
    assert not tab.sent
    finish(tab)
    assert tab.sent[0][:2] == ("use the other approach", "session-1")
    assert tab._pending_messages[0][0] == "ordinary followup"


def test_steering_a_museai_tab_with_no_live_worker_queues_and_sends_next():
    """muse.ai's turn runs on the server; this window may only be following.

    With no local worker there is nothing to steer through the worker (its
    steer() says no outright), so the instruction queues like any other
    queueing-backend steer and goes out when the current work ends. It used
    to be dropped, with "the run already finished" announced while the run
    was still going.
    """
    tab = panel(app.BACKEND_MUSEAI)
    tab._worker = None
    tab.prompt.SetValue("use the other approach")
    tab._on_steer()
    assert not tab.sent
    assert [item[0] for item in tab._pending_messages] == ["use the other approach"]
    assert tab.prompt.GetValue() == ""
    assert any("queued for when the current work ends" in line for line in tab.announced)
    assert not any("already finished" in line for line in tab.announced)
    tab._send_queued_message()
    assert tab.sent[0][:2] == ("use the other approach", "session-1")
    assert tab._pending_messages == []


@pytest.mark.parametrize("backend", [app.BACKEND_COMMANDCODE, app.BACKEND_FREEBUFF])
def test_steering_before_session_arrives_keeps_original_task_and_files(backend):
    tab = panel(backend)
    tab._session_id = None
    tab._active_send_text = "Original task with attached input.txt"
    tab.prompt.SetValue("changed instruction")
    tab._on_steer()
    finish(tab)
    assert "Original task with attached input.txt" in tab.sent[0][0]
    assert "changed instruction" in tab.sent[0][0]


@pytest.mark.parametrize("backend", [app.BACKEND_COMMANDCODE, app.BACKEND_FREEBUFF])
def test_stop_in_completion_gap_pauses_queue_until_explicit_resume(backend):
    tab = panel(backend)
    tab._on_send()
    app.SessionPanel._on_stop(tab)
    finish(tab)
    assert not tab.sent
    tab.prompt.SetValue("/queue resume")
    tab._on_send()
    assert len(tab.sent) == 1
    assert tab.sent[0][0] == "the second question"
    assert not tab._queue_paused and not tab._pending_messages


@pytest.mark.parametrize("backend", [app.BACKEND_COMMANDCODE, app.BACKEND_FREEBUFF])
def test_paused_queue_can_be_listed_and_cleared_without_sending(backend):
    tab = panel(backend)
    tab._on_send()
    app.SessionPanel._on_stop(tab)
    finish(tab)
    tab.prompt.SetValue("/queue list")
    tab._on_send()
    assert not tab.sent and len(tab._pending_messages) == 1
    tab.prompt.SetValue("/queue clear")
    tab._on_send()
    assert not tab.sent and not tab._pending_messages and not tab._queue_paused


def test_failure_pauses_remaining_messages():
    tab = panel()
    tab._earcons.play_error = lambda: None
    tab._announce = lambda text, **_kwargs: tab.announced.append(text)
    tab._on_send()
    app.SessionPanel._on_failed(tab, "Network failed")
    finish(tab)
    assert tab._queue_paused
    assert len(tab._pending_messages) == 1
    assert not tab.sent


def test_backend_change_holds_queue():
    tab = panel()
    tab._on_send()
    tab.selected_backend = lambda: app.BACKEND_CLAUDE
    finish(tab)
    assert not tab.sent
    assert tab._queue_paused
    assert len(tab._pending_messages) == 1


def test_launch_failure_keeps_queued_message():
    tab = panel()
    tab._on_send()
    tab._launch_turn = lambda *_args: None
    finish(tab)
    assert tab._queue_paused
    assert tab._pending_messages[0][0] == "the second question"


@pytest.mark.parametrize(
    "command,mode",
    [
        ("/plan", "plan"),
        ("/mode auto-accept", "acceptEdits"),
        ("/mode:default", "default"),
        ("/mode dont-ask", "dontAsk"),
    ],
)
def test_mode_commands_apply_without_launching_model(command, mode):
    tab = panel()
    modes = []
    tab._set_mode = modes.append
    tab.prompt.SetValue(command)
    tab._on_send()
    assert modes == [mode]
    assert not tab.sent and not tab._pending_messages


def test_effort_is_applied_and_invalid_effort_preserves_input():
    tab = panel()
    choices = []
    tab.set_model = lambda model, effort: choices.append((model, effort))
    tab.prompt.SetValue("/effort xhigh")
    tab._on_send()
    assert choices == [("", "xhigh")]
    tab.prompt.SetValue("/effort nonsense")
    tab._on_send()
    assert tab.prompt.GetValue() == "/effort nonsense"
    assert len(choices) == 1


@pytest.fixture
def answers(monkeypatch):
    """What workers hand back to the window, run when the test says so."""
    waiting = queue.Queue()
    monkeypatch.setattr(app, "_call_after_alive", lambda *call: waiting.put(call))
    monkeypatch.setattr(app.wx, "CallAfter", lambda *call: waiting.put(call))

    def deliver():
        function, *args = waiting.get(timeout=10)
        function(*args)

    return deliver


def test_add_dir_is_passed_to_next_turn_without_splitting_spaces(tmp_path, answers):
    tab = panel()
    directory = tmp_path / "shared project"
    directory.mkdir()
    tab.prompt.SetValue(f'/add-dir "{directory}"')
    tab._on_send()
    answers()
    tab.prompt.SetValue("read shared files")
    tab._on_send()
    finish(tab)
    assert tab.sent[0][3]["additional_dirs"] == (str(directory.resolve()),)


def test_only_auto_model_turns_enable_free_limit_fallback():
    for model, expected in (("", False), (app.AUTO_MODEL, True)):
        tab = panel()
        tab.model = model
        tab._on_send()
        finish(tab)
        assert tab.sent[0][3]["auto_free_fallback"] is expected


@pytest.fixture
def offered(monkeypatch):
    """What Command Code's agent advertises over ACP, without starting it."""
    import commandcode_backend

    monkeypatch.setattr(
        commandcode_backend,
        "commandcode_agent_commands",
        lambda _cwd, wait=False: [("/ponytail", "Lazy mode"), ("/loop", "Repeat a task")],
    )
    monkeypatch.setattr(
        commandcode_backend,
        "known_agent_commands",
        lambda _cwd: [("/ponytail", "Lazy mode"), ("/loop", "Repeat a task")],
    )


@pytest.mark.parametrize(
    "command", ["/context", "/worktree list", "/logout", "/mcp", "/usage", "/unknown"]
)
def test_console_commands_run_in_command_codes_console_not_as_prompts(command, offered):
    """Any slash command works, as in Command Code's console: one that only the
    console knows runs there (off screen) instead of being sent to the model."""
    tab = panel()
    ran = []
    tab._run_commandcode_console = ran.append
    tab.prompt.SetValue(command)
    tab._on_send()
    assert not tab.sent and not tab._pending_messages
    assert ran == [command]
    assert tab.prompt.GetValue() == ""


@pytest.mark.parametrize("command", ["/ponytail", "/loop 5m check the build"])
def test_the_agents_own_commands_go_to_command_code_as_typed(command, offered):
    """Skills and mod commands are carried out by a headless run."""
    tab = panel()
    tab._run_commandcode_console = lambda _c: pytest.fail("not a console command")
    tab.prompt.SetValue(command)
    tab._on_send()
    finish(tab)
    assert any(sent[0] == command for sent in tab.sent) or any(
        p[0] == command for p in tab._pending_messages
    )


def test_a_folder_not_asked_yet_is_asked_off_the_windows_thread(monkeypatch):
    """Asking starts Command Code, which took up to six seconds."""
    asked_on = []

    def ask(_cwd, wait=False):
        asked_on.append(threading.current_thread())
        return []

    monkeypatch.setattr(commandcode_backend, "known_agent_commands", lambda _cwd: None)
    monkeypatch.setattr(commandcode_backend, "commandcode_agent_commands", ask)
    answered = threading.Event()
    calls = []

    def later(function, *args):
        calls.append((function, args))
        answered.set()

    monkeypatch.setattr(app, "_call_after_alive", later)
    tab = panel()
    ran = []
    tab._run_commandcode_console = ran.append
    tab.prompt.SetValue("/context")
    tab._on_send()
    assert answered.wait(10) and ran == [] and tab.prompt.GetValue() == "/context"
    assert asked_on[0] is not threading.current_thread()
    function, args = calls[0]
    function(*args)
    # An empty answer is an answer: it is not asked again.
    assert ran == ["/context"] and len(asked_on) == 1


def test_plan_task_queues_a_real_prompt_and_changes_mode():
    tab = panel()
    modes = []
    tab._set_mode = modes.append
    tab.prompt.SetValue("/plan add a search feature")
    tab._on_send()
    assert modes == ["plan"]
    assert (
        tab._pending_messages[0][0]
        == "Plan this task without changing files:\nadd a search feature"
    )


def test_session_alias_uses_frontend_history(monkeypatch):
    tab = panel()
    opened = []
    frame = type("Frame", (), {"_open_history": lambda _self: opened.append(True)})()
    monkeypatch.setattr(app.wx, "GetTopLevelParent", lambda _tab: frame)
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn: fn())
    tab.prompt.SetValue("/sessions")
    tab._on_send()
    assert opened == [True]
    assert not tab._pending_messages


def test_a_failure_with_nothing_queued_leaves_later_messages_free_to_go():
    tab = panel()
    tab._earcons.play_error = lambda: None
    tab._announce = lambda text, **_kwargs: tab.announced.append(text)
    app.SessionPanel._on_failed(tab, "Network failed")
    assert not tab._queue_paused


def test_stop_silences_the_independent_voice_after_the_turn():
    """The engines speak in the background, so only silencing them stops it."""
    silenced = threading.Event()
    tab = panel()
    tab._worker = None
    tab._speech = SimpleNamespace(silence=silenced.set)
    tab._speech_cancel = threading.Event()
    app.SessionPanel._on_stop(tab)
    assert silenced.wait(2)
    assert tab.announced[-1] == "Speech stopped"


def test_a_message_sent_during_a_console_command_waits_for_it(monkeypatch, answers):
    """The console resumes the same conversation, so a turn must not run beside it."""
    tab = panel()
    tab._worker = None
    tab._rows = []
    tab._refresh_list = lambda: None
    release = threading.Event()

    def console(_command, _cwd, _session):
        release.wait(10)
        return "Context: 10%"

    monkeypatch.setattr(commandcode_backend, "commandcode_console_command", console)
    tab._run_in_progress = MethodType(app.SessionPanel._run_in_progress, tab)
    tab._commandcode_console_done = MethodType(app.SessionPanel._commandcode_console_done, tab)
    app.SessionPanel._run_commandcode_console(tab, "/context")
    tab.prompt.SetValue("hello")
    tab._on_send()
    assert tab.sent == [] and len(tab._pending_messages) == 1
    app.SessionPanel._run_commandcode_console(tab, "/usage")
    assert "Wait for this turn to finish" in tab.announced[-1]
    release.set()
    answers()
    assert [sent[0] for sent in tab.sent] == ["hello"]
