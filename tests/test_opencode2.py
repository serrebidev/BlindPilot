"""opencode 2 support, from fixtures shaped by its published OpenAPI document.

Every payload here follows the schemas in opencode 2.5.1's OpenAPI document
(``/api/*`` routes, ``{"location", "data"}`` envelopes, ``V2Event`` bodies).
No opencode is started: the server is scripted.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from types import SimpleNamespace

import pytest

import agent_backends
import opencode2
from backend_workers.opencode_worker import OpencodeWorker

LOCATION = {"directory": "/work"}


def _envelope(data: object) -> dict:
    return {"location": LOCATION, "data": data}


def _event(kind: str, session: str = "ses_2", **data) -> dict:
    """One V2Event: a ``type`` and a ``data`` body, no ``properties``."""
    return {"id": f"evt_{kind}", "created": 1, "type": kind, "data": {"sessionID": session, **data}}


class _Server:
    """A scripted opencode 2 server: canned replies by (method, path)."""

    api = 2

    def __init__(self, events: list[dict] | None = None) -> None:
        self.events = events or []
        self.calls: list[tuple[str, str, object, object]] = []
        self.replies: dict[tuple[str, str], object] = {
            ("POST", "/api/session"): {"data": {"id": "ses_2", "location": LOCATION}},
        }
        self.fail: set[str] = set()
        self.closed = False

    def request(self, method, path, params=None, body=None, timeout=None):
        self.calls.append((method, path, params, body))
        if path in self.fail:
            raise OSError(f"refused {path}")
        reply = self.replies.get((method, path))
        return reply() if callable(reply) else reply

    def open(self, method, path, params=None, body=None, timeout=None):
        self.calls.append((method, path, params, body))
        server = self

        class Stream:
            def __iter__(self):
                yield b": keep-alive"
                yield b"event: message"
                for event in server.events:
                    yield ("data: " + json.dumps(event)).encode("utf-8")

            def close(self):
                server.closed = True

        return Stream()

    def sent(self, method: str, path: str) -> object:
        for called, where, _params, body in self.calls:
            if (called, where) == (method, path):
                return body
        raise AssertionError(f"{method} {path} was never called: {self.calls}")


# ----- detection and the database guard -----


@pytest.mark.parametrize(
    "printed, major",
    [("opencode v2.5.1\n", 2), ("1.14.3\n", 1), ("v10.0.0", 10), ("", 0), ("no version", 0)],
)
def test_the_major_version_is_read_from_both_spellings(printed, major):
    assert opencode2.major_version(printed) == major


def test_version_detection_runs_the_binary_once_per_build(monkeypatch, tmp_path):
    binary = tmp_path / "opencode"
    binary.write_text("x")
    runs: list[list[str]] = []

    real_run = subprocess.run

    def fake_run(args, **kwargs):
        if args[0] != str(binary):
            # The login-shell PATH probe behind subprocess_env.
            return real_run(args, **kwargs)
        runs.append(args)
        return SimpleNamespace(stdout="opencode v2.5.1\n", stderr="", returncode=0)

    monkeypatch.setattr(agent_backends.subprocess, "run", fake_run)
    monkeypatch.setattr(agent_backends, "_OPENCODE_VERSIONS", {})
    assert agent_backends.opencode_major_version(str(binary)) == 2
    assert agent_backends.opencode_major_version(str(binary)) == 2
    assert runs == [[str(binary), "--version"]]


def test_an_unreadable_version_keeps_the_opencode_1_path(monkeypatch, tmp_path):
    real_run = subprocess.run
    missing = str(tmp_path / "missing")

    def fake_run(args, **kwargs):
        if args[0] != missing:
            return real_run(args, **kwargs)
        raise subprocess.TimeoutExpired("opencode", 30)

    monkeypatch.setattr(agent_backends.subprocess, "run", fake_run)
    monkeypatch.setattr(agent_backends, "_OPENCODE_VERSIONS", {})
    assert agent_backends.opencode_major_version(missing) == 1


def _database(folder, *tables: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "opencode.db")
    for table in tables:
        connection.execute(f"CREATE TABLE {table} (id TEXT)")
    connection.commit()
    connection.close()


@pytest.mark.parametrize(
    "tables, refused",
    [
        (("session",), True),
        (("session_v2",), False),
        (("session", "session_v2"), False),
        ((), False),
    ],
)
def test_opencode_2_never_upgrades_an_opencode_1_database_itself(
    monkeypatch, tmp_path, tables, refused
):
    data = tmp_path / "opencode"
    if tables:
        _database(data, *tables)
    before = (data / "opencode.db").read_bytes() if tables else b""
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    monkeypatch.setattr(agent_backends, "opencode_major_version", lambda _binary: 2)
    started: list[tuple[str, int]] = []

    class Recorded:
        def __init__(self, binary, api=1):
            started.append((binary, api))

    monkeypatch.setattr(agent_backends, "OpencodeServer", Recorded)
    if refused:
        with pytest.raises(OSError) as raised:
            agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
        assert str(raised.value) == opencode2.UPGRADE_REFUSED
        assert started == []
    else:
        agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
        assert started == [("/bin/opencode", 2)]
    if tables:
        # Read, never written.
        assert (data / "opencode.db").read_bytes() == before


def test_opencode_1_starts_without_looking_at_the_database(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    _database(data, "session")
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    monkeypatch.setattr(agent_backends, "opencode_major_version", lambda _binary: 1)
    started: list[int] = []
    monkeypatch.setattr(
        agent_backends, "OpencodeServer", lambda binary, api=1: started.append(api) or object()
    )
    agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
    assert started == [1]


def test_requests_name_the_project_as_a_deep_object_location():
    assert opencode2.location("/work") == {"location[directory]": "/work"}
    assert opencode2.location(None) is None


# ----- catalog -----

_MODEL = {
    "id": "claude-sonnet",
    "modelID": "claude-sonnet-api",
    "providerID": "anthropic",
    "name": "Claude Sonnet",
    "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
    "variants": [{"id": "high"}, {"id": "low"}],
    "time": {"released": 1},
    "cost": [],
    "status": "active",
    "enabled": True,
    "limit": {"context": 1, "output": 1},
}


def _catalog_server() -> _Server:
    server = _Server()
    server.replies.update(
        {
            ("GET", "/api/provider"): _envelope(
                [
                    {"id": "anthropic", "name": "Anthropic", "activation": "auto", "package": "x"},
                    {"id": "off", "name": "Off", "activation": "disabled", "package": "x"},
                ]
            ),
            ("GET", "/api/model"): _envelope(
                [
                    _MODEL,
                    {**_MODEL, "id": "hidden", "enabled": False},
                    {**_MODEL, "providerID": "off", "id": "nope"},
                ]
            ),
            ("GET", "/api/model/default"): _envelope(_MODEL),
            ("GET", "/api/command"): _envelope(
                [{"name": "review", "description": "Review"}, {"name": "init"}]
            ),
        }
    )
    return server


def test_the_catalog_is_read_from_opencode_2_and_shaped_like_opencode_1(monkeypatch):
    server = _catalog_server()
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "_opencode_catalog_cache", {})
    models, efforts, default, _unused, error = agent_backends.opencode_model_options("/work")
    assert error == ""
    assert models == ["anthropic/claude-sonnet"]
    assert efforts == ["low", "high"]
    assert default == "anthropic/claude-sonnet"
    assert agent_backends.opencode_commands("/work") == [("init", ""), ("review", "Review")]
    assert agent_backends.opencode_model_efforts("anthropic/claude-sonnet", "/work") == [
        "high",
        "low",
    ]
    for method, path, params, _body in server.calls:
        assert method == "GET" and path.startswith("/api/")
        assert params == {"location[directory]": "/work"}


def test_a_catalog_with_no_default_model_says_so_with_an_empty_name():
    catalog = opencode2.catalog(_envelope([]), _envelope([]), _envelope(None), _envelope([]))
    assert catalog["model"] == "" and catalog["providers"] == []


# ----- /connect -----

_INTEGRATION = {
    "id": "anthropic",
    "name": "Anthropic",
    "methods": [
        {
            "type": "key",
            "label": "API key",
            "form": [
                {
                    "key": "region",
                    "type": "string",
                    "title": "Region",
                    "options": [{"value": "us", "label": "United States"}],
                },
                {"key": "secret", "type": "string", "hidden": True},
                {"key": "flag", "type": "boolean"},
            ],
        },
        {"type": "command", "id": "cli", "label": "Run a command", "command": ["x"]},
        {"type": "oauth", "id": "browser", "label": "Claude Pro"},
        {"type": "env", "names": ["ANTHROPIC_API_KEY"]},
    ],
    "connections": [{"type": "credential", "id": "cred_1", "label": "work", "method": "key"}],
}


def _connect_server(monkeypatch) -> _Server:
    server = _Server()
    server.replies[("GET", "/api/integration")] = _envelope(
        [_INTEGRATION, {"id": "zai", "name": "Z", "methods": [], "connections": []}]
    )
    server.replies[("GET", "/api/integration/anthropic")] = _envelope(_INTEGRATION)
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    return server


def test_providers_are_opencode_2_integrations_with_connected_first(monkeypatch):
    _connect_server(monkeypatch)
    everything, connected, error = agent_backends.opencode_providers()
    assert error == ""
    assert everything == [("anthropic", "Anthropic"), ("zai", "Z")]
    assert connected == {"anthropic"}


def test_only_key_and_browser_sign_in_are_offered(monkeypatch):
    _connect_server(monkeypatch)
    methods = agent_backends.opencode_auth_methods("anthropic")
    assert [method["type"] for method in methods] == ["api", "oauth"]
    assert methods[0]["prompts"] == [
        {
            "key": "region",
            "message": "Region",
            "type": "select",
            "options": [{"label": "United States", "value": "us", "hint": ""}],
        }
    ]
    assert methods[1]["methodID"] == "browser"


def test_an_api_key_is_stored_through_the_integration(monkeypatch):
    server = _connect_server(monkeypatch)
    error = agent_backends.opencode_connect_api_key("anthropic", "sk-test", {"region": "us"})
    assert error == ""
    assert server.sent("POST", "/api/integration/anthropic/connect/key") == {
        "key": "sk-test",
        "answer": {"region": "us"},
    }


def test_disconnect_removes_stored_credentials_and_never_lists_secrets(monkeypatch):
    server = _connect_server(monkeypatch)
    assert agent_backends.opencode_disconnect("anthropic") == ""
    assert ("DELETE", "/api/credential/cred_1", None, None) in server.calls
    assert not any(path == "/api/credential" for _m, path, _p, _b in server.calls)


def test_disconnect_explains_a_connection_made_by_environment(monkeypatch):
    server = _connect_server(monkeypatch)
    server.replies[("GET", "/api/integration/anthropic")] = _envelope(
        {**_INTEGRATION, "connections": [{"type": "env", "name": "ANTHROPIC_API_KEY"}]}
    )
    error = agent_backends.opencode_disconnect("anthropic")
    assert "ANTHROPIC_API_KEY" in error
    assert not any(method == "DELETE" for method, *_rest in server.calls)


def _attempt(mode: str) -> dict:
    return _envelope(
        {
            "attemptID": "att_1",
            "url": "https://example.test/sign-in",
            "instructions": "Sign in.",
            "mode": mode,
            "time": {"created": 1, "expires": 2},
        }
    )


def test_a_pasted_code_completes_the_browser_sign_in(monkeypatch):
    server = _connect_server(monkeypatch)
    server.replies[("POST", "/api/integration/anthropic/connect/oauth")] = _attempt("code")
    authorization, error = agent_backends.opencode_oauth_start("anthropic", 1, {})
    assert error == ""
    assert authorization["method"] == "code"
    assert authorization["url"] == "https://example.test/sign-in"
    assert server.sent("POST", "/api/integration/anthropic/connect/oauth") == {
        "methodID": "browser"
    }
    assert agent_backends.opencode_oauth_finish("anthropic", 1, "the-code") == ""
    assert server.sent("POST", "/api/integration/anthropic/connect/oauth/att_1/complete") == {
        "code": "the-code"
    }


def test_an_automatic_sign_in_is_waited_for_until_it_fails_or_finishes(monkeypatch):
    server = _connect_server(monkeypatch)
    server.replies[("POST", "/api/integration/anthropic/connect/oauth")] = _attempt("auto")
    states = iter(
        [
            _envelope({"status": "pending", "time": {"created": 1, "expires": 2}}),
            _envelope(
                {"status": "failed", "message": "denied", "time": {"created": 1, "expires": 2}}
            ),
        ]
    )
    server.replies[("GET", "/api/integration/anthropic/connect/oauth/att_1")] = lambda: next(states)
    monkeypatch.setattr(agent_backends.time, "sleep", lambda _seconds: None)
    agent_backends.opencode_oauth_start("anthropic", 1, {})
    assert agent_backends.opencode_oauth_finish("anthropic", 1) == "denied"


def test_finishing_without_a_started_sign_in_says_so(monkeypatch):
    _connect_server(monkeypatch)
    assert "no sign-in" in agent_backends.opencode_oauth_finish("nobody", 0)


def test_opencode_2_errors_are_spoken_from_their_message():
    assert opencode2.error_text({"type": "APIError", "message": "Rate limited"}, "x") == (
        "Rate limited"
    )
    assert (
        agent_backends.opencode_error_text({"_tag": "InvalidRequestError", "message": "bad"}, "x")
        == "bad"
    )


# ----- a turn -----


def _turn(events, monkeypatch, server: _Server | None = None, **kwargs):
    server = server or _Server(events)
    server.events = events
    server.replies.setdefault(
        ("GET", "/api/agent"),
        _envelope([{"id": "build", "mode": "primary"}, {"id": "plan", "mode": "primary"}]),
    )
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])
    known = kwargs.pop("commands", [])
    # The commands the worker recognises come from the catalog already read.
    monkeypatch.setattr(agent_backends, "_opencode_catalog_cache", {"/work": {"commands": known}})
    seen: dict = {"activity": [], "complete": [], "failed": [], "session": [], "subagent": []}
    worker = OpencodeWorker(
        kwargs.pop("prompt", "hello"),
        kwargs.pop("session_id", None),
        kwargs.pop("cwd", "/work"),
        kwargs.pop("permission_mode", "default"),
        on_session=seen["session"].append,
        on_started=lambda: None,
        on_activity=lambda kind, value: seen["activity"].append((kind, value)),
        on_complete=seen["complete"].append,
        on_failed=seen["failed"].append,
        on_done=lambda: None,
        on_subagent=lambda *args: seen["subagent"].append(args),
        **kwargs,
    )
    worker._do_run()
    return seen, server, worker


def test_a_turn_is_narrated_from_session_events(monkeypatch):
    events = [
        {"id": "evt_0", "type": "server.connected", "data": {}},
        _event(
            "session.text.ended",
            session="ses_other",
            assistantMessageID="m",
            ordinal=0,
            text="not ours",
        ),
        _event("session.execution.started"),
        _event("session.reasoning.ended", assistantMessageID="m1", ordinal=0, text="Thinking."),
        _event("session.tool.input.started", assistantMessageID="m1", id="t1", name="bash"),
        _event(
            "session.tool.called",
            assistantMessageID="m1",
            id="t1",
            input={"command": "ls -la"},
            executed=True,
        ),
        _event(
            "session.tool.success",
            assistantMessageID="m1",
            id="t1",
            content=[{"type": "text", "text": "a.txt"}],
            executed=True,
        ),
        _event("session.text.delta", assistantMessageID="m1", ordinal=1, delta="Do"),
        _event("session.text.ended", assistantMessageID="m1", ordinal=1, text="Done."),
        _event("session.text.ended", assistantMessageID="m1", ordinal=1, text="Done."),
        _event("session.text.ended", assistantMessageID="m2", ordinal=0, text="Second."),
        _event("session.execution.succeeded"),
        _event("session.text.ended", assistantMessageID="m3", ordinal=0, text="too late"),
    ]
    seen, server, _worker = _turn(events, monkeypatch, model="anthropic/claude-sonnet")
    assert seen["failed"] == []
    assert seen["complete"] == ["Done.\n\nSecond."]
    assert seen["session"] == ["ses_2"]
    assert seen["activity"] == [
        ("thinking", "Thinking."),
        ("tool", "Running: ls -la"),
        ("result", "a.txt"),
        ("assistant", "Done."),
        ("assistant", "Second."),
    ]
    assert server.sent("POST", "/api/session") == {
        "location": {"directory": "/work"},
        "model": {"id": "claude-sonnet", "providerID": "anthropic"},
    }
    assert server.sent("POST", "/api/session/ses_2/prompt") == {"text": "hello"}
    assert server.calls[0][:2] == ("GET", "/api/event")


def test_a_failed_run_is_reported_in_opencodes_words(monkeypatch):
    events = [
        _event("session.execution.started"),
        _event("session.execution.failed", error={"type": "APIError", "message": "No credit"}),
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["failed"] == ["No credit"] and seen["complete"] == []


def test_a_stream_that_ends_early_is_a_failure_not_silence(monkeypatch):
    seen, _server, _worker = _turn([_event("session.execution.started")], monkeypatch)
    assert seen["failed"] == ["opencode closed the connection before the turn finished"]


def test_a_superseded_run_keeps_the_turn_going(monkeypatch):
    events = [
        _event("session.execution.interrupted", reason="superseded"),
        _event("session.text.ended", assistantMessageID="m", ordinal=0, text="Steered."),
        _event("session.execution.succeeded"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["complete"] == ["Steered."]


def test_a_resumed_conversation_switches_model_and_leaves_plan(monkeypatch):
    server = _Server()
    server.replies[("GET", "/api/session/ses_2")] = {"data": {"id": "ses_2", "agent": "plan"}}
    seen, server, _worker = _turn(
        [_event("session.execution.succeeded")],
        monkeypatch,
        server=server,
        session_id="ses_2",
        model="openai/gpt",
    )
    assert seen["complete"] == [""]
    assert ("POST", "/api/session") not in [(m, p) for m, p, *_r in server.calls]
    assert server.sent("POST", "/api/session/ses_2/model") == {
        "model": {"id": "gpt", "providerID": "openai"}
    }
    assert server.sent("POST", "/api/session/ses_2/agent") == {"agent": "build"}


def test_plan_mode_selects_the_plan_agent_and_fails_clearly_without_one(monkeypatch):
    seen, server, _worker = _turn(
        [_event("session.execution.succeeded")], monkeypatch, permission_mode="plan"
    )
    assert server.sent("POST", "/api/session")["agent"] == "plan"
    server = _Server()
    server.replies[("GET", "/api/agent")] = _envelope([{"id": "build", "mode": "primary"}])
    seen, server, _worker = _turn([], monkeypatch, server=server, permission_mode="plan")
    assert "no plan agent" in seen["failed"][0]


@pytest.mark.parametrize(
    "mode, action, decision",
    [
        ("bypassPermissions", "bash", "always"),
        ("auto", "bash", "once"),
        ("acceptEdits", "edit", "once"),
        ("acceptEdits", "bash", "reject"),
        ("default", "edit", "reject"),
    ],
)
def test_permission_requests_are_answered_by_mode(monkeypatch, mode, action, decision):
    events = [
        _event("permission.asked", id="per_1", action=action, resources=["*"]),
        _event("session.execution.succeeded"),
    ]
    _seen, server, _worker = _turn(events, monkeypatch, permission_mode=mode)
    assert server.sent("POST", "/api/session/ses_2/permission/per_1/reply") == {
        "decision": decision
    }


_FORM = {
    "id": "frm_1",
    "sessionID": "ses_2",
    "title": "Choose",
    "fields": [
        {
            "key": "style",
            "type": "string",
            "title": "Style",
            "description": "Which style?",
            "options": [{"value": "tabs", "label": "Tabs"}, {"value": "spaces", "label": "Spaces"}],
        },
        {
            "key": "langs",
            "type": "multiselect",
            "title": "Languages",
            "options": [{"value": "py", "label": "Python"}, {"value": "rs", "label": "Rust"}],
        },
        {"key": "sure", "type": "boolean", "title": "Sure?"},
        {"key": "count", "type": "integer", "title": "How many?"},
        {"key": "docs", "type": "external", "url": "https://example.test"},
        {"key": "secret", "type": "string", "hidden": True},
    ],
}


def test_a_form_is_asked_as_questions_and_answered_with_option_values(monkeypatch):
    asked: list = []

    def answer(questions_asked):
        asked.extend(questions_asked)
        return [["Spaces"], ["Python", "Go"], ["No"], ["3"]]

    events = [
        {"id": "e", "created": 1, "type": "form.created", "data": {"form": _FORM}},
        _event("session.execution.succeeded"),
    ]
    _seen, server, _worker = _turn(events, monkeypatch, on_question=answer)
    assert [question.id for question in asked] == ["style", "langs", "sure", "count"]
    assert asked[0].question == "Which style?" and asked[0].header == "Style"
    assert asked[1].multi_select
    assert not asked[2].allow_custom
    assert server.sent("POST", "/api/session/ses_2/form/frm_1/reply") == {
        "answer": {"style": "spaces", "langs": ["py", "Go"], "sure": False, "count": 3}
    }


def test_an_unanswered_form_is_cancelled_so_the_turn_can_end(monkeypatch):
    events = [
        {"id": "e", "created": 1, "type": "form.created", "data": {"form": _FORM}},
        _event("session.execution.succeeded"),
    ]
    _seen, server, _worker = _turn(events, monkeypatch, on_question=lambda _q: None)
    assert ("DELETE", "/api/session/ses_2/form/frm_1", None, None) in server.calls


def test_a_known_command_runs_as_a_command(monkeypatch):
    _seen, server, _worker = _turn(
        [_event("session.execution.succeeded")],
        monkeypatch,
        prompt="/review src",
        commands=[("review", "")],
    )
    assert server.sent("POST", "/api/session/ses_2/command") == {"name": "review", "text": "src"}


def test_compaction_finishes_on_its_own_event(monkeypatch):
    events = [
        _event("session.compaction.started", reason="manual"),
        _event("session.compaction.ended", reason="manual", text="Summary"),
    ]
    seen, server, _worker = _turn(events, monkeypatch, session_id="ses_2", compact=True)
    assert seen["complete"] == ["Conversation compacted."]
    assert server.sent("POST", "/api/session/ses_2/compact") == {}


def test_a_subagent_is_followed_through_its_child_session(monkeypatch):
    events = [
        _event(
            "session.created",
            session="ses_child",
            parentID="ses_2",
            title="Explore",
            projectID="p",
            location=LOCATION,
            slug="s",
            version="2",
        ),
        _event(
            "session.text.ended",
            session="ses_child",
            assistantMessageID="c",
            ordinal=0,
            text="Found it.",
        ),
        _event("session.execution.succeeded", session="ses_child"),
        _event("session.execution.succeeded"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["subagent"] == [
        ("ses_child", "Explore", agent_backends.SUBAGENT_RUNNING, ""),
        ("ses_child", "", "", "Found it."),
        ("ses_child", "", agent_backends.SUBAGENT_COMPLETED, "Finished: completed"),
    ]
    assert seen["complete"] == [""]


def test_steering_and_stopping_use_opencode_2_routes(monkeypatch):
    server = _Server()
    _turn([_event("session.execution.succeeded")], monkeypatch, server=server)
    worker = OpencodeWorker(
        "hello",
        "ses_2",
        "/work",
        "default",
        on_session=lambda _v: None,
        on_started=lambda: None,
        on_activity=lambda *_a: None,
        on_complete=lambda _v: None,
        on_failed=lambda _v: None,
        on_done=lambda: None,
    )
    worker._server = server
    worker._accepting_input.set()
    before = len(server.calls)
    assert worker.steer("also this")
    deadline = time.monotonic() + 5
    while len(server.calls) == before:
        assert time.monotonic() < deadline, "the steering message was never sent"
        time.sleep(0.005)
    assert server.calls[-1][1:] == (
        "/api/session/ses_2/prompt",
        None,
        {"text": "also this", "delivery": "steer"},
    )
    worker._children = {"ses_child": agent_backends.SUBAGENT_RUNNING}
    worker.cancel()
    paths = [path for method, path, *_r in server.calls if method == "POST"]
    assert paths[-2:] == ["/api/session/ses_child/interrupt", "/api/session/ses_2/interrupt"]


def test_attachments_travel_as_data_urls(monkeypatch, tmp_path):
    picture = tmp_path / "dot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 8)
    _seen, server, _worker = _turn(
        [_event("session.execution.succeeded")], monkeypatch, attachments=[str(picture)]
    )
    body = server.sent("POST", "/api/session/ses_2/prompt")
    assert body["files"][0]["name"] == "dot.png"
    assert body["files"][0]["uri"].startswith("data:image/png;base64,")


def test_opencode_2_is_started_on_loopback_and_asked_if_it_is_ready(monkeypatch):
    """The password goes in the environment under both names, never argv."""
    import io
    import urllib.request

    launched: dict = {}

    class Proc:
        stdout = io.StringIO("")

        def poll(self):
            return None

    real_popen = subprocess.Popen

    def fake_popen(args, **kwargs):
        if args[0] != "/bin/opencode":
            return real_popen(args, **kwargs)
        launched["args"] = args
        launched["env"] = kwargs["env"]
        return Proc()

    asked: list = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout=None):
        asked.append((request.full_url, request.get_header("Authorization")))
        if len(asked) == 1:
            raise OSError("connection refused")
        return Answer()

    monkeypatch.setattr(agent_backends.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(agent_backends.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    server = agent_backends.OpencodeServer("/bin/opencode", api=2)
    password = launched["env"]["OPENCODE_PASSWORD"]
    assert launched["env"]["OPENCODE_SERVER_PASSWORD"] == password
    assert password not in " ".join(launched["args"])
    assert launched["args"][launched["args"].index("--hostname") + 1] == "127.0.0.1"
    port = launched["args"][launched["args"].index("--port") + 1]
    assert server.base_url == f"http://127.0.0.1:{port}"
    assert server.api == 2
    import base64

    expected = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
    assert asked == [(f"http://127.0.0.1:{port}/api/info", expected)] * 2
