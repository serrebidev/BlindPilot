# SPDX-License-Identifier: MIT
"""Calls to Muse: what is asked of muse-cli's engine, and what is said."""

import logging
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

import museai_backend
import museai_call

_LACKS_VOICE = museai_backend.museai_lacks_voice

ENGINE = """
import json, sys
def say(**data): print(json.dumps({"event": "voice_call", "data": data}), flush=True)
print("not json"); print(json.dumps({"event": "ready", "data": {}}), flush=True)
for line in sys.stdin:
    method = json.loads(line)["method"]
    if method == "voice_call_start":
        say(state="connecting"); say(state="active")
        %s
    if method == "voice_call_stop":
        say(state="ended", reason="hung up")
"""


@pytest.fixture(autouse=True)
def _no_install(monkeypatch):
    monkeypatch.setattr(museai_call.museai_backend, "museai_lacks_voice", lambda _uv: False)


@pytest.fixture
def engine(monkeypatch):
    """Run a stand-in for `muse-cli watch`; the test fills in how the call goes."""
    monkeypatch.setattr(museai_call.agent_backends, "find_backend_cli", lambda _b: "muse-cli")

    def use(body="pass"):
        def popen(argv, **kwargs):
            assert argv == ["muse-cli", "watch"]
            assert kwargs["env"]["BLINDPILOT_MUSEAI_CALL"] == "1"
            return subprocess.Popen([sys.executable, "-c", ENGINE % body], **kwargs)

        monkeypatch.setattr(museai_call, "_start_process", popen)

    return use


def _call():
    said, active = [], threading.Event()

    def on_state(state, message):
        said.append(message or state)
        if state == "active":
            active.set()

    call = museai_call.MuseCall(on_state, post=lambda fn, *args: fn(*args))
    call.start()
    return call, said, active


def _finish(call):
    call.thread.join(20)
    assert not call.thread.is_alive()
    assert call._proc is None or call._proc.poll() is not None


def test_hanging_up_ends_the_call_and_the_engine(engine):
    engine()
    call, said, active = _call()
    assert active.wait(20)
    call.hang_up()
    _finish(call)
    assert said == ["connecting", "active", "Call ended."]


def test_closing_blindpilot_hangs_up_too(engine):
    engine()
    call, _said, active = _call()
    assert active.wait(20)
    call.hang_up(closing=True)
    _finish(call)


def test_hanging_up_before_the_engine_is_up_places_no_call(engine):
    engine("raise SystemExit('the call was placed')")
    said = []
    call = museai_call.MuseCall(lambda *a: said.append(a), post=lambda fn, *a: fn(*a))
    call.hang_up()
    call.start()
    _finish(call)
    assert said == [("ended", "Call ended.")]


@pytest.mark.parametrize(
    "body,words",
    [
        (
            "say(state='ended', reason='the microphone stopped')",
            "Call ended: the microphone stopped.",
        ),
        ("say(state='error', message='No microphone')", "Call failed. No microphone."),
        (
            "say(state='error', message='Expired.', kind='auth')",
            "Call failed. Expired. Sign in to muse.ai again in Model, Manage Backends.",
        ),
        (
            "print(json.dumps({'id': 1, 'error': {'message': 'unknown method'}}), flush=True)",
            "Call failed. unknown method.",
        ),
        (
            "raise SystemExit",
            "Call failed. muse-cli stopped. Update muse.ai in Model, Manage Backends.",
        ),
    ],
)
def test_every_ending_is_said_in_words(engine, body, words):
    engine(body)
    call, said, _active = _call()
    _finish(call)
    assert said[-1] == words


def test_without_muse_cli_the_way_to_install_it_is_said(monkeypatch):
    monkeypatch.setattr(museai_call.agent_backends, "find_backend_cli", lambda _b: None)
    call, said, _active = _call()
    _finish(call)
    assert said == ["Call failed. muse.ai is not installed. Choose Model, Manage Backends."]


