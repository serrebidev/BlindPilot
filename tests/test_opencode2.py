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


def test_an_unreadable_version_counts_as_version_1(monkeypatch, tmp_path):
    real_run = subprocess.run
    missing = str(tmp_path / "missing")

    def fake_run(args, **kwargs):
        if args[0] != missing:
            return real_run(args, **kwargs)
        raise subprocess.TimeoutExpired("opencode", 30)

    monkeypatch.setattr(agent_backends.subprocess, "run", fake_run)
    monkeypatch.setattr(agent_backends, "_OPENCODE_VERSIONS", {})
    assert agent_backends.opencode_major_version(missing) == 1
    # A slow start is not remembered: the next look asks again.
    assert agent_backends._OPENCODE_VERSIONS == {}


def _database(folder, *tables: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "opencode.db")
    for table in tables:
        connection.execute(f"CREATE TABLE {table} (id TEXT)")
        connection.execute(f"INSERT INTO {table} VALUES ('ses_1')")
    connection.commit()
    connection.close()


def _patch_major(monkeypatch, value) -> None:
    """Patch the version probe everywhere it is held by value.

    ``blindpilot_app`` imported it for the sign-in guard, so patching only
    ``agent_backends`` would leave that copy calling the real binary.
    """
    import blindpilot_app

    monkeypatch.setattr(agent_backends, "opencode_major_version", value)
    monkeypatch.setattr(blindpilot_app, "opencode_major_version", value)


def _patch_data_dir(monkeypatch, value) -> None:
    """Patch the data dir everywhere it is held by value."""
    import blindpilot_app
    import portable_node

    monkeypatch.setattr(agent_backends, "blindpilot_data_dir", value)
    monkeypatch.setattr(blindpilot_app, "blindpilot_data_dir", value)
    monkeypatch.setattr(portable_node, "blindpilot_data_dir", value)


def _patch_guard(monkeypatch, value) -> None:
    """Patch the database guard everywhere it is held by value."""
    import blindpilot_app

    monkeypatch.setattr(agent_backends, "_guard_opencode_database", value)
    monkeypatch.setattr(blindpilot_app, "_guard_opencode_database", value)


@pytest.mark.parametrize(
    "tables, backed_up",
    [
        (("session",), True),
        (("session_v2",), False),
        (("session", "session_v2"), False),
        ((), False),
    ],
)
def test_a_version_1_database_is_backed_up_before_opencode_2_starts(
    monkeypatch, tmp_path, tables, backed_up
):
    data = tmp_path / "opencode"
    if tables:
        _database(data, *tables)
    before = (data / "opencode.db").read_bytes() if tables else b""
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    _patch_major(monkeypatch, lambda _binary: 2)
    started: list[tuple[str, int]] = []

    class Recorded:
        def __init__(self, binary, api=1):
            started.append((binary, api))

    monkeypatch.setattr(agent_backends, "OpencodeServer", Recorded)
    agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
    assert started == [("/bin/opencode", 2)]
    backup = data / "opencode.db.pre-v2-backup"
    if backed_up:
        assert backup.is_file()
        connection = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
        try:
            assert connection.execute("SELECT id FROM session").fetchall() == [("ses_1",)]
        finally:
            connection.close()
    else:
        assert not backup.exists()
    if tables:
        # The original is read for the backup, never written by BlindPilot.
        assert (data / "opencode.db").read_bytes() == before


