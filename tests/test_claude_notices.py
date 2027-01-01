"""What Claude Code says beside the answer, in the shapes 2.1.358 sent on 2027-01-01.

Captured against a local stand-in for the API and a probe MCP server. The
memory and sign-in-needed events are written from Claude Code's own schema.
"""

from __future__ import annotations

import json
import threading
from datetime import date
from types import SimpleNamespace

import pytest

import agent_backends
import blindpilot_app as app
import claude_notices
import claude_session as cs
import claude_signin
import claude_worker as cw
import codex_requests
from doubles import panel_stub
from tests.test_claude_session import WANTS, _Proc, _settle
from tests.test_claude_stream_resilience import ANSWER, RESULT, _drive, _FakeProc, _line

INIT = {"type": "system", "subtype": "init", "session_id": "s", "permissionMode": "default"}
RETRY = {
    "type": "system",
    "subtype": "api_retry",
    "attempt": 1,
    "max_retries": 10,
    "retry_delay_ms": 8040,
    "error_status": 529,
    "error": "overloaded",
}
FALLBACK = {
    "type": "system",
    "subtype": "model_fallback",
    "trigger": "overloaded",
    "original_model": "claude-sonnet-5-5",
    "fallback_model": "claude-haiku-4-5",
}
AGENT = {
    "type": "system",
    "subtype": "task_started",
    "task_id": "ad37",
    "tool_use_id": "toolu_main",
    "description": "Count files",
    "is_backgrounded": True,
    "task_type": "local_agent",
}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(claude_notices, "_servers_said", set())
    monkeypatch.setattr(claude_signin, "_ended_at", None)


def _mode(mode):
    return {"type": "system", "subtype": "status", "status": None, "permissionMode": mode}


def _control(request):
    return {"type": "control_request", "request_id": "r1", "request": request}


def _turn(*events, **options):
    proc = _FakeProc(iter([_line(event) for event in events]))
    activity, _completed, failures, raised, finished = _drive(proc, **options)
    assert finished and not raised
    sent = [json.loads(line) for line in "".join(proc.stdin.written).splitlines()]
    replies = [
        line["response"]["response"] for line in sent if line.get("type") == "control_response"
    ]
    return [text for kind, text in activity if kind == "notice"], failures, replies, activity


# ----- retry, model, mode, memory -----


def test_a_retry_is_said_once_for_each_reason():
    busy = {**RETRY, "error": "rate_limit", "error_status": 429, "retry_delay_ms": 600}
    notices, *_ = _turn(INIT, RETRY, {**RETRY, "attempt": 2}, busy, RETRY, ANSWER, RESULT)
    assert notices == [
        "Claude is retrying: the service is overloaded. Attempt 1 of 10, next in 8 seconds.",
        "Claude is retrying: the service is busy. Attempt 1 of 10.",
    ]


@pytest.mark.parametrize(
    ("event", "reason"),
    [
        ({"error": "unknown", "error_status": None}, "the service could not be reached"),
        ({"error": "server_error", "error_status": 503}, "the service had a problem, error 503"),
        ({"error": "authentication_failed", "error_status": 401}, "signing in failed"),
    ],
)
def test_why_it_is_retrying(event, reason):
    assert claude_notices.retry_reason(event) == reason


def test_turn_status_has_the_latest_retry_until_output_resumes():
    seen, workers = [], []
    _turn(
        INIT,
        {**RETRY, "attempt": 2},
        ANSWER,
        RESULT,
        on_worker=workers.append,
        on_activity=lambda kind, _text: seen.append((kind, workers[0].retrying)),
    )
    assert seen == [
        ("notice", "Claude is retrying: the service is overloaded. Attempt 2 of 10."),
        ("assistant", ""),
    ]
    panel = type("PanelStub", (), {})()
    said = []
    panel._announce = lambda text, urgent=False: said.append(text)
    panel._turn_started_at = app.time.monotonic()
    panel._worker = type("Worker", (), {"retrying": seen[0][1]})()
    app.SessionPanel.turn_status(panel)
    assert said == [f"Working for 0 seconds. No tool used yet. {seen[0][1]}"]