def test_one_menu_item_calls_and_hangs_up(monkeypatch):
    calls, said, labels = [], [], []

    class Call:
        def __init__(self, on_state):
            self.on_state, self.thread, self.hung_up = on_state, object(), []
            calls.append(self)

        def start(self):
            pass

        def hang_up(self, closing=False):
            self.hung_up.append(closing)

    monkeypatch.setattr(museai_call, "MuseCall", Call)
    monkeypatch.setattr(museai_call.sys, "platform", "win32")
    stopped = []
    frame = SimpleNamespace(
        _announce_setting=said.append,
        _muse_call_item=SimpleNamespace(SetItemLabel=labels.append),
        _voice_controller=SimpleNamespace(
            engine=SimpleNamespace(mode="wake"), stop=lambda: stopped.append(True)
        ),
    )
    museai_call.toggle(frame)
    assert stopped and museai_call.in_call(frame)
    calls[0].on_state("active", "")
    museai_call.toggle(frame)
    assert calls[0].hung_up == [False]
    calls[0].on_state("ended", "Call ended.")
    assert not museai_call.in_call(frame)
    assert said == [
        "Voice Input off. Calling Muse.",
        "Connected to Muse. Ctrl+Shift+G hangs up.",
        "Hanging up.",
        "Call ended.",
    ]
    assert [label.split("\t")[0] for label in labels] == ["Hang &Up Muse", "Call M&use"]

    museai_call.toggle(frame)
    assert museai_call.shutdown(frame) is calls[1].thread
    assert calls[1].hung_up == [True]
    before = list(said)
    calls[1].on_state("ended", "Call ended.")
    assert said == before


def test_only_a_call_starts_the_engine(monkeypatch):
    from museai_cli_patch import sitecustomize

    ran = []
    cli = SimpleNamespace(cmd_watch=lambda _args: ran.append("watch"))
    monkeypatch.setitem(sys.modules, "muse_cli", SimpleNamespace(cli=cli))
    monkeypatch.delenv("BLINDPILOT_MUSEAI_CALL", raising=False)
    sitecustomize._voice_call()
    cli.cmd_watch(None)
    assert ran == ["watch"]


@pytest.mark.parametrize("fd", ["sys.stdin.fileno()", "os.dup(0)"])
def test_the_engine_gets_its_requests_whichever_handle_it_reads(monkeypatch, fd):
    """muse-cli 0.3.35 reads standard input; a later one moves it aside first."""
    code = f"""
import os, sys, types
bridge = types.ModuleType("muse_cli.bridge")
bridge.serve = lambda backend, fd, writer: print(os.read(fd, 100), os.read(0, 1))
bridge.main = lambda argv: bridge.serve(None, {fd}, None)
cli = types.SimpleNamespace(cmd_watch=None)
package = types.ModuleType("muse_cli")
package.bridge, package.cli = bridge, cli
sys.modules.update({{"muse_cli": package, "muse_cli.bridge": bridge}})
from museai_cli_patch import sitecustomize
sitecustomize._voice_call()
cli.cmd_watch(None)
"""
    done = subprocess.run(
        [sys.executable, "-c", code],
        input=b"start",
        capture_output=True,
        env={**os.environ, "BLINDPILOT_MUSEAI_CALL": "1"},
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=60,
    )
    assert done.stdout.strip() == b"b'start' b''", done.stderr


@pytest.mark.parametrize(
    "requirements,lacks",
    [
        ('[{ name = "muse-cli" }]', True),
        ('[{ name = "muse-cli", extras = ["voice"] }]', False),
        ('[{ name = "muse-cli", specifier = "<0.4" }]', False),
        ('[{ name = "muse-cli", git = "https://example.com/m" }]', False),
    ],
)
def test_only_a_plain_uv_install_gets_voice_support(monkeypatch, tmp_path, requirements, lacks):
    (tmp_path / "muse-cli").mkdir()
    (tmp_path / "muse-cli" / "uv-receipt.toml").write_text(
        f"[tool]\nrequirements = {requirements}\n"
    )
    monkeypatch.setattr(
        museai_backend.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=f"{tmp_path}\n")
    )
    assert _LACKS_VOICE("uv") is lacks


def test_voice_support_is_installed_through_uv_before_the_call(engine, monkeypatch):
    engine()
    start = museai_call._start_process
    installs = []

    def popen(argv, **kwargs):
        if argv[1:] == ["tool", "install", "muse-cli[voice]"]:
            installs.append(argv[0])
            return subprocess.Popen([sys.executable, "-c", ""], **kwargs)
        return start(argv, **kwargs)

    monkeypatch.setattr(museai_call, "_start_process", popen)
    monkeypatch.setattr(museai_call.museai_backend, "find_uv", lambda: "uv")
    monkeypatch.setattr(museai_call.museai_backend, "museai_lacks_voice", lambda _uv: True)
    call, said, active = _call()
    assert active.wait(20)
    call.hang_up()
    _finish(call)
    assert installs == ["uv"]
    assert said == ["installing", "connecting", "active", "Call ended."]


def test_muse_cli_is_not_updated_during_a_call(engine, monkeypatch):
    import installers

    updates, log = [], []
    monkeypatch.setattr(installers, "install_museai", lambda *_a, **_k: updates.append(1) or "x")
    engine()
    call, _said, active = _call()
    assert active.wait(20)
    assert not installers._update_museai("muse-cli", log.append)
    assert not updates and "after the call" in log[0]
    call.hang_up()
    _finish(call)
    assert installers._update_museai("muse-cli", log.append)