def test_a_database_backup_never_overwrites_an_earlier_backup(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    _database(data, "session")
    first = data / "opencode.db.pre-v2-backup"
    first.write_bytes(b"earlier backup")
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    _patch_major(monkeypatch, lambda _binary: 2)
    monkeypatch.setattr(agent_backends, "OpencodeServer", lambda binary, api=2: object())
    agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
    assert first.read_bytes() == b"earlier backup"
    made = [path for path in data.glob("opencode.db.pre-v2-backup-*") if path.is_file()]
    assert len(made) == 1


def test_a_backup_includes_committed_wal_rows(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    data.mkdir(parents=True)
    connection = sqlite3.connect(data / "opencode.db")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE session (id TEXT)")
    connection.execute("INSERT INTO session VALUES ('ses_wal')")
    connection.commit()
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    backup = agent_backends._backup_opencode_database()
    connection.close()
    check = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        assert check.execute("SELECT id FROM session").fetchall() == [("ses_wal",)]
    finally:
        check.close()


def test_a_corrupt_database_is_refused_and_left_alone(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    data.mkdir(parents=True)
    (data / "opencode.db").write_bytes(b"this is not a sqlite database" + b"x" * 100)
    before = (data / "opencode.db").read_bytes()
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    _patch_major(monkeypatch, lambda _binary: 2)
    started: list = []
    monkeypatch.setattr(
        agent_backends, "OpencodeServer", lambda binary, api=2: started.append(binary)
    )
    with pytest.raises(OSError) as raised:
        agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
    assert "could not read your opencode database" in str(raised.value)
    assert "Nothing has been changed or deleted" in str(raised.value)
    assert started == []
    assert (data / "opencode.db").read_bytes() == before
    assert not (data / "opencode.db.pre-v2-backup").exists()


def test_a_failed_start_after_the_backup_names_the_backup(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    _database(data, "session")
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    _patch_major(monkeypatch, lambda _binary: 2)

    def fail(binary, api=2):
        raise OSError("the server did not start")

    monkeypatch.setattr(agent_backends, "OpencodeServer", fail)
    with pytest.raises(OSError) as raised:
        agent_backends._start_opencode_server("/bin/opencode", "/bin/opencode")
    assert "opencode.db.pre-v2-backup" in str(raised.value)
    assert (data / "opencode.db.pre-v2-backup").is_file()


def test_version_1_is_refused_and_never_started(monkeypatch, tmp_path):
    data = tmp_path / "opencode"
    _database(data, "session")
    monkeypatch.setenv("OPENCODE_DATA", str(data))
    _patch_major(monkeypatch, lambda _binary: 1)
    started: list = []
    monkeypatch.setattr(
        agent_backends, "OpencodeServer", lambda binary, api=2: started.append(binary)
    )
    with pytest.raises(OSError) as raised:
        agent_backends._start_opencode_server("/opt/opencode", "/opt/opencode")
    message = str(raised.value)
    assert "opencode version 1 at /opt/opencode" in message
    assert "opencode upgrade --major" in message
    assert "@opencode/cli" in message
    assert "opencode-ai" not in message
    assert started == []
    assert not (data / "opencode.db.pre-v2-backup").exists()


def test_a_managed_version_1_copy_is_named_as_managed(monkeypatch, tmp_path):
    _patch_data_dir(monkeypatch, lambda: tmp_path / "data")
    _patch_major(monkeypatch, lambda _binary: 1)
    managed = tmp_path / "data" / "npm" / "bin" / "opencode"
    with pytest.raises(OSError) as raised:
        agent_backends._start_opencode_server(str(managed), str(managed))
    message = str(raised.value)
    assert "BlindPilot's own managed copy" in message
    assert "Install or Update" in message
    assert "opencode upgrade --major" in message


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
        _event("session.execution.started"),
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
        [_event("session.execution.started"), _event("session.execution.succeeded")],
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
        ("bypassPermissions", "bash", "once"),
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
    sent = server.sent("POST", "/api/session/ses_2/permission/per_1/reply")
    assert sent["decision"] == decision
    # Without a reason a refusal ends the whole turn.
    assert ("message" in sent) == (decision == "reject")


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
        _event("session.execution.started"),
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

        def __init__(self, body: bytes = b"{}") -> None:
            self.body = body

        def read(self):
            return self.body

    def fake_urlopen(request, timeout=None):
        asked.append((request.full_url, request.get_header("Authorization")))
        if len(asked) == 1:
            raise OSError("connection refused")
        if request.full_url.endswith("/api/model"):
            # Its catalog loaded: a model is listed.
            return Answer(b'{"data": [{"id": "m", "providerID": "p"}]}')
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
    assert asked == [(f"http://127.0.0.1:{port}/api/info", expected)] * 2 + [
        (f"http://127.0.0.1:{port}/api/model", expected)
    ]


# ----- behaviour seen against a live opencode 2.5.1 -----
#
# The event sequences below are what a scratch opencode 2.5.1 server sent,
# with ids shortened, paths replaced and repeated deltas left out.


def test_the_catalog_waits_for_the_folder_to_load_and_an_empty_one_is_not_kept(monkeypatch):
    # opencode 2 answers its first question about a folder before loading it:
    # with no providers and no models. GET /api/location answers once loaded.
    server = _catalog_server()
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "_opencode_catalog_cache", {})
    agent_backends._opencode_catalog("/work")
    assert server.calls[0][:3] == ("GET", "/api/location", {"location[directory]": "/work"})

    empty = _Server()
    for path in ("/api/provider", "/api/model", "/api/command"):
        empty.replies[("GET", path)] = _envelope([])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: empty)
    monkeypatch.setattr(agent_backends, "_opencode_catalog_cache", {})
    assert agent_backends._opencode_catalog("/work")["providers"] == []
    assert agent_backends._opencode_catalog_cache == {}


def test_a_starting_server_is_given_time_to_load_its_models(monkeypatch):
    server = agent_backends.OpencodeServer.__new__(agent_backends.OpencodeServer)
    server._proc = SimpleNamespace(poll=lambda: None)
    answers = iter([[], [], [{"id": "big-pickle", "providerID": "opencode"}]])
    asked: list[str] = []

    def request(method, path, params=None, body=None, timeout=None):
        asked.append(path)
        return _envelope(next(answers) if path == "/api/model" else [])

    server.request = request
    monkeypatch.setattr(agent_backends.time, "sleep", lambda _seconds: None)
    server._wait_for_catalog(10)
    assert asked.count("/api/model") == 3


def test_with_no_models_to_load_the_wait_is_short(monkeypatch):
    # Providers listed, models none: nothing connected and free models off.
    server = agent_backends.OpencodeServer.__new__(agent_backends.OpencodeServer)
    server._proc = SimpleNamespace(poll=lambda: None)
    clock = iter(range(10_000))
    monkeypatch.setattr(agent_backends.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(agent_backends.time, "sleep", lambda _seconds: None)
    server.request = lambda method, path, **_k: _envelope(
        [] if path == "/api/model" else [{"id": "302ai"}]
    )
    started = next(clock)
    server._wait_for_catalog(1000)
    assert next(clock) - started < 20


def test_a_stale_ending_from_the_last_run_does_not_end_this_turn(monkeypatch):
    # Stop's interrupt can land after the next message was sent: the old
    # run's ending then arrives first on the new turn's stream.
    events = [
        _event("session.execution.interrupted", reason="user"),
        _event("session.inbox.enqueued", inboxID="msg_1", item={"type": "user"}),
        _event("session.execution.started"),
        _event("session.inbox.delivered", inboxID="msg_1"),
        _event("session.text.ended", assistantMessageID="m", ordinal=0, text="ok"),
        _event("session.execution.succeeded"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch, session_id="ses_2")
    assert seen["failed"] == [] and seen["complete"] == ["ok"]


def test_a_message_steered_into_a_running_run_starts_the_turn(monkeypatch):
    # No run of its own starts; its delivery is what says the turn is on.
    events = [
        _event("session.execution.succeeded"),
        _event("session.inbox.enqueued", inboxID="msg_1", item={"type": "user"}),
        _event("session.inbox.delivered", inboxID="msg_1"),
        _event("session.text.ended", assistantMessageID="m", ordinal=0, text="ok"),
        _event("session.execution.succeeded"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch, session_id="ses_2")
    assert seen["complete"] == ["ok"]


def test_a_declined_permission_ends_the_turn_without_calling_it_a_failure(monkeypatch):
    events = [
        _event("session.execution.started"),
        _event("session.tool.input.started", assistantMessageID="m", id="t1", name="read"),
        _event("session.tool.called", assistantMessageID="m", id="t1", input={"path": ".env"}),
        _event(
            "permission.asked",
            id="per_1",
            action="read",
            resources=[".env"],
            save=["*"],
            source={"type": "tool", "messageID": "m", "id": "t1"},
        ),
        _event(
            "session.tool.failed",
            assistantMessageID="m",
            id="t1",
            error={"type": "aborted", "message": "The user declined this tool call"},
        ),
        _event("session.execution.interrupted", reason="user"),
    ]
    seen, server, _worker = _turn(events, monkeypatch)
    sent = server.sent("POST", "/api/session/ses_2/permission/per_1/reply")
    assert sent["decision"] == "reject"
    assert seen["failed"] == [] and seen["complete"] == [""]
    assert ("notice", "opencode ended the turn there.") in seen["activity"]


def test_a_dismissed_question_ends_the_turn_without_calling_it_a_failure(monkeypatch):
    form = {
        "id": "frm_1",
        "sessionID": "ses_2",
        "title": "Questions",
        "metadata": {"kind": "question"},
        "fields": [
            {
                "key": "q0",
                "title": "Fruit",
                "description": "Which fruit do you prefer?",
                "type": "string",
                "options": [{"value": "apple", "label": "apple"}],
                "custom": True,
            }
        ],
    }
    events = [
        _event("session.execution.started"),
        {"id": "evt_f", "type": "form.created", "data": {"form": form}},
        _event("session.execution.interrupted", reason="user"),
    ]
    seen, server, _worker = _turn(events, monkeypatch, on_question=lambda _q: None)
    assert ("DELETE", "/api/session/ses_2/form/frm_1") in [(m, p) for m, p, *_r in server.calls]
    assert seen["failed"] == [] and seen["complete"] == [""]


def test_an_interrupt_nobody_asked_for_is_still_reported(monkeypatch):
    events = [
        _event("session.execution.started"),
        _event("session.execution.interrupted", reason="user"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["failed"] == ["opencode stopped the turn (user)"]


def test_a_model_with_no_signed_in_provider_says_how_to_fix_it(monkeypatch):
    events = [
        _event("session.execution.started"),
        _event(
            "session.execution.failed",
            error={
                "type": "provider.no-route",
                "message": "Model unavailable: anthropic/claude-sonnet-4-5",
            },
        ),
    ]
    seen, _server, _worker = _turn(events, monkeypatch, model="anthropic/claude-sonnet-4-5")
    assert seen["failed"] == [
        "Model unavailable: anthropic/claude-sonnet-4-5. Type /connect to sign in to its "
        "provider, or choose another model."
    ]


def test_a_background_subagent_keeps_the_turn_open_until_its_result_is_answered(monkeypatch):
    # opencode 2's subagent tool returns at once; the run can end before the
    # subagent does, and its result then starts a second run.
    child = "ses_child"
    events = [
        _event("session.execution.started"),
        _event("session.tool.input.started", assistantMessageID="m1", id="t1", name="subagent"),
        _event(
            "session.tool.called",
            assistantMessageID="m1",
            id="t1",
            input={"agent": "general", "description": "Read README.md", "prompt": "..."},
        ),
        _event(
            "session.created",
            session=child,
            parentID="ses_2",
            title="Read README.md",
            slug="s",
            version="2.5.1",
        ),
        _event("session.text.ended", assistantMessageID="m1", ordinal=0, text="Launched it."),
        _event("session.execution.succeeded"),
        _event("session.execution.started", session=child),
        _event("session.text.ended", session=child, assistantMessageID="c", ordinal=0, text="hi"),
        _event("session.execution.succeeded", session=child),
        _event("session.inbox.enqueued", inboxID="msg_r", item={"type": "synthetic"}),
        _event("session.execution.started"),
        _event("session.inbox.delivered", inboxID="msg_r"),
        _event("session.text.ended", assistantMessageID="m2", ordinal=0, text="It said hi."),
        _event("session.execution.succeeded"),
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["complete"] == ["Launched it.\n\nIt said hi."]
    assert ("tool", "Delegating: Read README.md") in seen["activity"]
    assert seen["subagent"][-1][2] == agent_backends.SUBAGENT_COMPLETED


@pytest.mark.parametrize(
    "tool, label",
    [("shell", "Running: ls"), ("subagent", "Delegating: ls"), ("patch", "Editing: ls")],
)
def test_opencode_2_tool_names_are_spoken_like_opencode_1s(tool, label):
    assert agent_backends._opencode_tool_label(tool, {"command": "ls"}) == label


# ----- sign-ins opencode 2 stored -----


def _credential_db(folder, rows):
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "opencode.db")
    with connection:
        # opencode 2.5.1's own declaration of the table.
        connection.execute(
            "CREATE TABLE credential (id text PRIMARY KEY, integration_id text, "
            "label text NOT NULL, value text NOT NULL, connector_id text, method_id text, "
            "active integer, time_created integer NOT NULL, time_updated integer NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO credential VALUES (?,?,?,?,NULL,NULL,1,1,1)",
            [(f"cred_{index}", integration, "label", "{}") for index, integration in rows],
        )
    connection.close()


def test_a_provider_signed_in_through_opencode_2_counts_as_signed_in(monkeypatch, tmp_path):
    folder = tmp_path / "opencode"
    monkeypatch.setenv("OPENCODE_DATA", str(folder))
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    assert agent_backends._opencode_providers() == []
    _credential_db(folder, [(0, "302ai"), (1, "302ai"), (2, None)])
    (folder / "auth.json").write_text(json.dumps({"openai": {"type": "api"}}))
    before = (folder / "opencode.db").read_bytes()
    assert agent_backends._opencode_providers() == ["302ai", "openai"]
    assert (folder / "opencode.db").read_bytes() == before


def test_a_database_without_the_credential_table_has_no_opencode_2_sign_ins(monkeypatch, tmp_path):
    folder = tmp_path / "opencode"
    folder.mkdir()
    sqlite3.connect(folder / "opencode.db").close()
    monkeypatch.setenv("OPENCODE_DATA", str(folder))
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    assert agent_backends._opencode2_credentials() == set()


# ----- Windows: the npm wrappers -----


def _npm_folder(tmp_path, wrapper_target: str, packages: tuple[str, ...]):
    folder = tmp_path / "npm"
    folder.mkdir()
    wrapper = folder / "opencode.cmd"
    # What npm's cmd-shim writes for a package whose bin is an executable.
    wrapper.write_text(
        f"@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\n"
        f'SETLOCAL\r\nCALL :find_dp0\r\n"%dp0%\\node_modules\\{wrapper_target}"   %*\r\n'
    )
    for package in packages:
        native = folder / "node_modules" / package / "bin" / "opencode.exe"
        native.parent.mkdir(parents=True)
        native.touch()
    return wrapper


def test_windows_runs_opencode_2s_own_executable_behind_its_wrapper(monkeypatch, tmp_path):
    wrapper = _npm_folder(tmp_path, "@opencode\\cli\\bin\\opencode.exe", ("@opencode/cli",))
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    assert agent_backends._opencode_server_binary(str(wrapper)) == str(
        tmp_path / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    )


def test_with_a_stale_version_1_package_beside_it_only_opencode_2_runs(monkeypatch, tmp_path):
    wrapper = _npm_folder(
        tmp_path, "@opencode\\cli\\bin\\opencode.exe", ("@opencode/cli", "opencode-ai")
    )
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    assert agent_backends._opencode_server_binary(str(wrapper)) == str(
        tmp_path / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    )


def test_the_wrapper_is_the_fallback_when_no_native_executable_exists(monkeypatch, tmp_path):
    wrapper = _npm_folder(tmp_path, "@opencode\\cli\\bin\\opencode.exe", ())
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    assert agent_backends._opencode_server_binary(str(wrapper)) == str(wrapper)


def test_the_version_is_asked_of_what_will_actually_run(monkeypatch, tmp_path):
    asked: list[str] = []
    _patch_major(monkeypatch, lambda binary: asked.append(binary) or 2)
    _patch_guard(monkeypatch, lambda: None)
    monkeypatch.setattr(agent_backends, "OpencodeServer", lambda launch, api: (launch, api))
    started = agent_backends._start_opencode_server("C:/npm/opencode.cmd", "C:/npm/x/opencode.exe")
    assert asked == ["C:/npm/x/opencode.exe"]
    assert started == ("C:/npm/x/opencode.exe", 2)


# ----- finding the CLI: the managed prefix and the opencode2 name -----


def _managed_bin(tmp_path):
    monkeypatch_data = tmp_path / "data"
    monkeypatch_data.mkdir(parents=True, exist_ok=True)
    return monkeypatch_data


def test_a_managed_opencode_wins_over_the_path(monkeypatch, tmp_path):
    data = _managed_bin(tmp_path)
    _patch_data_dir(monkeypatch, lambda: data)
    # Windows npm puts launchers in the prefix itself; elsewhere in bin.
    bin_dir = (
        data / "npm" if agent_backends.platform.system() == "Windows" else data / "npm" / "bin"
    )
    bin_dir.mkdir(parents=True)
    for name in ("opencode", "opencode.exe", "opencode.cmd"):
        (bin_dir / name).touch()
    monkeypatch.setattr(
        agent_backends.process_utils,
        "which_without_cwd",
        lambda name: "/usr/bin/opencode" if name == "opencode" else None,
    )
    found = agent_backends.find_backend_cli(agent_backends.BACKEND_OPENCODE)
    assert found is not None and found.startswith(str(bin_dir))


def test_the_opencode2_name_is_found_on_the_path(monkeypatch, tmp_path):
    data = _managed_bin(tmp_path)
    _patch_data_dir(monkeypatch, lambda: data)
    monkeypatch.setattr(
        agent_backends.process_utils,
        "which_without_cwd",
        lambda name: "/usr/bin/opencode2" if name == "opencode2" else None,
    )
    assert agent_backends.find_backend_cli(agent_backends.BACKEND_OPENCODE) == "/usr/bin/opencode2"


def test_a_managed_opencode2_wins_over_the_path(monkeypatch, tmp_path):
    data = _managed_bin(tmp_path)
    _patch_data_dir(monkeypatch, lambda: data)
    # Windows npm puts launchers in the prefix itself; elsewhere in bin.
    bin_dir = (
        data / "npm" if agent_backends.platform.system() == "Windows" else data / "npm" / "bin"
    )
    bin_dir.mkdir(parents=True)
    for name in ("opencode2", "opencode2.exe", "opencode2.cmd"):
        (bin_dir / name).touch()
    monkeypatch.setattr(
        agent_backends.process_utils,
        "which_without_cwd",
        lambda name: "/usr/bin/opencode",
    )
    found = agent_backends.find_backend_cli(agent_backends.BACKEND_OPENCODE)
    assert found is not None and "opencode2" in found


# ----- managed install: removing the old opencode-ai package -----


def test_removing_managed_opencode_ai_runs_npm_uninstall_in_the_managed_prefix(
    monkeypatch, tmp_path
):
    import portable_node

    prefix = tmp_path / "npm"
    package = prefix / "lib" / "node_modules" / "opencode-ai"
    package.mkdir(parents=True)
    monkeypatch.setattr(portable_node, "_managed_npm_prefix", lambda: prefix)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "/fake/npm")
    ran: list[list[str]] = []

    def fake_run(argv, log, env=None):
        ran.append(argv)
        package.rmdir()
        return 0

    monkeypatch.setattr(portable_node, "_run_logged_process", fake_run)
    assert portable_node._remove_managed_opencode_v1(lambda _line: None) is True
    assert ran == [["/fake/npm", "uninstall", "--global", "--prefix", str(prefix), "opencode-ai"]]


def test_no_managed_opencode_ai_means_nothing_to_remove(monkeypatch, tmp_path):
    import portable_node

    monkeypatch.setattr(portable_node, "_managed_npm_prefix", lambda: tmp_path / "npm")
    monkeypatch.setattr(
        portable_node,
        "_run_logged_process",
        lambda *_a, **_k: pytest.fail("npm must not run when there is nothing to remove"),
    )
    assert portable_node._remove_managed_opencode_v1(lambda _line: None) is True


# ----- updates -----


def test_the_update_check_reads_opencode_2_and_its_package():
    import backend_updates

    assert backend_updates._NPM_PACKAGES["opencode"] == "@opencode/cli"
    assert backend_updates.parse_version("opencode v2.5.1") == (2, 5, 1, ())
    assert backend_updates.compare_versions("2.5.1", "2.5.0") > 0


# ----- effort and unknown slashes, as version 2 sends them -----


def test_an_effort_the_model_does_not_offer_is_not_sent(monkeypatch):
    events = [_event("session.execution.started"), _event("session.execution.succeeded")]
    _seen, server, _worker = _turn(events, monkeypatch, model="p/m", effort="high")
    assert server.sent("POST", "/api/session")["model"] == {"id": "m", "providerID": "p"}


def test_a_slash_opencode_does_not_know_stays_an_ordinary_message(monkeypatch):
    events = [_event("session.execution.started"), _event("session.execution.succeeded")]
    _seen, server, _worker = _turn(
        events,
        monkeypatch,
        prompt="/usr/bin/env is on the path?",
        commands=[("init", "guided setup")],
    )
    assert server.sent("POST", "/api/session/ses_2/prompt") == {
        "text": "/usr/bin/env is on the path?"
    }
    assert not any(path.endswith("/command") for _method, path, _params, _body in server.calls)


def test_stop_while_opencode_2_opens_the_conversation_sends_nothing(monkeypatch):
    server = _Server()
    open_session = OpencodeWorker._v2_open_session

    def stopped(self):
        open_session(self)
        self._cancelled = True

    monkeypatch.setattr(OpencodeWorker, "_v2_open_session", stopped)
    _turn([], monkeypatch, server)
    assert [call for call in server.calls if call[1].startswith("/api/session/")] == []