def test_a_changed_model_and_a_saved_memory_are_said():
    memory = {
        "type": "system",
        "subtype": "memory_saved",
        "written_paths": ["/m/build-steps.md", "C:\\m\\release_notes.md"],
        "verb": "Saved",
    }
    notices, *_ = _turn(INIT, FALLBACK, memory, ANSWER, RESULT)
    assert notices == [
        "Claude switched to Haiku 4.5 because Sonnet 5.5 was overloaded.",
        "Claude saved to memory: build steps, release notes.",
    ]
    assert claude_notices.model_name("claude-opus-5[1m]") == "Opus 5"
    assert claude_notices.model_name("my-proxy/model") == "my-proxy/model"


def test_only_a_mode_the_person_did_not_choose_is_said():
    notices, *_ = _turn(INIT, _mode("default"), _mode("plan"), _mode("plan"), ANSWER, RESULT)
    assert notices == ["Claude switched to plan mode."]

    update = {"type": "setMode", "mode": "acceptEdits", "destination": "session"}
    allow = {"behavior": "allow", "updatedPermissions": [update]}
    notices, *_ = _turn(
        INIT,
        _control({"subtype": "can_use_tool", "tool_name": "Write", "input": {}}),
        _mode("acceptEdits"),
        ANSWER,
        RESULT,
        on_permission=lambda *_asked: allow,
    )
    assert notices == []


# ----- connected tools -----


def test_a_connected_tool_claude_cannot_use_is_named_once():
    servers = [
        {"name": "claude.ai Morningstar", "status": "needs-auth"},
        {"name": "plugin:tools:github", "status": "needs-auth"},
        {"name": "broken", "status": "failed", "source": "dynamic"},
        {"name": "off", "status": "disabled"},
        {"name": "probe", "status": "connected"},
    ]
    init = {**INIT, "mcp_servers": servers}
    notices, *_ = _turn(init, init, ANSWER, RESULT)
    assert notices == [
        "Claude cannot use Morningstar, github until you sign in. Claude could not connect to "
        "broken. See Utilities, Claude Code Tools, Claude MCP Servers."
    ]
    assert claude_notices.server_line(servers) == "", "nor in another tab"


# ----- questions from connected tools -----

FORM = {
    "subtype": "elicitation",
    "mcp_server_name": "probe",
    "message": "Who are you?",
    "mode": "form",
    "requested_schema": {
        "type": "object",
        "properties": {"name": {"type": "string", "title": "Name"}, "age": {"type": "integer"}},
        "required": ["name"],
    },
    "property_order": ["name", "age"],
}
PAGE = {
    "subtype": "elicitation",
    "mcp_server_name": "probe",
    "message": "Open it",
    "mode": "url",
    "url": "https://example.com/x",
    "elicitation_id": "z1",
}
YES_NO = {**FORM, "message": "Sure?", "requested_schema": {"type": "object", "properties": {}}}


@pytest.mark.parametrize(
    ("answers", "reply"),
    [
        ([["Bo"], ["7"]], {"action": "accept", "content": {"name": "Bo", "age": 7}}),
        ([["Bo"], ["seven"]], {"action": "cancel"}),
        (None, {"action": "cancel"}),
    ],
)
def test_a_servers_form_is_asked_and_answered(answers, reply):
    asked = []
    notices, _f, replies, _a = _turn(
        INIT,
        _control(FORM),
        ANSWER,
        RESULT,
        on_question=lambda questions: asked.extend(questions) or answers,
    )
    assert [q.question for q in asked] == ["Who are you? Name", "age (optional)"]
    assert asked[0].header == "probe" and replies == [reply]
    assert bool(notices) == (answers is not None and reply["action"] == "cancel")


