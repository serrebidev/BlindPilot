# SPDX-License-Identifier: MIT
"""Calls to Muse: what is asked of muse-cli's engine, and what is said."""

import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

import museai_call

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


@pytest.fixture
def engine(monkeypatch):
    """Run a stand-in for `muse-cli watch`; the test fills in how the call goes."""
    monkeypatch.setattr(museai_call.agent_backends, "find_backend_cli", lambda _b: "muse-cli")

    def use(body="pass"):
        def popen(argv, **kwargs):
            assert argv == ["muse-cli", "watch"]
            assert kwargs["env"]["BLINDPILOT_MUSEAI_CALL"] == "1"
            return subprocess.Popen([sys.executable, "-c", ENGINE % body], **kwargs)

        monkeypatch.setattr(museai_call, "owned_popen", popen)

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


def test_the_engine_starts_only_when_a_call_asks_for_it(monkeypatch):
    from museai_cli_patch import sitecustomize

    ran = []
    # Standard input belongs to the test runner here.
    monkeypatch.setattr(
        sitecustomize,
        "os",
        SimpleNamespace(
            environ=os.environ,
            devnull=os.devnull,
            O_RDONLY=0,
            dup=lambda fd: ran.append(f"kept {fd}") or 9,
            open=lambda *_: 8,
            dup2=lambda new, old: ran.append(f"{new} replaces {old}"),
            close=lambda _fd: None,
            fdopen=lambda fd: fd,
        ),
    )
    monkeypatch.setattr(sys, "stdin", None)
    cli = SimpleNamespace(cmd_watch=lambda _args: ran.append("watch"))
    bridge = SimpleNamespace(main=lambda argv: ran.append(argv))
    monkeypatch.setitem(sys.modules, "muse_cli", SimpleNamespace(cli=cli, bridge=bridge))
    monkeypatch.delenv("BLINDPILOT_MUSEAI_CALL", raising=False)
    sitecustomize._voice_call()
    cli.cmd_watch(None)
    monkeypatch.setenv("BLINDPILOT_MUSEAI_CALL", "1")
    cli.cmd_watch(None)
    assert ran == ["watch", "kept 0", "8 replaces 0", []]
    assert sys.stdin == 9