def test_the_window_has_the_item_and_its_key_and_hangs_up_on_close(wx_app, monkeypatch, tmp_path):
    import blindpilot_app as app

    saved: dict[str, object] = {"setup_complete": True, "app_mode": "agent"}
    monkeypatch.setattr(app, "_load_config", lambda: dict(saved))
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    monkeypatch.setattr(app, "announce", lambda *_a, **_k: None)
    hung_up = []
    monkeypatch.setattr(museai_call.MuseCall, "start", lambda self: self.thread.start())
    monkeypatch.setattr(museai_call.MuseCall, "_run", lambda self: None)
    monkeypatch.setattr(
        museai_call.MuseCall, "hang_up", lambda self, closing=False: hung_up.append(closing)
    )
    frame = app.MainFrame(initial_cwd=str(tmp_path))
    try:
        item = frame._muse_call_item
        assert item.GetItemLabelText() == "Call Muse"
        key = item.GetAccel()
        assert (key.GetFlags(), key.GetKeyCode()) == (
            app.wx.ACCEL_CTRL | app.wx.ACCEL_SHIFT,
            ord("G"),
        )
        museai_call.toggle(frame)
        assert item.GetItemLabelText() == "Hang Up Muse"
        assert museai_call.shutdown(frame) is not None
        assert hung_up == [True]
    finally:
        frame.Destroy()


def test_the_engines_errors_land_in_the_call_log(engine, monkeypatch, tmp_path):
    """The engine's stderr used to go to DEVNULL, so a call that failed
    in its audio layer left nothing anywhere. It is appended to a file
    in the log directory now, where a bug report can reach it."""
    monkeypatch.setattr(museai_call.diagnostics, "log_dir", lambda: tmp_path)
    engine('print("engine trouble", file=sys.stderr, flush=True)')
    call, _said, active = _call()
    assert active.wait(20)
    call.hang_up()
    _finish(call)
    assert "engine trouble" in (tmp_path / museai_call.ENGINE_LOG_NAME).read_text(encoding="utf-8")


def test_a_failed_call_is_logged_with_its_reason(engine, caplog):
    """The words a call ends with are in the log as well as said, so a
    failure reported later can be checked against what happened."""
    engine("say(state='error', message='No microphone')")
    with caplog.at_level(logging.WARNING, logger="blindpilot.museai_call"):
        call, _said, _active = _call()
        _finish(call)
    assert any("No microphone" in record.getMessage() for record in caplog.records)


def test_the_engines_exit_code_is_logged(engine, caplog):
    """An engine that stops mid-call says so in the log, with the code
    it exited with; a clean exit logs nothing at warning level."""
    engine("raise SystemExit(3)")
    with caplog.at_level(logging.WARNING, logger="blindpilot.museai_call"):
        call, _said, _active = _call()
        _finish(call)
    assert any("code 3" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("platform, named", [("linux", True), ("darwin", False)])
def test_a_call_on_linux_has_a_remembered_volume_of_its_own(engine, monkeypatch, platform, named):
    """Muse's voice comes through aplay. Under aplay's own name it took on a
    volume turned down for something else, and Muse could not be heard."""
    engine()
    environments = []
    popen = museai_call._start_process

    def start(argv, **kwargs):
        environments.append(kwargs["env"])
        return popen(argv, **kwargs)

    monkeypatch.delenv("PULSE_PROP_OVERRIDE", raising=False)
    monkeypatch.setattr(museai_call, "_start_process", start)
    monkeypatch.setattr(museai_call.sys, "platform", platform)
    call, _said, active = _call()
    assert active.wait(20)
    call.hang_up()
    _finish(call)
    expected = "application.name='Muse call'" if named else None
    assert environments[0].get("PULSE_PROP_OVERRIDE") == expected


def test_a_call_that_ends_after_blindpilot_closed_is_not_a_crash(engine):
    """wx.CallAfter asserts once the app is gone; the thread used to die of it."""
    engine("say(state='ended', reason='hung up')")
    crashes = []

    def post(_fn, state, _message):
        if state == "ended":
            raise AssertionError("No wx.App created yet")

    call = museai_call.MuseCall(lambda *_args: None, post=post)
    run = call._run

    def guarded():
        try:
            run()
        except BaseException as error:
            crashes.append(error)

    call.thread = threading.Thread(target=guarded, daemon=True)
    call.start()
    _finish(call)
    assert crashes == []