@pytest.mark.parametrize("behavior", ["allow", "deny"])
def test_a_servers_page_or_yes_or_no_is_asked_whatever_the_mode(monkeypatch, behavior):
    opened, asked = [], []
    monkeypatch.setattr(cw.webbrowser, "open", lambda url: opened.append(url) or True)

    def ask(tool, payload, suggestions):
        asked.append((tool, payload, suggestions))
        return {"behavior": behavior}

    yes = behavior == "allow"
    for request in (PAGE, YES_NO):
        *_, replies, _a = _turn(INIT, _control(request), ANSWER, RESULT, on_permission=ask)
        assert replies[0]["action"] == ("accept" if yes else "decline")
    assert opened == ([PAGE["url"]] if yes else [])
    assert asked == [
        (
            "your web browser, for probe",
            {"request": "Open it", "site": "example.com", "address": PAGE["url"]},
            [],
        ),
        ("MCP server probe", {"request": "Sure?"}, []),
    ]


@pytest.mark.parametrize(
    "request_",
    [
        {**PAGE, "url": "https://good.example@evil.example/"},
        {**PAGE, "url": None},
        {**FORM, "requested_schema": None},
        {**FORM, "requested_schema": {"properties": {"a": {"type": "object", "properties": {}}}}},
        {**FORM, "requested_schema": {"properties": {}, "required": ["ghost"]}},
        {**FORM, "requested_schema": {"properties": {}, "required": [[]]}},
    ],
)
def test_what_cannot_be_shown_honestly_is_declined_and_said(request_):
    def never(*_asked):
        raise AssertionError("nothing to ask")

    notices, _f, replies, _a = _turn(
        INIT, _control(request_), ANSWER, RESULT, on_permission=never, on_question=never
    )
    assert replies == [{"action": "decline"}]
    assert len(notices) == 1 and notices[0].startswith("probe asked")


@pytest.mark.parametrize("prompt", [YES_NO, PAGE])
def test_a_request_taken_back_is_not_answered(monkeypatch, prompt):
    monkeypatch.setattr(cw.webbrowser, "open", lambda url: pytest.fail("withdrawn page opened"))
    workers = []

    def ask(*_asked):
        workers[0]._session.withdrawn.add("r1")
        return {"behavior": "allow"}

    *_, replies, _a = _turn(
        INIT, _control(prompt), ANSWER, RESULT, on_permission=ask, on_worker=workers.append
    )
    assert replies == []


def test_a_browser_failure_is_reported_without_accepting_the_request(monkeypatch):
    monkeypatch.setattr(cw.webbrowser, "open", lambda url: False)
    notices, _, replies, _ = _turn(
        INIT, _control(PAGE), ANSWER, RESULT, on_permission=lambda *_: {"behavior": "allow"}
    )
    assert replies == [{"action": "decline"}]
    assert notices == ["The web browser could not open the page."]


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://example.com/sign-in?a=b", "example.com"),
        ("HTTPS://Example.com:8443/", "example.com"),
        ("http://localhost:3000/cb", "localhost"),
        ("http://[::1]:3000/cb", "::1"),
        ("http://example.com/", ""),
        ("https://good.example@evil.example/", ""),
        ("https://evil.example\\@good.example/", ""),
        ("https://good.example/\u202egpj", ""),
        ("https://ex\u0430mple.com/", ""),
        ("https://evil.example[::1]/", ""),
        ("https://%65vil.example/", ""),
        ("https://example.com:99999/", ""),
        ("https://exam\nple.com/", ""),
        ("https:///x", ""),
        ("file:///etc/passwd", ""),
    ],
)
def test_only_an_address_that_shows_where_it_goes_is_opened(url, host):
    assert codex_requests.web_host(url) == host


# ----- who is asking -----


def test_a_subagents_permission_request_names_it():
    asked = []
    request = {
        "subtype": "can_use_tool",
        "tool_name": "Bash",
        "input": {"command": "touch x", "asked by agent": "somebody else"},
        "tool_use_id": "toolu_sub",
        "agent_id": "ad37",
    }

    def ask(_tool, payload, _suggestions):
        asked.append(payload)
        return {"behavior": "allow"}

    *_, replies, _a = _turn(AGENT, _control(request), ANSWER, RESULT, on_permission=ask)
    assert list(asked[0].items())[0] == ("asked by agent", "Count files")
    assert replies[0]["updatedInput"] == request["input"], "the tool gets its own input"

    unknown = {**request, "agent_id": "zz"}
    _turn(INIT, _control(unknown), ANSWER, RESULT, on_permission=ask)
    assert asked[1]["asked by agent"] == "name not known"


# ----- compaction -----


def test_the_summary_a_compaction_leaves_can_be_read():
    content = (
        "This session is being continued from a previous conversation that ran out of context. "
        "The summary below covers the earlier portion of the conversation.\n\n<system-reminder>\n"
        "<tools-used-before-summary></tools-used-before-summary>\n</system-reminder>\nSummary:\n"
        "1. Primary Request:\n  Say hi.\n\nIf you need specific details from before compaction "
        "(like exact code snippets), read the full transcript at: /x.jsonl"
    )
    summary = {
        "type": "user",
        "message": {"role": "user", "content": content},
        "isSynthetic": True,
    }
    boundary = {"type": "system", "subtype": "compact_boundary"}
    *_, activity = _turn(INIT, boundary, summary, ANSWER, RESULT)
    assert ("summary", "1. Primary Request:\n  Say hi.") in activity
    typed = {"type": "user", "message": {"role": "user", "content": "Summary: mine"}}
    assert claude_notices.compact_summary(typed) == ""


# ----- context -----


def test_what_fills_the_context_is_asked_of_the_process():
    proc = _Proc()
    session = cs.ClaudeSession(proc, WANTS)
    usage = {
        "categories": [
            {"id": "system_prompt", "name": "System prompt", "tokens": 3026, "kind": "used"},
            {
                "id": "system_tools_deferred",
                "name": "System tools (deferred)",
                "tokens": 17697,
                "isDeferred": True,
                "kind": "deferred",
            },
            {"id": "x", "name": "New kind", "tokens": 5, "kind": "used"},
            {"id": "skills", "name": "Skills", "tokens": 0, "kind": "used"},
            {"id": "autocompact_buffer", "name": "Autocompact buffer", "tokens": 33000}
            | {"kind": "buffer"},
        ]
    }
    asked = []
    session.send_control = lambda kind, **k: (
        asked.append(kind) or {"subtype": "success", "response": usage}
    )
    assert claude_notices.context_lines(session.context_usage()) == [
        "",
        "What fills the context:",
        "System prompt: 3,026 tokens",
        "System tools: 17,697 tokens, loaded when needed",
        "New kind: 5 tokens",
        "Autocompact buffer: 33,000 tokens, kept free for compacting",
    ]
    assert asked == ["get_context_usage"]
    session.send_control = lambda kind, **k: {"subtype": "error"}
    assert claude_notices.context_lines(session.context_usage()) == []
    session.stop()
    assert _settle(lambda: not session.alive())


# ----- the sign-in's end -----

ENDS = "Login method: Claude Max account\nSign-in ends: between 2027-01-13 and 2027-01-16 (x)\n"


@pytest.mark.parametrize(
    ("text", "today", "said"),
    [
        (ENDS, date(2027, 1, 7), ""),
        (ENDS, date(2027, 1, 8), "ends between 13 January and 16 January."),
        (ENDS, date(2027, 1, 13), "could end any day now."),
        ("Sign-in ends: any day now, by 2027-01-16 (x)", date(2027, 1, 1), "any day now."),
        ("Sign-in ends: 2027-01-03", date(2027, 1, 1), "ends on 3 January."),
        ("Sign-in ends: 2027-99-99", date(2027, 1, 1), ""),
        ("Login method: Claude Max account", date(2027, 1, 1), ""),
    ],
)
def test_the_warning_before_the_sign_in_ends(text, today, said):
    line = claude_signin.warning(text, today)
    assert said in line and bool(line) == bool(said)


def test_the_sign_in_is_warned_about_once_a_day(monkeypatch):
    status = {"loggedIn": True, "authMethod": "claude.ai"}
    monkeypatch.setattr(cs.shutil, "which", lambda _name: "claude")
    monkeypatch.setattr(claude_signin.agent_backends, "claude_auth_status", lambda *_a: status)
    monkeypatch.setattr(claude_signin.agent_backends, "_probe_backend", lambda *_a: (0, ENDS))
    cfg, said = {}, []
    runner = claude_signin.Runner(lambda: cfg, lambda new: cfg.update(new) or True, said.append)
    runner.run(date(2027, 1, 12))
    runner.run(date(2027, 1, 12))
    assert len(said) == 1
    runner.run(date(2027, 1, 13))
    assert len(said) == 2
    status["authMethod"] = "api_key"
    runner.run(date(2027, 1, 14))
    assert len(said) == 2


def test_tabs_that_stop_together_explain_it_once():
    detail = "Failed to authenticate: this login reached its time limit · Sign in again to continue"
    ended = {"type": "result", "is_error": True, "result": detail}
    first, second = (_turn(INIT, ended)[1] for _tab in range(2))
    assert "Run claude auth login" in first[0]
    assert second == ["This tab stopped too, because the Claude Code sign-in has ended."]
    assert claude_signin.ran_out("Login expired · Please run /login")
    assert not claude_signin.ran_out("Anthropic profile login expired · Re-authenticate it")


# ----- in the window -----


def _said_by(panel):
    return [call if isinstance(call, str) else call[0] for call in panel.spoken]


def test_the_summary_is_a_row_to_open_and_is_not_read_out():
    panel = panel_stub(spoken=[], _response_count=1, _stream_response=None, _rows=[])
    panel._say = lambda text, kind="assistant": panel.spoken.append(text)
    app.SessionPanel._on_activity(panel, "summary", "1. Primary Request: say hi")
    [row] = panel._rows
    assert row.label == "Summary of the compacted conversation"
    assert row.payload == "1. Primary Request: say hi"
    assert _said_by(panel) == ["Its summary is in Responses."]


def test_the_permission_question_says_a_subagent_is_asking(monkeypatch):
    class Dialog(app.PermissionDialog):
        def __init__(self, *_args):
            pass

        def ShowModal(self):
            return self.DENY

        def reason(self):
            return ""

        def Destroy(self):
            return True

    monkeypatch.setattr(app, "PermissionDialog", Dialog)
    monkeypatch.setattr(app, "_notify_if_away", lambda *_args: None)
    said = []
    quiet = SimpleNamespace(play=lambda _cue: 0, stop_progress=lambda: 0, start_progress=lambda: 0)
    tab = SimpleNamespace(
        _announce=lambda text, **_kw: said.append(text),
        _earcons=quiet,
        _hide_working=lambda: None,
        _show_working=lambda: None,
        _worker=None,
    )
    payload = {"asked by agent": "Count files", "command": "touch x"}
    app.SessionPanel._show_permission_dialog(tab, app.BACKEND_CLAUDE, "Bash", payload, [])
    assert said[0] == "Claude Code wants to use Bash. A subagent is asking: Count files."


def test_session_status_asks_the_tabs_process_what_fills_the_context(monkeypatch):
    usage = {"categories": [{"id": "skills", "name": "Skills", "tokens": 9955, "kind": "used"}]}
    held = SimpleNamespace(context_usage=lambda: usage)
    monkeypatch.setattr(app, "backend_status", lambda _backend: "Claude Code")
    monkeypatch.setattr(agent_backends, "backend_status", app.backend_status)
    monkeypatch.setattr(app.claude_session, "held_session", lambda _panel: held)
    monkeypatch.setattr(app, "_call_after_alive", lambda call, *args: call(*args))
    shown = []
    done = threading.Event()
    tab = SimpleNamespace(
        selected_backend=lambda: app.BACKEND_CLAUDE,
        _announce=lambda _text: None,
        _show_status=lambda *args: (shown.append(args), done.set()),
    )
    app.SessionPanel.open_status_dialog(tab)
    assert done.wait(5)
    lines = ["", "What fills the context:", "Skills: 9,955 tokens"]
    [(backend, _report, context)] = shown
    assert (backend, context) == (app.BACKEND_CLAUDE, lines)
