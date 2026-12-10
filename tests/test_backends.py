"""Backend-neutral behavior and provider adapter regression tests."""

from __future__ import annotations

import io
import json
import os
import platform
import threading
import time
from types import SimpleNamespace

import pytest

from backend_workers.codex_worker import CodexWorker
from backend_workers.freebuff_worker import FreebuffWorker
from backend_workers.opencode_worker import OpencodeWorker
import agent_backends
import process_utils
import questions
from agent_backends import (
    BACKEND_CLAUDE,
    BACKEND_CODEX,
    BACKEND_FREEBUFF,
    BACKEND_OPENCODE,
    backend_auth_ok,
    backend_label,
    backend_status,
    codex_model_options,
    freebuff_model_options,
    normalize_backend,
    set_freebuff_model,
)
from backend_workers import worker_type
from claude_worker import ClaudeWorker


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    """Look for a CLI in a home directory this test owns.

    Requested rather than autouse: the tests that go looking for one are
    spread through this file, and the rest have no business having their home
    moved out from under them.
    """
    monkeypatch.setattr(agent_backends.Path, "home", classmethod(lambda _cls: tmp_path))
    return tmp_path


def _callbacks() -> dict:
    return {
        "on_session": lambda _value: None,
        "on_started": lambda: None,
        "on_activity": lambda _kind, _value: None,
        "on_complete": lambda _value: None,
        "on_failed": lambda _value: None,
        "on_done": lambda: None,
    }


def test_backend_names_are_normalized_and_claude_is_the_fallback():
    assert normalize_backend(None) == BACKEND_CLAUDE
    assert normalize_backend("CODEX") == BACKEND_CODEX
    assert normalize_backend("Free Buff") == BACKEND_FREEBUFF
    assert normalize_backend("unknown") == BACKEND_CLAUDE
    assert backend_label(BACKEND_FREEBUFF) == "FreeBuff"


def test_freebuff_auth_requires_a_complete_parseable_credential(monkeypatch, tmp_path, fake_home):
    credential = tmp_path / ".config" / "manicode" / "credentials.json"
    credential.parent.mkdir(parents=True)
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")

    credential.write_text("not json", encoding="utf-8")
    assert not backend_auth_ok(BACKEND_FREEBUFF)
    credential.write_text(json.dumps({"default": {"authToken": "token"}}), encoding="utf-8")
    assert not backend_auth_ok(BACKEND_FREEBUFF)
    credential.write_text(
        json.dumps(
            {
                "default": {
                    "authToken": "token",
                    "fingerprintId": "id",
                    "fingerprintHash": "hash",
                }
            }
        ),
        encoding="utf-8",
    )
    assert backend_auth_ok(BACKEND_FREEBUFF)


def test_worker_type_selects_each_provider():
    assert worker_type(BACKEND_CLAUDE) is ClaudeWorker
    assert worker_type(BACKEND_CODEX) is CodexWorker
    assert worker_type(BACKEND_FREEBUFF) is FreebuffWorker


def test_every_backend_answers_every_account_question_the_app_asks():
    """No backend may fall through to another backend's answer.

    The account chains this replaced each ended in a fallback: an unchecked
    backend answered "not signed in". A missing adapter is now a KeyError
    here, where it costs a test run rather than a silently wrong window.
    """
    assert set(agent_backends.ADAPTERS) == set(agent_backends.BACKENDS)
    for backend, adapter in agent_backends.ADAPTERS.items():
        for field in ("auth_ok", "account_lines", "usage_lines"):
            assert callable(getattr(adapter, field)), f"{backend} is missing {field}"


def test_codex_catalog_includes_all_reported_reasoning_levels(monkeypatch, tmp_path):
    payload = {
        "models": [
            {
                "slug": "gpt-test",
                "supported_reasoning_levels": [
                    {"effort": "low"},
                    {"effort": "max"},
                    {"effort": "ultra"},
                ],
            }
        ]
    }
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    monkeypatch.setattr(
        agent_backends.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps(payload)),
    )
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "missing"))

    models, efforts, current_model, current_effort, error = codex_model_options()

    assert models == ["gpt-test"]
    assert efforts == ["low", "max", "ultra"]
    assert current_model == ""
    assert current_effort == ""
    assert error == ""


# A stand-in for the two forms of `codex debug models`: the refreshing form
# (no extra flags) and the installed-release copy (`--bundled`). Each entry is
# the JSON that form would print, or None for a form that cannot be run.
#
# Only the model probe is recorded and answered. Building the child's
# environment runs the user's own login shell for its PATH on POSIX, through
# the same `subprocess.run`, and recording that made the call list carry
# `printf '%s\n' "$PATH"` ahead of the probe on Linux and macOS while passing
# on Windows, where the PATH is read from the environment instead. Anything
# that is not the probe is answered empty, which is a PATH with nothing in it.
def _codex_models_run(payloads: dict[tuple[str, ...], object]):
    calls: list[tuple[str, ...]] = []

    def run(command, **_kwargs):
        if tuple(command[1:3]) != ("debug", "models"):
            return SimpleNamespace(stdout="", returncode=0)
        extra = tuple(command[3:])
        calls.append(extra)
        payload = payloads.get(extra)
        if payload is None:
            raise OSError("Codex could not be asked")
        return SimpleNamespace(stdout=json.dumps(payload))

    return run, calls


def test_the_codex_call_list_ignores_a_command_that_is_not_the_model_probe():
    """The fake must not record the login-shell PATH probe as a model read.

    That probe only happens where `platform.system()` is not Windows, so a test
    that records every call passes here and fails on Linux and macOS.
    """
    run, calls = _codex_models_run({(): {"models": [{"slug": "gpt-6-sol"}]}})

    run(["codex", "debug", "models"])
    run(["/bin/sh", "-l", "-c", "printf '%s\\n' \"$PATH\""])

    assert calls == [()]


def test_codex_offers_only_the_models_the_service_still_lists(monkeypatch, tmp_path):
    """The bug this closes: a model the service retired stayed on offer, and a
    hidden internal one was offered at all, because BlindPilot read the copy
    bundled in the installed binary instead of the refreshed catalog."""
    live = {
        "models": [
            {"slug": "gpt-6-sol", "visibility": "list"},
            {"slug": "gpt-reserve", "visibility": "hide"},
            {"slug": "codex-auto-review", "visibility": "hide"},
        ]
    }
    bundled = {
        "models": [
            {"slug": "gpt-6-sol", "visibility": "list"},
            {"slug": "gpt-5.5", "visibility": "list"},
        ]
    }
    run, calls = _codex_models_run({(): live, ("--bundled",): bundled})
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    monkeypatch.setattr(agent_backends.subprocess, "run", run)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "missing"))

    models, _efforts, _current, _effort, error = codex_model_options()

    assert models == ["gpt-6-sol"]
    assert error == ""
    assert calls[0] == (), "the refreshing form must be asked first"
    assert ("--bundled",) not in calls, (
        "the installed copy must not be read when the service answers"
    )


def test_codex_falls_back_to_the_installed_copy_when_the_service_is_unreachable(
    monkeypatch, tmp_path
):
    bundled = {"models": [{"slug": "gpt-6-sol", "visibility": "list"}]}
    run, calls = _codex_models_run({("--bundled",): bundled})
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    monkeypatch.setattr(agent_backends.subprocess, "run", run)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "missing"))

    models, _efforts, _current, _effort, error = codex_model_options()

    assert models == ["gpt-6-sol"]
    assert calls == [(), ("--bundled",)]
    assert "refresh" in error and "installed release" in error


def test_codex_permission_modes_translate_to_native_sandboxes():
    assert CodexWorker._policy("plan") == (
        "never",
        {"type": "readOnly", "networkAccess": False},
    )


def test_codex_auto_hands_approvals_to_its_automatic_review():
    """Auto asks, but Codex's own reviewer answers; no other mode uses it."""
    assert CodexWorker._policy("auto")[0] == "on-request"
    assert CodexWorker._reviewer("auto") == {"approvalsReviewer": "auto_review"}
    assert CodexWorker._reviewer("default") == {}
    assert CodexWorker._policy("dontAsk")[0] == "never"


def test_codex_automatic_review_decisions_are_said():
    line = agent_backends.auto_review_line(
        {
            "review": {"status": "denied", "riskLevel": "high", "rationale": "Deletes files"},
            "action": {"type": "command", "command": "rm -rf build", "cwd": "/p", "source": "x"},
        }
    )
    assert line == "Automatic review denied running rm -rf build, high risk: Deletes files."
    assert agent_backends.auto_review_line({"review": {"status": "inProgress"}}) == ""
    assert (
        agent_backends.auto_review_line({"review": {"status": "approved"}, "action": None})
        == "Automatic review approved a request."
    )


def test_codex_app_server_prefers_packaged_windows_binary(monkeypatch, tmp_path):
    wrapper = tmp_path / "npm" / "codex.cmd"
    native = (
        tmp_path
        / "npm"
        / "node_modules"
        / "@openai"
        / "codex"
        / "node_modules"
        / "@openai"
        / "codex-win32-x64"
        / "vendor"
        / "target"
        / "bin"
        / "codex.exe"
    )
    native.parent.mkdir(parents=True)
    native.touch()
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")

    assert agent_backends._codex_app_server_binary(str(wrapper)) == str(native)
    assert CodexWorker._policy("acceptEdits")[0] == "on-request"


def test_codex_app_server_finds_the_hoisted_windows_binary(monkeypatch, tmp_path):
    """npm hoists the platform package beside @openai/codex, not inside it.

    That is the layout a plain `npm install -g @openai/codex` produces
    (issue #150): the only nested copy exists when npm could not hoist.
    Missing the hoisted one fell back to the codex.cmd wrapper, which
    CreateProcess cannot run, and every Codex turn died with WinError 5.
    """
    wrapper = tmp_path / "npm" / "codex.cmd"
    native = (
        tmp_path
        / "npm"
        / "node_modules"
        / "@openai"
        / "codex-win32-x64"
        / "vendor"
        / "x86_64-pc-windows-msvc"
        / "bin"
        / "codex.exe"
    )
    native.parent.mkdir(parents=True)
    native.touch()
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")

    assert agent_backends._codex_app_server_binary(str(wrapper)) == str(native)
    assert CodexWorker._policy("bypassPermissions") == (
        "never",
        {"type": "dangerFullAccess"},
    )


def test_codex_stream_deltas_become_one_accessible_activity_row():
    events = []
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: events.append((kind, value))
    worker = CodexWorker("test", None, ".", "default", **callbacks)
    worker._assistant_delta_seen.add("message-1")
    worker._assistant_streams["message-1"] = ["Blind", "Pilot", " ready."]
    worker._assistant_parts.extend(["Blind", "Pilot", " ready."])

    worker._item_completed({"id": "message-1", "type": "agentMessage", "text": "BlindPilot ready."})

    assert events == [("assistant", "BlindPilot ready.")]
    assert "".join(worker._assistant_parts) == "BlindPilot ready."


def test_freebuff_catalog_is_discovered_at_runtime_and_preferred_is_default(
    monkeypatch, tmp_path, fake_home
):
    wrapper = tmp_path / "npm" / "freebuff.cmd"
    readme = wrapper.parent / "node_modules" / "freebuff" / "README.md"
    executable = tmp_path / ".config" / "manicode" / "freebuff.exe"
    readme.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    wrapper.touch()
    readme.write_text("GLM 5.3 Flash\nGPT Next\n", encoding="utf-8")
    executable.write_text(
        'glm="z-ai/glm-5.3-flash",next="openai/gpt-next";'
        'a={id:glm,displayName:"GLM 5.3 Flash",availability:"always"};'
        'b={id:next,displayName:"GPT Next",availability:"always"};',
        encoding="latin-1",
    )
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    # BlindPilot's own config lives under APPDATA on Windows, and selecting a
    # model writes there, so it has to be redirected as well as the home path.
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: str(wrapper))
    agent_backends.invalidate_backend_cache(agent_backends.BACKEND_FREEBUFF)

    models, current, error = freebuff_model_options()

    assert models == ["z-ai/glm-5.3-flash", "openai/gpt-next"]
    assert current == "z-ai/glm-5.3-flash"
    assert error == ""

    set_freebuff_model("openai/gpt-next")
    models, current, _error = freebuff_model_options()
    assert current == "openai/gpt-next"
    settings = json.loads(
        (tmp_path / ".config" / "manicode" / "settings.json").read_text(encoding="utf-8")
    )
    assert settings["freebuffModel"] == "openai/gpt-next"


def test_freebuff_catalog_keeps_the_current_off_peak_preferred_model(
    monkeypatch, tmp_path, fake_home
):
    """Freebuff 0.0.152 changed its top model from always to off_peak_only."""
    wrapper = tmp_path / "npm" / "freebuff.cmd"
    readme = wrapper.parent / "node_modules" / "freebuff" / "README.md"
    executable = tmp_path / ".config" / "manicode" / "freebuff.exe"
    readme.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    wrapper.touch()
    readme.write_text("GLM 5.3 Flash\nDeepSeek V4 Flash\n", encoding="utf-8")
    executable.write_text(
        'glm="z-ai/glm-5.3-flash",flash="deepseek/deepseek-v4-flash";'
        'a={id:glm,displayName:"GLM 5.3 Flash",availability:"off_peak_only"};'
        'b={id:flash,displayName:"DeepSeek V4 Flash",availability:"always"};',
        encoding="latin-1",
    )
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: str(wrapper))
    agent_backends.invalidate_backend_cache(agent_backends.BACKEND_FREEBUFF)

    models, current, error = freebuff_model_options()

    assert models == ["z-ai/glm-5.3-flash", "deepseek/deepseek-v4-flash"]
    assert current == "z-ai/glm-5.3-flash"
    assert error == ""


def test_freebuff_catalog_keeps_a_model_the_readme_names_without_its_date(
    monkeypatch, tmp_path, fake_home
):
    """A release date on the display name must not hide the model.

    FreeBuff renamed "DeepSeek V4 Pro" to "DeepSeek V4 Pro 08/13" in the binary
    and left the README undated. Reading the two as different models dropped the
    preferred model out of the catalog, which quietly handed every conversation
    to whatever was left.
    """
    wrapper = tmp_path / "npm" / "freebuff.cmd"
    readme = wrapper.parent / "node_modules" / "freebuff" / "README.md"
    executable = tmp_path / ".config" / "manicode" / "freebuff.exe"
    readme.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    wrapper.touch()
    readme.write_text("DeepSeek V4 Flash 07/31, GLM 5.3 Flash, and GPT Next.\n", encoding="utf-8")
    executable.write_text(
        'glm="z-ai/glm-5.3-flash",flash="deepseek/deepseek-v4-flash",'
        'next="openai/gpt-next";'
        'a={id:flash,displayName:"DeepSeek V4 Flash 07/31",availability:"always"};'
        'b={id:glm,displayName:"GLM 5.3 Flash 08/13",availability:"always"};'
        'c={id:next,displayName:"GPT Next",availability:"always"};',
        encoding="latin-1",
    )
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: str(wrapper))
    agent_backends.invalidate_backend_cache(agent_backends.BACKEND_FREEBUFF)

    models, current, error = freebuff_model_options()

    assert models[0] == "z-ai/glm-5.3-flash"
    assert "deepseek/deepseek-v4-flash" in models
    assert current == "z-ai/glm-5.3-flash"
    assert error == ""


def test_freebuff_falls_back_to_preferred_rather_than_freebuffs_own_setting(
    monkeypatch, tmp_path, fake_home
):
    """With no BlindPilot record, the preferred model wins over FreeBuff's."""
    wrapper = tmp_path / "npm" / "freebuff.cmd"
    readme = wrapper.parent / "node_modules" / "freebuff" / "README.md"
    executable = tmp_path / ".config" / "manicode" / "freebuff.exe"
    readme.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    wrapper.touch()
    readme.write_text("DeepSeek V4 Flash 07/31 and GLM 5.3 Flash.\n", encoding="utf-8")
    executable.write_text(
        'glm="z-ai/glm-5.3-flash",flash="deepseek/deepseek-v4-flash";'
        'a={id:flash,displayName:"DeepSeek V4 Flash 07/31",availability:"always"};'
        'b={id:glm,displayName:"GLM 5.3 Flash 08/13",availability:"always"};',
        encoding="latin-1",
    )
    settings = executable.parent / "settings.json"
    settings.write_text(json.dumps({"freebuffModel": "deepseek/deepseek-v4-flash"}), "utf-8")
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: str(wrapper))
    agent_backends.invalidate_backend_cache(agent_backends.BACKEND_FREEBUFF)

    _models, current, _error = freebuff_model_options()

    assert current == "z-ai/glm-5.3-flash"


def test_freebuff_picker_navigation_uses_runtime_model_order():
    visible = """
│   DeepSeek V4 Pro          Deep reasoning │
│   GPT-5.6 Luna             Thinks hard    │
│   MiniMax M3               Fastest        │
│ › DeepSeek V4 Flash 07/31  Recommended    │
"""
    models = [
        "deepseek/deepseek-v4-pro",
        "openai/gpt-5.6-luna",
        "minimax/minimax-m3",
        "deepseek/deepseek-v4-flash",
    ]

    options, focused = agent_backends._freebuff_picker_options(visible, models)

    assert options == models
    assert focused == 3


def test_freebuff_screen_parser_returns_reasoning_and_clean_answer():
    worker = FreebuffWorker(
        "Reply with exactly: BlindPilot FreeBuff adapter ready.",
        None,
        ".",
        "default",
        **_callbacks(),
    )
    screen = """
Reply with exactly: BlindPilot FreeBuff adapter ready.
• Thinking
  The user requested an exact reply.
BlindPilot FreeBuff adapter ready.
⎘ • 6s • △▽
DeepSeek V3 unlimited ✕ End session
│ Store memory and run governed workloads. Ad │
│ Learn More mongodb.com │
│ Start Monetizing  trygravity.ai │
│ Get API Access  baseten.co │
│ deduplication cuts backup storage costs by 50%. │
│ ▸ basher ● running │
│ command output that is not part of the answer │
│ ▸ basher completed ✓ │
Enter a coding task or / for commands
"""

    thinking, answer = worker._freebuff_sections(screen)

    assert thinking == "The user requested an exact reply."
    assert answer == "BlindPilot FreeBuff adapter ready."


def test_freebuff_reads_the_answer_as_the_terminal_paints_it():
    """The chat file is only saved once the reply is finished.

    Everything read out while a turn is running therefore comes off the screen,
    one finished sentence at a time, and each frame must add to the reading
    rather than repeat it.
    """
    events = []
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: events.append((kind, value))
    worker = FreebuffWorker("test", None, ".", "default", **callbacks)

    spoken = worker._emit_screen_delta("assistant", "", "The sky is blue. Sunlight is")
    assert events == [("assistant", "The sky is blue.")]
    assert spoken == "The sky is blue."

    # The rest of that sentence is still half-written, so nothing new is read.
    spoken = worker._emit_screen_delta("assistant", spoken, "The sky is blue. Sunlight is made")
    assert len(events) == 1

    spoken = worker._emit_screen_delta(
        "assistant", spoken, "The sky is blue. Sunlight is made of many colors. And"
    )
    assert events[-1] == ("assistant", "Sunlight is made of many colors.")

    # The terminal repaints from nothing between frames; that is not an answer.
    assert worker._emit_screen_delta("assistant", spoken, "The sky is") == spoken
    assert len(events) == 2

    # The turn ends holding a sentence that never finished. It is still the
    # answer, so it is released whole.
    worker._emit_screen_delta(
        "assistant",
        spoken,
        "The sky is blue. Sunlight is made of many colors. And blue scatters most",
        whole=True,
    )
    assert events[-1] == ("assistant", "And blue scatters most")


def test_freebuff_rejoins_lines_the_terminal_wrapped():
    """A wrapped line is not the end of a sentence, and must not read as one."""
    wrapped = (
        "Sunlight is made of many colors, and blue scatters more than the\n"
        "others do.\n"
        "That is the whole of it."
    )

    assert agent_backends._unwrap_screen_text(wrapped) == (
        "Sunlight is made of many colors, and blue scatters more than the others do.\n"
        "That is the whole of it."
    )


def test_freebuff_keeps_reading_where_it_left_off_after_the_screen_scrolls():
    """Once the answer is taller than the terminal, the top scrolls away."""
    assert agent_backends._append_delta("one two three", "one two three four") == "four"
    assert agent_backends._append_delta("one two three", "two three four") == "four"
    assert agent_backends._append_delta("one two three", "one two three") == ""
    assert agent_backends._append_delta("", "one two") == "one two"
    # The terminal revises where it broke a line as the text below it grows.
    # The same words rewrapped are not new words.
    assert agent_backends._append_delta("Tips: 1.", "Tips:\n1.") == ""
    assert agent_backends._append_delta("Tips: 1.", "Tips:\n1. Be clear.") == "Be clear."


def test_freebuff_finishes_reading_an_answer_that_scrolled_out_of_view():
    """The saved chat is the whole answer; the screen only ever held part.

    What was read came off the terminal, without the Markdown the answer was
    written in, so the two are compared by their letters and digits alone.
    """
    answer = "**Rain** falls. It waters the fields. Then it stops."

    assert agent_backends._unspoken_tail("Rain falls. It waters the fields.", answer) == (
        "Then it stops."
    )
    assert agent_backends._unspoken_tail(answer, answer) == ""
    assert agent_backends._unspoken_tail("", answer) == answer


def test_freebuff_prewarmed_terminal_is_only_taken_for_the_message_it_fits():
    """A terminal started ahead of time is bound to one conversation.

    FreeBuff is told which chat to resume and which model to use when it starts,
    so a waiting terminal cannot serve a different one. It also keeps the record
    of which chats existed before it started, because it creates the chat for a
    new conversation as it starts, and that record is what identifies it.
    """
    killed: list[str] = []
    holding = {
        "key": (os.path.abspath("work"), "chat-1", "deepseek/deepseek-v4-pro"),
        "pty": "terminal",
        "read": lambda _timeout: "",
        "ended": threading.Event(),
        "before": {"chat-0": 1.0},
        "expires": time.monotonic() + 60,
    }
    agent_backends._freebuff_prewarm = holding
    try:
        assert (
            agent_backends._take_freebuff_prewarm("work", "chat-2", "deepseek/deepseek-v4-pro")
            is None
        )
        assert agent_backends._freebuff_prewarm is None
        assert holding["ended"].is_set()

        holding["ended"] = threading.Event()
        agent_backends._freebuff_prewarm = holding
        taken = agent_backends._take_freebuff_prewarm("work", "chat-1", "deepseek/deepseek-v4-pro")
        assert taken is not None
        assert taken["pty"] == "terminal"
        assert taken["before"] == {"chat-0": 1.0}
        assert not taken["ended"].is_set()
        assert agent_backends._freebuff_prewarm is None
    finally:
        agent_backends._freebuff_prewarm = None
    assert killed == []


def test_freebuff_prewarmed_terminal_is_dropped_once_it_is_too_old():
    holding = {
        "key": (os.path.abspath("work"), "", "deepseek/deepseek-v4-pro"),
        "pty": "terminal",
        "read": lambda _timeout: "",
        "ended": threading.Event(),
        "before": {},
        "expires": time.monotonic() - 1,
    }
    agent_backends._freebuff_prewarm = holding
    try:
        assert (
            agent_backends._take_freebuff_prewarm("work", None, "deepseek/deepseek-v4-pro") is None
        )
        assert holding["ended"].is_set()
    finally:
        agent_backends._freebuff_prewarm = None


def test_a_prewarm_before_any_model_was_chosen_fits_the_turn_that_follows(monkeypatch):
    # On a fresh install nothing has recorded a choice. The prewarm was keyed
    # on "" while the turn resolved to the preferred model, so the waiting
    # terminal was killed at take every time, and the "" also sent
    # set_freebuff_model scanning the whole binary under the prewarm lock.
    monkeypatch.setattr(agent_backends, "_freebuff_prewarm", None)
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(agent_backends, "_read_freebuff_choice", lambda: "")
    chosen: list[str] = []
    monkeypatch.setattr(agent_backends, "set_freebuff_model", chosen.append)
    monkeypatch.setattr(agent_backends, "_freebuff_chat_dirs", lambda _cwd: {})
    terminal = object()
    monkeypatch.setattr(
        agent_backends, "_spawn_freebuff_pty", lambda *_args: (terminal, lambda _timeout: "")
    )

    agent_backends.prewarm_freebuff(".", None, "")
    _wait_for(lambda: agent_backends._freebuff_prewarm is not None)
    try:
        taken = agent_backends._take_freebuff_prewarm(
            ".", None, agent_backends.FREEBUFF_PREFERRED_MODEL
        )
    finally:
        agent_backends._freebuff_prewarm = None

    assert taken is not None and taken["pty"] is terminal
    assert chosen == [agent_backends.FREEBUFF_PREFERRED_MODEL]


def test_a_powershell_script_is_not_offered_as_a_cli(monkeypatch, tmp_path):
    # Popen cannot run a .ps1 (WinError 193), so finding one is worse than
    # finding nothing: every turn fails instead of the wizard offering to install.
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setattr(agent_backends, "blindpilot_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(agent_backends.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(agent_backends.process_utils, "which_without_cwd", lambda _name: None)
    managed, appdata = tmp_path / "data" / "npm", tmp_path / "appdata" / "npm"
    for folder in (managed, appdata):
        folder.mkdir(parents=True)
        (folder / "codex.ps1").write_text("", encoding="utf-8")

    assert agent_backends.find_backend_cli(BACKEND_CODEX) is None

    (appdata / "codex.cmd").write_text("", encoding="utf-8")
    assert agent_backends.find_backend_cli(BACKEND_CODEX) == str(appdata / "codex.cmd")


def test_freebuff_chat_discovery_searches_all_project_buckets(monkeypatch, tmp_path, fake_home):
    project_root = tmp_path / ".config" / "manicode" / "projects"
    chat = project_root / "different-git-root" / "chats" / "session-id"
    chat.mkdir(parents=True)

    found = agent_backends._freebuff_chat_dirs(str(tmp_path / "workspace"))

    assert "session-id" in found
    assert found["session-id"] == chat.stat().st_mtime
    assert agent_backends._freebuff_chat_path(str(tmp_path / "workspace"), "session-id") == chat


def test_freebuff_structured_chat_reports_progress_and_authoritative_completion(
    monkeypatch, tmp_path, fake_home
):
    chat = tmp_path / ".config" / "manicode" / "projects" / "project" / "chats" / "session-id"
    chat.mkdir(parents=True)
    messages = [
        {"variant": "user", "content": "Do the work"},
        {
            "id": "ai-1",
            "variant": "ai",
            "blocks": [
                {"type": "text", "textType": "reasoning", "content": "Inspecting config"},
                {
                    "type": "agent",
                    "agentId": "tool-1",
                    "agentName": "basher",
                    "status": "complete",
                },
                {"type": "text", "textType": "text", "content": "Configuration updated."},
            ],
        },
    ]
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")
    log = chat / "log.jsonl"
    log.write_text('{"msg":"old Main prompt finished"}\n', encoding="utf-8")
    offset = log.stat().st_size
    with log.open("a", encoding="utf-8") as handle:
        handle.write('{"msg":"Main prompt finished"}\n')

    answer_id, thinking, answer, agents = agent_backends._freebuff_chat_snapshot(chat)

    assert answer_id == "ai-1"
    assert thinking == "Inspecting config"
    assert answer == "Configuration updated."
    assert [agent[:3] for agent in agents] == [("tool-1", "basher", "complete")]
    assert agent_backends._freebuff_run_status(chat, offset) == "complete"
    assert agent_backends._freebuff_run_status(chat, log.stat().st_size) == ""


def test_freebuff_finished_turn_can_still_hold_an_agent_marked_running(
    monkeypatch, tmp_path, fake_home
):
    """A completed FreeBuff turn can carry an agent block that says "running".

    FreeBuff writes an agent block the moment the spawn tool is called, keyed
    `<spawnToolCallId>-<index>` and carrying no blocks of its own, and replaces
    it once the agent actually reports. A spawn that never produced anything
    leaves that placeholder behind at "running" for good, in the newest answer
    message - which is the one `_freebuff_chat_snapshot` reads and the one
    `agent_states` is built from.

    This is taken from a real chat on disk, not imagined: the turn finished, the
    answer was written, "Main prompt finished" was the last line of the log, and
    the placeholder still said running. So the end of a FreeBuff turn must not
    be made conditional on every agent reaching "complete" - the run status is
    the authority, and waiting on the agents would hang this turn until the
    hour-long deadline rather than ending it early.
    """
    chat = tmp_path / ".config" / "manicode" / "projects" / "project" / "chats" / "session-id"
    chat.mkdir(parents=True)
    messages = [
        {
            "id": "ai-1",
            "variant": "ai",
            "blocks": [
                {
                    "type": "agent",
                    "agentId": "7ObcZKxPdBw",
                    "agentName": "basher",
                    "spawnToolCallId": "7OZig1YvntU",
                    "status": "complete",
                    "blocks": [{"type": "text", "content": "done"}],
                },
                {
                    # Spawned, never reported, never replaced.
                    "type": "agent",
                    "agentId": "7ObcAqmVj38-0",
                    "agentName": "basher",
                    "spawnToolCallId": "7ObcAqmVj38",
                    "status": "running",
                    "blocks": [],
                },
                {"type": "text", "textType": "text", "content": "Both numbers are 15 and 56."},
            ],
        },
    ]
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")
    (chat / "log.jsonl").write_text(
        '{"msg":"End agent basher step 4"}\n{"msg":"Main prompt finished"}\n',
        encoding="utf-8",
    )

    _answer_id, _thinking, answer, agents = agent_backends._freebuff_chat_snapshot(chat)

    assert answer == "Both numbers are 15 and 56."
    assert ("7ObcAqmVj38-0", "basher", "running") in [agent[:3] for agent in agents]
    # The two coexist. The run is over and an agent still says it is going.
    assert agent_backends._freebuff_run_status(chat) == "complete"
    assert [agent for agent in agents if agent[2] not in ("complete", "completed")]


def test_freebuff_structured_chat_reports_interruption(tmp_path):
    chat = tmp_path / "chat"
    chat.mkdir()
    (chat / "log.jsonl").write_text(
        '{"msg":"Agent run cancelled by user (abort error)"}\n', encoding="utf-8"
    )

    assert agent_backends._freebuff_run_status(chat) == "cancelled"


def test_freebuff_resumed_chat_separates_the_new_answer_from_the_previous_one(tmp_path):
    """A resumed turn must not replay the answer it was resumed from.

    FreeBuff rewrites the whole chat file on every save, so the text alone
    cannot say whether an answer is new.  The message id can, and it is what
    the worker uses to decide when this turn's answer has actually started.
    """
    chat = tmp_path / "chat"
    chat.mkdir()
    messages = [
        {"id": "divider-1", "variant": "ai", "blocks": [{"type": "mode-divider"}]},
        {"id": "user-1", "variant": "user", "content": "First"},
        {
            "id": "ai-first",
            "variant": "ai",
            "blocks": [{"type": "text", "textType": "text", "content": "apple"}],
        },
    ]
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")

    # What the worker records before it sends the resumed prompt.
    assert agent_backends._freebuff_answer_id(chat) == "ai-first"

    # FreeBuff opens the next turn with a divider before writing any reply, and
    # the divider must not be mistaken for the turn's answer.
    messages.append({"id": "divider-2", "variant": "ai", "blocks": [{"type": "mode-divider"}]})
    messages.append({"id": "user-2", "variant": "user", "content": "Second"})
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")
    assert agent_backends._freebuff_chat_snapshot(chat)[0] == "ai-first"

    messages.append(
        {
            "id": "ai-second",
            "variant": "ai",
            "blocks": [{"type": "text", "textType": "text", "content": "banana"}],
        }
    )
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")
    answer_id, _thinking, answer, _agents = agent_backends._freebuff_chat_snapshot(chat)

    assert answer_id == "ai-second"
    assert answer == "banana"


def test_freebuff_snapshot_drops_the_interruption_marker_from_kept_text(tmp_path):
    """Closing the hidden terminal stamps the marker onto the text it produced."""
    chat = tmp_path / "chat"
    chat.mkdir()
    messages = [
        {
            "id": "ai-1",
            "variant": "ai",
            "blocks": [
                {
                    "type": "text",
                    "textType": "text",
                    "content": "apple\n\n[response interrupted]",
                }
            ],
        }
    ]
    (chat / "chat-messages.json").write_text(json.dumps(messages), encoding="utf-8")

    assert agent_backends._freebuff_chat_snapshot(chat)[2] == "apple"


def test_backend_processes_are_launched_without_a_console_window():
    """A windowed app has no console to inherit, so children must not get one.

    Without this flag Windows gives every console child a brand new terminal:
    it appears on screen, takes focus from the screen reader, and for the agent
    CLI it stays there for the whole turn.  Elsewhere there is no such flag and
    the keyword has to be absent, not zero, or ``subprocess`` rejects it.
    """
    if platform.system() == "Windows":
        assert process_utils.CREATE_NO_WINDOW == 0x08000000
        assert process_utils.no_window_kwargs() == {"creationflags": 0x08000000}
    else:
        assert process_utils.CREATE_NO_WINDOW == 0
        assert process_utils.no_window_kwargs() == {}


def test_a_worker_that_fails_to_launch_codex_reports_why(monkeypatch):
    """The launch-flag assertion this test used to be named for is now
    covered by test_codex_pool.py's tests of `_start_codex_server` directly;
    what is still only checked here is the message a worker's `on_failed`
    gets when the launch it asked the pool for raises."""
    captured: dict = {}

    def fake_popen(_args, **kwargs):
        captured.update(kwargs)
        raise OSError("stop here; the launch arguments are what matter")

    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    monkeypatch.setattr(agent_backends.subprocess, "Popen", fake_popen)
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_failed"] = failures.append
    worker = CodexWorker("test", None, ".", "default", **callbacks)

    worker._do_run()

    assert failures and failures[0].startswith("Failed to launch Codex")
    # CREATE_SUSPENDED (4) joins CREATE_NO_WINDOW only on Windows; POSIX
    # Popen rejects creationflags outright.
    suspended = 4 if platform.system() == "Windows" else 0
    assert captured.get("creationflags", 0) == process_utils.CREATE_NO_WINDOW | suspended


def test_freebuff_keeps_its_choice_when_freebuff_resets_its_own_setting(
    monkeypatch, tmp_path, fake_home
):
    """FreeBuff rewrites its settings to the model it recommends after a turn.

    Reading that back as the user's choice downgraded every following turn to
    the recommendation, so BlindPilot keeps its own record and prefers it.
    """
    wrapper = tmp_path / "npm" / "freebuff.cmd"
    readme = wrapper.parent / "node_modules" / "freebuff" / "README.md"
    executable = tmp_path / ".config" / "manicode" / "freebuff.exe"
    settings = executable.parent / "settings.json"
    readme.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    wrapper.touch()
    readme.write_text("GLM 5.3 Flash\nDeepSeek V4 Flash\n", encoding="utf-8")
    executable.write_text(
        'glm="z-ai/glm-5.3-flash",flash="deepseek/deepseek-v4-flash";'
        'a={id:glm,displayName:"GLM 5.3 Flash",availability:"always"};'
        'b={id:flash,displayName:"DeepSeek V4 Flash",availability:"always"};',
        encoding="latin-1",
    )
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: str(wrapper))
    agent_backends.invalidate_backend_cache(agent_backends.BACKEND_FREEBUFF)

    # FreeBuff has left its own recommendation behind and BlindPilot has no
    # record yet, which is the state after a first run.
    settings.write_text(json.dumps({"freebuffModel": "deepseek/deepseek-v4-flash"}), "utf-8")
    _models, current, _error = freebuff_model_options()
    assert current == "z-ai/glm-5.3-flash"

    # An explicit choice is recorded by BlindPilot and survives the same reset.
    set_freebuff_model("deepseek/deepseek-v4-flash")
    settings.write_text(json.dumps({"freebuffModel": "z-ai/glm-5.3-flash"}), "utf-8")
    _models, current, _error = freebuff_model_options()
    assert current == "deepseek/deepseek-v4-flash"


def test_freebuff_reports_a_terminal_that_closes_before_it_is_ready(monkeypatch):
    """A pseudo-terminal that cannot host a process must not read as silence.

    The packaged build shipped without pywinpty's console host, so nothing ever
    started and the worker sat waiting for output that could never arrive.
    """
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_failed"] = failures.append
    worker = FreebuffWorker("do the work", None, ".", "default", **callbacks)

    def fake_spawn(_args):
        worker._stream_ended.set()
        return lambda _timeout: ""

    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(
        agent_backends,
        "freebuff_model_options",
        lambda: (["deepseek/deepseek-v4-pro"], "deepseek/deepseek-v4-pro", ""),
    )
    monkeypatch.setattr(agent_backends, "set_freebuff_model", lambda _model: None)
    monkeypatch.setattr(FreebuffWorker, "_spawn_pty", staticmethod(fake_spawn))

    worker._do_run()

    assert failures and "closed before it was ready" in failures[0]


def test_freebuff_gives_up_on_a_terminal_that_starts_and_then_paints_nothing(monkeypatch):
    """A living terminal that never reaches a composer must not be waited out.

    FreeBuff 0.0.163 starts, connects, writes one line to its own log and then
    paints nothing ever again. The turn's deadline is an hour, so the message
    was swallowed along with an hour of silence; the wait is now bounded by how
    long FreeBuff goes without painting anything.
    """
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_failed"] = failures.append
    worker = FreebuffWorker("do the work", None, ".", "default", **callbacks)

    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(agent_backends, "set_freebuff_model", lambda _model: None)
    monkeypatch.setattr(agent_backends, "_FREEBUFF_STARTUP_SILENCE_SECONDS", 0.2)
    # Alive, readable, and permanently silent: the terminal never ends and
    # never paints, which is the whole of the failure being reported.
    monkeypatch.setattr(
        FreebuffWorker, "_spawn_pty", staticmethod(lambda _args: lambda _timeout: "")
    )

    started = time.monotonic()
    worker._do_run()

    assert time.monotonic() - started < 30
    assert failures and "printed nothing at all" in failures[0]


def test_freebuff_startup_silence_quotes_the_last_thing_it_showed():
    """A terminal that painted something before going quiet says what."""
    reason = agent_backends._freebuff_startup_silence("Checking for updates...", 120.0)
    assert "Checking for updates..." in reason
    assert "120" in reason


def test_freebuff_narrates_only_finished_sentences():
    """Half a sentence read aloud is what makes a streamed run sound broken."""
    assert agent_backends._complete_sentences("Maple Ridge is a city. Known for its") == (
        "Maple Ridge is a city."
    )
    assert agent_backends._complete_sentences("The user is asking about") == ""
    assert agent_backends._complete_sentences("First line\nsecond half") == "First line"
    assert agent_backends._complete_sentences('He said "go." Then') == 'He said "go."'


# ----- Compaction -----


class _ScriptedCodexServer:
    """A stand-in app server that answers whatever the worker actually asks.

    Its stdout is a generator, and each line waits for the request it replies
    to actually to have been written. That is what lets the script assert on
    real ordering rather than on a fixed transcript. The wait is what a plain
    lookup used to be: the app server is now read by a thread of its own,
    started with the process, which reaches for the first line before the
    worker has had a chance to ask for anything.
    """

    def __init__(self, thread_id: str = "thread-1") -> None:
        self.sent: list[dict] = []
        self.stdin = self
        self.stderr = None
        self.stdout = self._script()

    def write(self, data: str) -> None:
        self.sent.append(json.loads(data))

    def flush(self) -> None:
        pass

    def poll(self):
        return None

    def kill(self) -> None:
        pass

    def methods(self) -> list[str]:
        return [message.get("method", "") for message in self.sent]

    def _last(self, method: str, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            for message in reversed(list(self.sent)):
                if message.get("method") == method:
                    return message
            if time.monotonic() >= deadline:
                raise AssertionError(f"the worker never sent {method}: {self.methods()}")
            time.sleep(0.005)

    def _script(self):
        resume = self._last("thread/resume")
        yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "thread-1"}}})
        compact = self._last("thread/compact/start")
        self.compact_params = compact.get("params")
        yield json.dumps({"id": compact["id"], "result": {}})
        yield json.dumps({"method": "turn/started", "params": {"turn": {"id": "turn-1"}}})
        item = {"type": "contextCompaction", "id": "compaction-1"}
        yield json.dumps({"method": "item/started", "params": {"item": item}})
        yield json.dumps({"method": "item/completed", "params": {"item": item}})
        yield json.dumps(
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-1", "status": "completed"}},
            }
        )


def test_codex_compaction_is_a_request_of_its_own_not_a_message(monkeypatch):
    """Codex has no /compact message, so sending one as text would do nothing."""
    server = _ScriptedCodexServer()
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    monkeypatch.setattr(agent_backends.subprocess, "Popen", lambda *_a, **_k: server)
    completed: list[str] = []
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_complete"] = completed.append
    callbacks["on_failed"] = failures.append
    worker = CodexWorker("/compact", "thread-1", ".", "default", compact=True, **callbacks)

    worker._do_run()

    assert not failures
    assert "thread/compact/start" in server.methods()
    assert server.compact_params == {"threadId": "thread-1"}
    # The prompt text is never sent: a compaction turn is not a message.
    assert "turn/start" not in server.methods()
    # A compaction turn produces no answer, so it has to say so itself.
    assert completed == ["Conversation compacted."]


def test_codex_will_not_compact_a_conversation_that_has_not_started(monkeypatch):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "codex")
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_failed"] = failures.append
    worker = CodexWorker("/compact", None, ".", "default", compact=True, **callbacks)

    worker._do_run()

    assert failures == ["There is no Codex conversation to compact yet"]


def test_only_the_backends_with_a_compaction_command_offer_one():
    from agent_backends import BACKENDS, compaction_request

    assert BACKENDS[BACKEND_CLAUDE].supports_compaction is True
    assert BACKENDS[BACKEND_CODEX].supports_compaction is True
    # FreeBuff's CLI has no compaction command at all.
    assert BACKENDS[BACKEND_FREEBUFF].supports_compaction is False

    # Claude Code acts on "/compact" as an ordinary message; Codex needs its
    # worker told, because the text alone would mean nothing to it.
    assert compaction_request(BACKEND_CLAUDE) == ("/compact", {})
    assert compaction_request(BACKEND_CODEX) == ("/compact", {"compact": True})
    assert compaction_request(BACKEND_FREEBUFF) is None


class _ScriptedOpencodeServer:
    """An opencode server that answers from a script instead of over a socket.

    It records every request the worker makes, and plays back a canned event
    stream — which is all the worker actually reads, so a whole turn can be
    replayed without a provider, a network, or a subprocess.
    """

    def __init__(self, events: list[dict], session_id: str = "ses_test") -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.session_id = session_id
        self.events = events
        self.closed = False
        self.fail: set[str] = set()
        # Canned request replies, matched by path substring. Everything else
        # answers with {} as before.
        self.replies: dict[str, object] = {}

    def paths(self) -> list[str]:
        return [path for _method, path, _body in self.calls]

    def body(self, needle: str) -> object:
        for _method, path, body in self.calls:
            if needle in path:
                return body
        return None

    def request(self, method, path, params=None, body=None, timeout=None):
        self.calls.append((method, path, body))
        if any(marker in path for marker in self.fail):
            raise OSError(f"no route for {path}")
        for needle, reply in self.replies.items():
            if needle in path:
                return reply
        if method == "POST" and path == "/session":
            return {"id": self.session_id}
        return {}

    def open(self, method, path, params=None, body=None, timeout=None):
        self.calls.append((method, path, body))
        server = self

        class Stream:
            def __iter__(self):
                for event in server.events:
                    yield ("data: " + json.dumps(event)).encode("utf-8")

            def close(self):
                server.closed = True

        return Stream()


def _wait_for(condition, timeout: float = 5.0) -> None:
    """Give a worker's own thread a moment to get where the test is looking."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("the worker never got there")


def _opencode_event(kind: str, session_id: str = "ses_test", **properties) -> dict:
    return {"type": kind, "properties": {"sessionID": session_id, **properties}}


def _opencode_turn(events: list[dict], monkeypatch, **kwargs) -> tuple[dict, object]:
    """Run one OpencodeWorker turn against a scripted server."""
    server = _ScriptedOpencodeServer(events)
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])
    known = kwargs.pop("commands", [])
    monkeypatch.setattr(agent_backends, "opencode_commands", lambda *_a, **_k: known)
    seen: dict = {"activity": [], "complete": [], "failed": [], "session": []}
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: seen["activity"].append((kind, value))
    callbacks["on_complete"] = seen["complete"].append
    callbacks["on_failed"] = seen["failed"].append
    callbacks["on_session"] = seen["session"].append
    worker = OpencodeWorker(
        kwargs.pop("prompt", "hello"),
        kwargs.pop("session_id", None),
        kwargs.pop("cwd", "/work"),
        kwargs.pop("permission_mode", "default"),
        **kwargs,
        **callbacks,
    )
    worker._do_run()
    return seen, server


def test_opencode_is_one_of_the_backends():
    assert normalize_backend("OpenCode") == BACKEND_OPENCODE
    assert normalize_backend("opencode-ai") == BACKEND_OPENCODE
    assert backend_label(BACKEND_OPENCODE) == "opencode"
    assert BACKEND_OPENCODE in agent_backends.BACKEND_IDS


def test_opencode_worker_is_the_adapter_for_opencode():
    assert worker_type(BACKEND_OPENCODE) is OpencodeWorker


def test_opencode_event_handler_does_not_collide_with_python_313_thread_handle(monkeypatch):
    """Python 3.13 stores an internal object on every Thread as ``_handle``."""
    server = _ScriptedOpencodeServer([_opencode_event("session.idle")])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    callbacks = _callbacks()
    completed: list[str] = []
    callbacks["on_complete"] = completed.append
    worker = OpencodeWorker("hello", None, "/work", "default", **callbacks)
    # Reproduce the attribute Python 3.13 adds even when this test is running on
    # an older interpreter. Event dispatch must not try to call it as a method.
    worker._handle = object()

    worker._do_run()

    assert completed == [""]


def test_opencode_permission_modes_translate_to_rule_sets_and_agents(monkeypatch):
    """Plan mode has to reach opencode as something it enforces, not as prose."""
    events = [_opencode_event("session.idle")]

    _seen, server = _opencode_turn(events, monkeypatch, permission_mode="plan")
    created = server.body("/session")
    assert created["agent"] == "plan"
    assert {"permission": "edit", "pattern": "*", "action": "deny"} in created["permission"]

    _seen, server = _opencode_turn(events, monkeypatch, permission_mode="bypassPermissions")
    assert server.body("/session")["permission"] == [
        {"permission": "*", "pattern": "*", "action": "allow"}
    ]

    # "Default" means whatever opencode itself is configured to do, so it must
    # not quietly install rules of BlindPilot's own.
    _seen, server = _opencode_turn(events, monkeypatch, permission_mode="default")
    assert "permission" not in server.body("/session")


def test_opencode_stream_becomes_accessible_rows_and_one_answer(monkeypatch):
    events = [
        _opencode_event("message.updated", info={"id": "msg_1", "role": "assistant"}),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_1", "messageID": "msg_1", "type": "reasoning", "text": ""},
        ),
        _opencode_event(
            "message.part.updated",
            part={
                "id": "prt_1",
                "messageID": "msg_1",
                "type": "reasoning",
                "text": "Working it out.",
            },
        ),
        _opencode_event(
            "message.part.updated",
            part={
                "id": "prt_2",
                "messageID": "msg_1",
                "type": "tool",
                "tool": "bash",
                "state": {"status": "running", "input": {"command": "wc -l app.py"}},
            },
        ),
        _opencode_event(
            "message.part.updated",
            part={
                "id": "prt_2",
                "messageID": "msg_1",
                "type": "tool",
                "tool": "bash",
                "state": {"status": "completed", "output": "42"},
            },
        ),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_3", "messageID": "msg_1", "type": "text", "text": "First half."},
        ),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_4", "messageID": "msg_1", "type": "text", "text": "Second half."},
        ),
        _opencode_event("session.idle"),
    ]

    seen, server = _opencode_turn(events, monkeypatch)

    assert seen["session"] == ["ses_test"]
    assert seen["activity"] == [
        ("thinking", "Working it out."),
        ("tool", "Running: wc -l app.py"),
        ("result", "42"),
        ("assistant", "First half."),
        ("assistant", "Second half."),
    ]
    # A part is opened empty and streamed before it is repeated in full, so the
    # empty opening must not be read out as an answer of its own.
    # Two text parts are two paragraphs, not one run-together sentence.
    assert seen["complete"] == ["First half.\n\nSecond half."]
    assert not seen["failed"]
    assert server.closed is False  # only Stop closes the stream early


def test_opencode_only_reads_its_own_conversation(monkeypatch):
    """One event stream carries every session, subagents and titles included."""
    events = [
        _opencode_event("message.updated", info={"id": "msg_1", "role": "assistant"}),
        _opencode_event(
            "message.part.updated",
            session_id="ses_someone_else",
            part={"id": "prt_9", "messageID": "msg_1", "type": "text", "text": "Not ours."},
        ),
        _opencode_event("session.idle", session_id="ses_someone_else"),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_1", "messageID": "msg_1", "type": "text", "text": "Ours."},
        ),
        _opencode_event("session.idle"),
    ]

    seen, _server = _opencode_turn(events, monkeypatch)

    assert seen["complete"] == ["Ours."]


def test_opencode_never_reads_the_users_own_message_back_as_an_answer(monkeypatch):
    events = [
        _opencode_event("message.updated", info={"id": "msg_user", "role": "user"}),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_0", "messageID": "msg_user", "type": "text", "text": "hello"},
        ),
        _opencode_event("message.updated", info={"id": "msg_1", "role": "assistant"}),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_1", "messageID": "msg_1", "type": "text", "text": "Hi."},
        ),
        _opencode_event("session.idle"),
    ]

    seen, _server = _opencode_turn(events, monkeypatch)

    assert seen["activity"] == [("assistant", "Hi.")]
    assert seen["complete"] == ["Hi."]


def test_opencode_declines_a_mid_turn_question_instead_of_waiting_forever(monkeypatch):
    """An unanswered question holds the turn open for good."""
    events = [
        _opencode_event(
            "question.asked",
            id="que_1",
            questions=[{"question": "Tabs or spaces?", "header": "Indent", "options": []}],
        ),
        _opencode_event("session.idle"),
    ]

    seen, server = _opencode_turn(events, monkeypatch)

    assert "/question/que_1/reject" in server.paths()
    assert seen["activity"] and "Tabs or spaces?" in seen["activity"][0][1]


def test_opencode_answers_a_permission_request_from_the_chosen_mode(monkeypatch):
    events = [
        _opencode_event("permission.asked", id="per_1", permission="bash"),
        _opencode_event("session.idle"),
    ]

    _seen, server = _opencode_turn(events, monkeypatch, permission_mode="auto")
    assert server.body("/permissions/per_1") == {"response": "once"}

    seen, server = _opencode_turn(events, monkeypatch, permission_mode="acceptEdits")
    # Accept edits accepts edits; a shell command keeps the normal safeguard.
    assert server.body("/permissions/per_1") == {"response": "reject"}
    assert any("Declined bash" in text for _kind, text in seen["activity"])


def test_opencode_says_so_when_it_cannot_answer_a_permission_request(monkeypatch):
    """Silence here reads as thinking, while the turn waits for good."""
    events = [
        _opencode_event("permission.asked", id="per_1", permission="bash"),
        _opencode_event("session.idle"),
    ]
    server = _ScriptedOpencodeServer(events)
    server.fail = {"/permissions/", "/permission/"}
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    activity: list[tuple[str, str]] = []
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: activity.append((kind, value))
    OpencodeWorker("hi", None, "/work", "auto", **callbacks)._do_run()

    assert any("Could not answer a permission request" in text for _kind, text in activity)


def test_opencode_error_is_reported_rather_than_left_running(monkeypatch):
    events = [
        _opencode_event(
            "session.error",
            error={"name": "UnknownError", "data": {"message": "5-hour usage limit reached."}},
        ),
    ]

    seen, _server = _opencode_turn(events, monkeypatch)

    assert seen["failed"] == ["5-hour usage limit reached."]
    assert not seen["complete"]


_POISONED_HISTORY = [
    {
        "info": {"id": "msg_1", "role": "user", "time": {"created": 1000}},
        "parts": [{"type": "text", "text": "Build the mirror"}],
    },
    {
        "info": {"id": "msg_2", "role": "assistant", "time": {"created": 2000}},
        "parts": [
            {"type": "text", "text": "Research complete."},
            {
                "type": "tool",
                "tool": "webfetch",
                "state": {"status": "completed", "output": "ok"},
            },
        ],
    },
    {
        "info": {"id": "msg_3", "role": "assistant", "time": {"created": 3000}},
        "parts": [
            {
                "type": "tool",
                "tool": "question",
                "state": {
                    "status": "completed",
                    "input": {"questions": [{"question": "Which?"}]},
                    "output": "User has answered your questions.",
                },
            }
        ],
    },
    # The step the turn died on: no content and no tool calls — the very
    # message "content or tool_calls must be set" is about.
    {"info": {"id": "msg_4", "role": "assistant", "time": {"created": 4000}}, "parts": []},
]


def test_opencode_refused_history_after_a_question_is_repaired_and_resent(monkeypatch):
    """The 400 that follows an answered question kills every later turn.

    The question's step is what the provider cannot replay, so it is deleted
    and this turn's prompt sent again instead of reporting the failure.
    """
    poison = (
        "RequestExecutor.execute: Provider request failed with HTTP 400: "
        '{"error":{"message":"Error from provider (Console Go): Upstream request failed: '
        '[invalid_request_error] Invalid assistant message: content or tool_calls must be set"}}'
    )
    events = [
        _opencode_event("question.asked", id="que_1", questions=[{"question": "Which?"}]),
        _opencode_event(
            "session.error", error={"name": "UnknownError", "data": {"message": poison}}
        ),
        # The repaired turn runs to completion.
        _opencode_event("session.idle"),
    ]
    server = _ScriptedOpencodeServer(events)
    server.replies["/message"] = _POISONED_HISTORY
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])
    seen: dict = {"activity": [], "complete": [], "failed": [], "session": []}
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: seen["activity"].append((kind, value))
    callbacks["on_complete"] = seen["complete"].append
    callbacks["on_failed"] = seen["failed"].append
    callbacks["on_session"] = seen["session"].append
    OpencodeWorker(
        "continue",
        "ses_test",
        "/work",
        "default",
        on_question=lambda _questions: [["Spaces"]],
        **callbacks,
    )._do_run()

    # The poisoned question step and the empty step it died on are deleted;
    # the earlier, perfectly replayable steps are not.
    deleted = [path for method, path, _b in server.calls if method == "DELETE"]
    assert deleted == ["/session/ses_test/message/msg_3", "/session/ses_test/message/msg_4"]
    # The prompt is sent twice: the original turn and the retry.
    sends = [path for path in server.paths() if "prompt_async" in path]
    assert len(sends) == 2
    assert seen["complete"] == [""]
    assert not seen["failed"]


def test_opencode_refused_history_without_a_question_is_only_reported(monkeypatch):
    """The same refusal where no question was asked is a plain failure.

    BlindPilot only ever breaks history itself through the question tool, so
    a refusal with no question in the turn is left to the person to see.
    """
    poison = (
        "Provider request failed with HTTP 400: Invalid assistant message: "
        "content or tool_calls must be set"
    )
    events = [
        _opencode_event(
            "session.error", error={"name": "UnknownError", "data": {"message": poison}}
        ),
    ]
    server = _ScriptedOpencodeServer(events)
    server.replies["/message"] = _POISONED_HISTORY
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])

    seen, server2 = _opencode_turn(events, monkeypatch, session_id="ses_test")

    assert seen["failed"] == [
        "Provider request failed with HTTP 400: Invalid assistant message: "
        "content or tool_calls must be set"
    ]
    assert not any(method == "DELETE" for method, _p, _b in server2.calls)


def test_opencode_a_second_refusal_is_reported_not_looped(monkeypatch):
    """One repair per turn: if the retry is refused too, the failure lands."""
    poison = "Provider request failed with HTTP 400: Invalid assistant message: content or tool_calls must be set"
    events = [
        _opencode_event("question.asked", id="que_1", questions=[{"question": "Which?"}]),
        _opencode_event(
            "session.error", error={"name": "UnknownError", "data": {"message": poison}}
        ),
        _opencode_event(
            "session.error", error={"name": "UnknownError", "data": {"message": poison}}
        ),
    ]
    server = _ScriptedOpencodeServer(events)
    server.replies["/message"] = _POISONED_HISTORY
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])
    seen: dict = {"activity": [], "complete": [], "failed": [], "session": []}
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: seen["activity"].append((kind, value))
    callbacks["on_complete"] = seen["complete"].append
    callbacks["on_failed"] = seen["failed"].append
    callbacks["on_session"] = seen["session"].append
    OpencodeWorker(
        "continue",
        "ses_test",
        "/work",
        "default",
        on_question=lambda _questions: [["Spaces"]],
        **callbacks,
    )._do_run()

    deleted = [path for method, path, _b in server.calls if method == "DELETE"]
    assert len(deleted) == 2
    assert len(seen["failed"]) == 1


def test_opencode_a_question_left_unanswered_never_triggers_the_repair(monkeypatch):
    """A rejected question round-trip does not poison anything, so the same
    refusal with a rejected question is a plain failure too."""
    poison = "Provider request failed with HTTP 400: Invalid assistant message: content or tool_calls must be set"
    events = [
        _opencode_event("question.asked", id="que_1", questions=[{"question": "Which?"}]),
        _opencode_event(
            "session.error", error={"name": "UnknownError", "data": {"message": poison}}
        ),
    ]
    server = _ScriptedOpencodeServer(events)
    server.replies["/message"] = _POISONED_HISTORY
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: [])
    seen: dict = {"activity": [], "complete": [], "failed": [], "session": []}
    callbacks = _callbacks()
    callbacks["on_activity"] = lambda kind, value: seen["activity"].append((kind, value))
    callbacks["on_complete"] = seen["complete"].append
    callbacks["on_failed"] = seen["failed"].append
    callbacks["on_session"] = seen["session"].append
    OpencodeWorker(
        "continue",
        "ses_test",
        "/work",
        "default",
        on_question=lambda _questions: None,
        **callbacks,
    )._do_run()

    assert seen["failed"]
    assert not any(method == "DELETE" for method, _p, _b in server.calls)


def test_opencode_compaction_is_a_request_of_its_own_not_a_message(monkeypatch):
    events = [_opencode_event("session.compacted")]
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")

    seen, server = _opencode_turn(
        events,
        monkeypatch,
        prompt="/compact",
        session_id="ses_test",
        model="opencode/flash",
        compact=True,
    )

    assert "/session/ses_test/summarize" in server.paths()
    # The prompt text is never sent: a compaction is not a message.
    assert not any("prompt_async" in path for path in server.paths())
    assert seen["complete"] == ["Conversation compacted."]


def test_opencode_will_not_compact_a_conversation_that_has_not_started(monkeypatch):
    seen, _server = _opencode_turn([], monkeypatch, prompt="/compact", compact=True)

    assert seen["failed"] == ["There is no opencode conversation to compact yet"]


def test_opencode_sends_a_model_only_when_a_tab_chose_one(monkeypatch):
    events = [_opencode_event("session.idle")]

    _seen, server = _opencode_turn(events, monkeypatch, model="opencode-go/glm-5.3")
    assert server.body("prompt_async")["model"] == {
        "providerID": "opencode-go",
        "modelID": "glm-5.3",
    }

    # No choice means opencode's own default, which is a flag left unsent.
    _seen, server = _opencode_turn(events, monkeypatch)
    assert "model" not in server.body("prompt_async")


def test_opencode_steering_adds_to_the_turn_already_running(monkeypatch):
    server = _ScriptedOpencodeServer([])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    worker = OpencodeWorker("hello", "ses_test", "/work", "default", **_callbacks())
    worker._server = server
    worker._session_id = "ses_test"

    assert worker.steer("actually, stop at three") is False  # not started yet
    worker._accepting_input.set()
    assert worker.steer("actually, stop at three") is True
    # Delivered from a thread of its own: this is called from the window's
    # thread, which must not wait on a request.
    _wait_for(lambda: server.body("prompt_async") is not None)
    assert server.body("prompt_async")["parts"] == [
        {"type": "text", "text": "actually, stop at three"}
    ]

    # Once the turn is over there is nothing left to steer, and saying so is
    # what lets the window offer to send the text as the next message instead.
    worker._accepting_input.clear()
    assert worker.steer("too late") is False


def test_opencode_attachments_travel_as_file_parts(monkeypatch, tmp_path):
    # Measured: the server has no upload endpoint, so bytes travel inline as
    # data: URLs -- a 1x1 PNG round-tripped through prompt_async and came
    # back stored with its filename. Anything no model would read is named
    # by path in the text instead.
    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    note = tmp_path / "notes.txt"
    note.write_text("read me", encoding="utf-8")
    binary = tmp_path / "blob.bin"
    binary.write_bytes(bytes(range(256)))
    seen, server = _opencode_turn(
        [_opencode_event("session.idle")],
        monkeypatch,
        attachments=(str(picture), str(note), str(binary)),
    )

    body = server.body("prompt_async")
    assert body is not None
    kinds = [(part["type"], part.get("mime")) for part in body["parts"]]
    assert kinds[0] == ("text", None)
    assert ("file", "image/png") in kinds
    assert ("file", "text/plain") in kinds
    assert any(part.get("filename") == "shot.png" for part in body["parts"])
    assert str(binary) in body["parts"][0]["text"]
    assert "shot.png" not in body["parts"][0]["text"]


def test_opencode_a_turn_of_bare_files_carries_no_text_part(monkeypatch, tmp_path):
    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    seen, server = _opencode_turn(
        [_opencode_event("session.idle")], monkeypatch, prompt="", attachments=(str(picture),)
    )

    body = server.body("prompt_async")
    assert body is not None
    assert [part["type"] for part in body["parts"]] == ["file"]


def test_opencode_steering_leaves_the_turns_attachments_behind(monkeypatch, tmp_path):
    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    server = _ScriptedOpencodeServer([])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    worker = OpencodeWorker(
        "hello", "ses_test", "/work", "default", attachments=(str(picture),), **_callbacks()
    )
    worker._server = server
    worker._session_id = "ses_test"
    worker._accepting_input.set()

    assert worker.steer("and one more thing") is True
    _wait_for(lambda: server.body("prompt_async") is not None)

    assert server.body("prompt_async")["parts"] == [{"type": "text", "text": "and one more thing"}]


def test_opencode_file_parts_are_sniffed_capped_and_named(tmp_path):
    from agent_backends import _opencode_file_part

    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    part = _opencode_file_part(str(picture))
    assert part is not None
    assert part["type"] == "file"
    assert part["mime"] == "image/png"
    assert part["filename"] == "shot.png"
    assert part["url"].startswith("data:image/png;base64,")

    note = tmp_path / "notes.txt"
    note.write_text("read me", encoding="utf-8")
    assert _opencode_file_part(str(note))["mime"] == "text/plain"

    binary = tmp_path / "blob.bin"
    binary.write_bytes(bytes(range(256)))
    assert _opencode_file_part(str(binary)) is None
    assert _opencode_file_part(str(tmp_path / "missing.png")) is None


def test_opencode_says_patches_subtasks_and_files_once_each(monkeypatch):
    # Patch, subtask, and file parts used to fall through the event reader
    # in silence; 372 patch parts sit in one ordinary database saying which
    # files changed. Each is said once however often the stream repeats it,
    # the user's own file parts are their message going out, and step
    # lifecycle stays quiet.
    assistant = {"info": {"id": "msg_a", "role": "assistant"}}
    user = {"info": {"id": "msg_u", "role": "user"}}
    patch = {
        "id": "prt_patch",
        "messageID": "msg_a",
        "type": "patch",
        "files": ["C:/work/demo/a.txt", "C:/work/demo/b.txt"],
    }
    subtask = {
        "id": "prt_sub",
        "messageID": "msg_a",
        "type": "subtask",
        "agent": "review",
        "description": "review the diff",
    }
    events = [
        _opencode_event("message.updated", **assistant),
        _opencode_event("message.updated", **user),
        _opencode_event("message.part.updated", part=patch),
        _opencode_event("message.part.updated", part=patch),
        _opencode_event("message.part.updated", part=subtask),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_file", "messageID": "msg_a", "type": "file", "filename": "out.png"},
        ),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_mine", "messageID": "msg_u", "type": "file", "filename": "shot.png"},
        ),
        _opencode_event(
            "message.part.updated",
            part={"id": "prt_s", "messageID": "msg_a", "type": "step-finish"},
        ),
        _opencode_event(
            "message.part.updated",
            part={
                "id": "prt_new",
                "messageID": "msg_a",
                "type": "frobnicate",
                "text": "a newer opencode",
            },
        ),
        _opencode_event("session.idle"),
    ]
    seen, _server = _opencode_turn(events, monkeypatch)

    tools = [value for kind, value in seen["activity"] if kind == "tool"]
    assert tools.count("Changed: a.txt, b.txt") == 1
    assert "Subagent review: review the diff" in tools
    assert "Attached: out.png" in tools
    assert not any("shot.png" in line for line in tools)
    assert not any("step-finish" in line for line in tools)
    assert "frobnicate: a newer opencode" in tools


def test_opencode_stop_interrupts_the_turn_and_releases_the_reader(monkeypatch):
    server = _ScriptedOpencodeServer([])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    worker = OpencodeWorker("hello", "ses_test", "/work", "default", **_callbacks())
    worker._server = server
    worker._stream = server.open("GET", "/event")

    worker.cancel()

    assert "/session/ses_test/abort" in server.paths()
    # Closing the stream is what unblocks the thread reading it.
    assert server.closed is True


def test_opencode_catalog_names_models_by_provider_and_pools_their_efforts(monkeypatch):
    catalog = {
        "providers": [
            {
                "id": "opencode-go",
                "models": {
                    "glm-5.3": {"variants": {"high": {}, "low": {}}},
                    "kimi-k3": {"variants": {"max": {}}},
                },
            }
        ],
        "default": {"opencode-go": "kimi-k3"},
        "model": "",
    }
    monkeypatch.setattr(agent_backends, "_opencode_catalog", lambda *_a, **_k: catalog)

    models, efforts, current, effort, error = agent_backends.opencode_model_options("/work")

    assert models == ["opencode-go/glm-5.3", "opencode-go/kimi-k3"]
    # Pooled across every model, and in the order a person would expect them.
    assert efforts == ["low", "high", "max"]
    assert (current, effort, error) == ("opencode-go/kimi-k3", "", "")
    # Effort is per model, so the picker's pooled list has to be checked
    # against the model it is about to be sent with.
    assert agent_backends.opencode_model_efforts("opencode-go/kimi-k3") == ["max"]


def test_opencode_never_sends_an_effort_the_chosen_model_does_not_offer(monkeypatch):
    monkeypatch.setattr(agent_backends, "opencode_model_efforts", lambda *_a, **_k: ["max"])
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    server = _ScriptedOpencodeServer([_opencode_event("session.idle")])
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)

    OpencodeWorker(
        "hi", None, "/work", "default", model="p/m", effort="low", **_callbacks()
    )._do_run()
    assert "variant" not in server.body("prompt_async")

    server.calls.clear()
    OpencodeWorker(
        "hi", None, "/work", "default", model="p/m", effort="max", **_callbacks()
    )._do_run()
    assert server.body("prompt_async")["variant"] == "max"


def test_opencode_server_is_reached_over_loopback_behind_a_password(monkeypatch):
    """Anything on the machine could drive an unsecured server."""
    started: dict = {}

    class FakeProcess:
        stdout = io.StringIO("opencode server listening on http://127.0.0.1:41234\n")

        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        started["argv"] = argv
        started["env"] = kwargs.get("env") or {}
        return FakeProcess()

    monkeypatch.setattr(agent_backends.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(agent_backends, "_free_port", lambda: 41234)
    monkeypatch.setattr(agent_backends, "subprocess_env", lambda _binary: {})

    server = agent_backends.OpencodeServer("opencode")

    assert server.base_url == "http://127.0.0.1:41234"
    assert started["argv"][1:] == ["serve", "--port", "41234", "--hostname", "127.0.0.1"]
    assert started["env"]["OPENCODE_SERVER_PASSWORD"]
    assert server._auth.startswith("Basic ")


def test_a_port_taken_before_the_child_binds_is_retried_on_a_fresh_one(monkeypatch):
    """_free_port closes its probe, so the port can be gone by bind time."""
    started: list[list[str]] = []

    class DeadProcess:
        stdout = io.StringIO("Error: listen EADDRINUSE: address already in use 127.0.0.1:41234\n")

        def poll(self):
            return 1

    class LiveProcess:
        def __init__(self):
            self.stdout = io.StringIO("opencode server listening on http://127.0.0.1:41235\n")

        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        started.append(argv)
        return DeadProcess() if len(started) == 1 else LiveProcess()

    ports = iter([41234, 41235])
    monkeypatch.setattr(agent_backends.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(agent_backends, "_free_port", lambda: next(ports))
    monkeypatch.setattr(agent_backends, "subprocess_env", lambda _binary: {})

    server = agent_backends.OpencodeServer("opencode")

    assert len(started) == 2
    assert started[0][3] == "41234"
    assert started[1][3] == "41235"
    assert server.base_url == "http://127.0.0.1:41235"


def test_opencode_prefers_its_own_executable_over_the_npm_wrapper(monkeypatch, tmp_path):
    wrapper = tmp_path / "npm" / "opencode.cmd"
    native = wrapper.parent / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    native.parent.mkdir(parents=True)
    native.touch()
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")

    # Terminating a .cmd launcher leaves the server it started holding the port.
    assert agent_backends._opencode_server_binary(str(wrapper)) == str(native)


def test_opencode_compaction_is_offered_and_freebuffs_is_not():
    from agent_backends import BACKENDS, compaction_request

    assert BACKENDS[BACKEND_OPENCODE].supports_compaction is True
    assert compaction_request(BACKEND_OPENCODE) == ("/compact", {"compact": True})


def test_opencode_commands_are_run_as_commands_not_typed_at_the_model(monkeypatch):
    """ "/init" sent as a message is five characters, not opencode's command."""
    events = [_opencode_event("session.idle")]

    _seen, server = _opencode_turn(
        events,
        monkeypatch,
        prompt="/init focus on the tests",
        commands=[("init", "guided setup")],
    )

    assert not any("prompt_async" in path for path in server.paths())
    assert server.body("/command") == {
        "command": "init",
        "arguments": "focus on the tests",
    }


def test_opencode_leaves_a_slash_it_does_not_know_as_an_ordinary_message(monkeypatch):
    """A sentence that happens to start with a slash is still a sentence."""
    events = [_opencode_event("session.idle")]

    _seen, server = _opencode_turn(
        events,
        monkeypatch,
        prompt="/usr/bin/env is on the path?",
        commands=[("init", "guided setup")],
    )

    assert server.body("prompt_async")["parts"] == [
        {"type": "text", "text": "/usr/bin/env is on the path?"}
    ]
    assert not any(path.endswith("/command") for path in server.paths())


def test_opencode_reports_a_command_that_will_not_run_exactly_once(monkeypatch):
    """Its command request answers only when the turn ends, so a failure can be
    noticed from either thread — and the user should hear about it once."""
    monkeypatch.setattr(
        agent_backends, "opencode_commands", lambda *_a, **_k: [("init", "guided setup")]
    )
    monkeypatch.setattr(agent_backends, "opencode_default_model", lambda *_a, **_k: "")
    server = _ScriptedOpencodeServer([])
    server.fail = {"/command"}
    monkeypatch.setattr(agent_backends, "opencode_server", lambda: server)
    failures: list[str] = []
    callbacks = _callbacks()
    callbacks["on_failed"] = failures.append
    worker = OpencodeWorker("/init", None, "/work", "default", **callbacks)

    worker._do_run()
    _wait_for(lambda: bool(failures))

    assert len(failures) == 1
    assert "/init" in failures[0]


# ----- Mid-run questions -----
#
# Every one of the four backends can stop a turn to ask a multiple-choice
# question, and each describes it differently. These check the translation both
# ways: the provider's own shape into the one dialog BlindPilot shows, and the
# chosen answers back into whatever that provider takes.


def test_codex_request_user_input_is_answered_by_question_id():
    asked = []
    sent = []
    callbacks = _callbacks()
    worker = CodexWorker(
        "test",
        None,
        ".",
        "default",
        on_question=lambda questions: asked.append(questions) or [["Spaces"]],
        **callbacks,
    )
    worker._send = lambda message: sent.append(message) or True

    worker._answer_user_input(
        7,
        {
            "questions": [
                {
                    "id": "indent",
                    "header": "Indent",
                    "question": "Tabs or spaces?",
                    "isOther": True,
                    "isSecret": False,
                    "options": [
                        {"label": "Tabs", "description": "Tab characters."},
                        {"label": "Spaces", "description": "Space characters."},
                    ],
                }
            ]
        },
    )

    (questions,) = asked
    assert [question.question for question in questions] == ["Tabs or spaces?"]
    assert [option.label for option in questions[0].options] == ["Tabs", "Spaces"]
    assert questions[0].allow_custom is True
    assert sent == [{"id": 7, "result": {"answers": {"indent": {"answers": ["Spaces"]}}}}]


def test_codex_question_nobody_answered_still_ends_the_turn():
    sent = []
    worker = CodexWorker(
        "test", None, ".", "default", on_question=lambda _questions: None, **_callbacks()
    )
    worker._send = lambda message: sent.append(message) or True

    worker._answer_user_input(
        3, {"questions": [{"id": "pick", "question": "Which one?", "options": []}]}
    )

    # An empty answer list is Codex's "the person had nothing to say"; leaving
    # the request unanswered would hold the turn open for good.
    assert sent == [{"id": 3, "result": {"answers": {"pick": {"answers": []}}}}]


def test_opencode_question_is_replied_to_in_the_order_it_was_asked():
    posted = []
    worker = OpencodeWorker(
        "test",
        None,
        ".",
        "default",
        on_question=lambda _questions: [["Rust"], ["Tests", "Docs"]],
        **_callbacks(),
    )
    worker._server = object()
    worker._session_id = "ses_1"
    worker._post = lambda routes, what: posted.append((routes, what)) or True

    worker._answer_question(
        {
            "id": "que_9",
            "sessionID": "ses_1",
            "questions": [
                {
                    "question": "Which language?",
                    "header": "Language",
                    "options": [{"label": "Rust", "description": "Fast."}],
                },
                {
                    "question": "What else?",
                    "header": "Extras",
                    "multiple": True,
                    "options": [
                        {"label": "Tests", "description": "Add tests."},
                        {"label": "Docs", "description": "Add docs."},
                    ],
                },
            ],
        }
    )

    ((routes, what),) = posted
    assert what == "a question"
    assert [path for path, _body in routes] == [
        "/question/que_9/reply",
        "/api/session/ses_1/question/que_9/reply",
    ]
    assert all(body == {"answers": [["Rust"], ["Tests", "Docs"]]} for _path, body in routes)


def test_opencode_question_nobody_answered_is_rejected_not_left_open():
    posted = []
    worker = OpencodeWorker(
        "test", None, ".", "default", on_question=lambda _questions: None, **_callbacks()
    )
    worker._server = object()
    worker._session_id = "ses_1"
    worker._post = lambda routes, what: posted.append(routes) or True

    worker._answer_question(
        {"id": "que_9", "questions": [{"question": "Which?", "options": [{"label": "A"}]}]}
    )

    (routes,) = posted
    assert [path for path, _body in routes] == [
        "/question/que_9/reject",
        "/api/session/ses_1/question/que_9/reject",
    ]


def test_opencode_multiple_flag_is_what_makes_a_question_multi_select():
    (single, several) = agent_backends._opencode_questions(
        [
            {"question": "One?", "options": [{"label": "A"}]},
            {"question": "Many?", "multiple": True, "options": [{"label": "B"}]},
        ]
    )
    assert single.multi_select is False
    assert several.multi_select is True
    # Every provider adds an "Other" of its own, so typing is always offered.
    assert single.allow_custom is True


FREEBUFF_QUESTION_SCREEN = "\n".join(
    [
        "  Freebuff will run commands on your behalf to help you build.",
        "╭──────────────── Some questions for you ────────────────╮",
        "│                                                Close ✕│",
        "│                                                       │",
        "│▼ 1. Tabs or spaces?                                   │",
        "│     ○ Tabs                                            │",
        "│     ○ Spaces                                          │",
        "│     ○ Custom                                          │",
        "│                                                       │",
        "│▶ 2. Which language?                                   │",
        "│   ↳ (click to answer)                                 │",
        "│                                                       │",
        "│╭──────────╮                                           │",
        "││  Submit  │    ↑↓ navigate • Enter select             │",
        "│╰──────────╯                                           │",
        "╰───────────────────────────────────────────────────────╯",
    ]
)


def test_freebuff_reads_the_question_that_is_open_and_counts_the_rest():
    total, index, question = agent_backends._freebuff_open_question(FREEBUFF_QUESTION_SCREEN)

    assert (total, index) == (2, 0)
    assert question is not None
    assert question.question == "Tabs or spaces?"
    # "Custom" is FreeBuff's own entry, not one of the model's answers: the
    # dialog offers typing in its own words instead.
    assert [option.label for option in question.options] == ["Tabs", "Spaces"]
    assert question.multi_select is False


def test_freebuff_checkboxes_mean_the_question_takes_several_answers():
    screen = FREEBUFF_QUESTION_SCREEN.replace("○ Tabs", "☐ Tabs").replace("○ Spaces", "☑ Spaces")
    _total, _index, question = agent_backends._freebuff_open_question(screen)

    assert question is not None
    assert question.multi_select is True


def test_freebuff_answers_a_question_with_the_keys_its_box_understands():
    keys = []
    worker = FreebuffWorker(
        "test", None, ".", "default", on_question=lambda _questions: [["Spaces"]], **_callbacks()
    )
    worker._write = lambda text: keys.append(text) or True

    _total, _index, question = agent_backends._freebuff_open_question(FREEBUFF_QUESTION_SCREEN)
    assert question is not None
    worker._choose(question, ["Spaces"])

    # "Spaces" is the second answer, so one step down and Enter takes it.
    assert keys == [agent_backends._KEY_DOWN, agent_backends._KEY_ENTER]


def test_freebuff_typed_answer_walks_past_the_options_to_its_own_entry():
    keys = []
    worker = FreebuffWorker("test", None, ".", "default", **_callbacks())
    worker._write = lambda text: keys.append(text) or True

    _total, _index, question = agent_backends._freebuff_open_question(FREEBUFF_QUESTION_SCREEN)
    assert question is not None
    worker._choose(question, ["four spaces, always"])

    down = agent_backends._KEY_DOWN
    enter = agent_backends._KEY_ENTER
    assert keys == [down, down, enter, "\x1b[200~four spaces, always\x1b[201~", enter]


def test_freebuff_a_question_nobody_answered_closes_the_box():
    keys = []
    worker = FreebuffWorker(
        "test", None, ".", "default", on_question=lambda _questions: None, **_callbacks()
    )
    worker._write = lambda text: keys.append(text) or True

    assert worker._answer_questions(lambda _wait: FREEBUFF_QUESTION_SCREEN) is True
    # Escape is how FreeBuff is told the questions were skipped, which is what
    # it reports to the model.
    assert keys == [agent_backends._KEY_ESCAPE]


def test_freebuff_stops_asking_once_the_box_stops_changing():
    asked = []
    worker = FreebuffWorker(
        "test",
        None,
        ".",
        "default",
        on_question=lambda questions: asked.append(questions[0].question) or [["Tabs"]],
        **_callbacks(),
    )
    worker._write = lambda _text: True

    # The screen never moves on, which is what a keystroke that did not land
    # looks like. The same question must not be put up over and over.
    assert worker._answer_questions(lambda _wait: FREEBUFF_QUESTION_SCREEN) is True
    assert asked == ["Tabs or spaces?"]


def test_freebuff_start_screen_is_recognised_however_it_is_worded():
    # The chooser is what stands between a hidden terminal and its composer, so
    # missing it costs the whole message, not just the model. Its wording has
    # moved between FreeBuff releases; all of it has to count.
    picker = agent_backends._FREEBUFF_PICKER_RE
    assert picker.search("  RECOMMENDED  DeepSeek V4 Pro")
    assert picker.search("  Start coding for free   1 day streak")
    assert picker.search("  See all 4 models")
    assert not picker.search("  Enter a coding task or / for commands")


def test_a_cli_is_started_with_a_path_that_can_reach_node(monkeypatch):
    # A window opened from the macOS Dock inherits launchd's PATH and nothing
    # else, while every provider CLI npm installs is a `#!/usr/bin/env node`
    # shim. Handing a child that bare PATH is how FreeBuff died before it drew
    # a single frame, so the environment must carry both the CLI's own folder
    # and whatever a terminal would have had.
    monkeypatch.setattr(agent_backends, "_login_shell_path", None)
    monkeypatch.setattr(
        agent_backends,
        "login_shell_path_dirs",
        lambda: ["/opt/homebrew/bin", "/usr/bin"],
    )
    monkeypatch.setenv("PATH", os.pathsep.join(["/usr/bin", "/bin"]))

    env = agent_backends.subprocess_env(os.path.join("/opt", "npm", "bin", "freebuff"))
    entries = env["PATH"].split(os.pathsep)

    assert entries[0] == os.path.join("/opt", "npm", "bin")
    assert "/opt/homebrew/bin" in entries
    # What the process already had stays ahead of the shell's own additions, so
    # a runtime BlindPilot installed itself is not displaced by an older one.
    assert entries.index("/usr/bin") < entries.index("/opt/homebrew/bin")
    assert len(entries) == len(set(entries))


def test_a_login_shell_that_misbehaves_costs_only_the_extra_path(monkeypatch):
    monkeypatch.setattr(agent_backends, "_login_shell_path", None)
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(agent_backends.os.path, "isfile", lambda _path: True)

    def explode(*_args, **_kwargs):
        raise RuntimeError("the user's profile is broken")

    monkeypatch.setattr(agent_backends.subprocess, "run", explode)

    assert agent_backends.login_shell_path_dirs() == []


def test_freebuff_reports_why_its_terminal_died():
    # "Reinstall BlindPilot" is not something a missing Node can be fixed by,
    # and the terminal said what was actually wrong before it closed.
    missing_node = agent_backends._freebuff_launch_failure("env: node: No such file or directory")
    assert "node" in missing_node.casefold()
    assert "Node.js" in missing_node

    other = agent_backends._freebuff_launch_failure("Error: could not reach the FreeBuff service")
    assert "could not reach the FreeBuff service" in other

    assert "without saying why" in agent_backends._freebuff_launch_failure("")


FREEBUFF_EXPANDED_PICKER = """
│ › GPT-5.6 Luna             Strong all-around · Reasoning: high · Images │
│   Solar Pro 4              Limited-time trial · TEST                    │
│   GLM 5.3 Flash            Deep reasoning · Images · NEW                │
│   DeepSeek V4 Flash 07/31  Smart & Fast · Reasoning: high · NEW         │
│                      May use data for AI training                       │
│   MiMo 2.5                 Balanced · Images                            │
"""


def test_every_row_of_the_model_picker_is_recognised():
    # The caller reaches a model by pressing Down the difference between two
    # positions in this list, so a row that is on screen and missing from it
    # does not cost that model — it silently selects the wrong one for every
    # model below it. FreeBuff's display names disagree with its ids about
    # where a version letter goes ("MiMo 2.5" is mimo/mimo-v2.5, "DeepSeek V4
    # Flash" is deepseek/deepseek-v4-flash), and both have to be read.
    models = [
        "openai/gpt-5.6-luna",
        "deepseek/deepseek-v4-flash",
        "mimo/mimo-v2.5",
        "upstage/solar-pro4",
        "z-ai/glm-5.3-flash",
    ]

    options, focused = agent_backends._freebuff_picker_options(FREEBUFF_EXPANDED_PICKER, models)

    assert options == [
        "openai/gpt-5.6-luna",
        "upstage/solar-pro4",
        "z-ai/glm-5.3-flash",
        "deepseek/deepseek-v4-flash",
        "mimo/mimo-v2.5",
    ]
    assert focused == 0


def test_a_model_the_installed_release_dropped_is_not_offered(monkeypatch, tmp_path, fake_home):
    # FreeBuff removes models between releases. Continuing to offer one it has
    # dropped means picking it, waiting out a picker that will never show it,
    # and losing the message.
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(
        agent_backends,
        "_freebuff_models_from_install",
        lambda _binary: ["openai/gpt-5.6-luna", "mimo/mimo-v2.5"],
    )
    monkeypatch.setattr(
        agent_backends, "_read_freebuff_choice", lambda: agent_backends.FREEBUFF_PREFERRED_MODEL
    )

    models, current, error = freebuff_model_options()

    assert error == ""
    assert agent_backends.FREEBUFF_PREFERRED_MODEL not in models
    assert current == "openai/gpt-5.6-luna"


def test_a_catalog_that_could_not_be_read_still_offers_the_remembered_model(
    monkeypatch, tmp_path, fake_home
):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(agent_backends, "_freebuff_models_from_install", lambda _binary: [])
    monkeypatch.setattr(agent_backends, "_read_freebuff_choice", lambda: "vendor/remembered")

    models, current, error = freebuff_model_options()

    assert error
    assert "vendor/remembered" in models
    assert current == "vendor/remembered"


def test_a_backend_is_started_in_a_group_of_its_own():
    # npm's `codex` and `freebuff` are Node launchers that run the real agent
    # as a child. Stopping only the launcher leaves that child running.
    kwargs = process_utils.own_group_kwargs()
    if platform.system() == "Windows":
        assert kwargs == {}
    else:
        assert kwargs == {"start_new_session": True}


def test_stopping_a_child_never_signals_blindpilots_own_group(monkeypatch):
    # The guard that matters most: a child still sitting in BlindPilot's group
    # must be stopped on its own. Signalling its group would signal ours, which
    # takes down BlindPilot and every other backend with it.
    signalled: list[int] = []
    monkeypatch.setattr(
        agent_backends.os, "killpg", lambda pid, _sig: signalled.append(pid), raising=False
    )
    # getpgid reports our group, not the child's — the child never got one.
    monkeypatch.setattr(agent_backends.os, "getpgid", lambda _pid: 4242, raising=False)
    # On Windows the tree kill would otherwise run for real against pid 99.
    monkeypatch.setattr(
        agent_backends.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0)
    )

    class Child:
        pid = 99
        killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    child = Child()
    process_utils.end_process_group(child)

    assert signalled == []
    assert child.killed


def test_a_child_that_leads_its_own_group_is_stopped_as_a_group(monkeypatch):
    if platform.system() == "Windows":
        pytest.skip("process groups are a POSIX concept")
    signalled: list[int] = []
    monkeypatch.setattr(
        agent_backends.os, "killpg", lambda pid, _sig: signalled.append(pid), raising=False
    )
    monkeypatch.setattr(agent_backends.os, "getpgid", lambda pid: pid, raising=False)

    class Child:
        pid = 99

        def poll(self):
            return None

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    process_utils.end_process_group(Child())

    assert signalled == [99]


def test_stopping_a_child_that_already_exited_does_nothing(monkeypatch):
    monkeypatch.setattr(
        agent_backends.os,
        "killpg",
        lambda *_a: pytest.fail("a finished process must not be signalled"),
        raising=False,
    )

    class Gone:
        pid = 7

        def poll(self):
            return 0

        def kill(self):
            pytest.fail("a finished process must not be killed")

    process_utils.end_process_group(Gone())


def test_a_killed_child_is_always_reaped_within_a_bound(monkeypatch):
    # Stop Task and a closing wizard both call this from the GUI thread, so an
    # unbounded wait there is a frozen application -- but no wait at all leaves
    # a zombie on POSIX and an unreleased handle on Windows. The wait is
    # therefore always attempted and always bounded: 5s by default, or the
    # caller's own budget when it has one.
    monkeypatch.setattr(agent_backends.os, "killpg", lambda *_a: None, raising=False)
    monkeypatch.setattr(agent_backends.os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(
        agent_backends.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0)
    )
    waited: list = []

    class Child:
        pid = 99

        def poll(self):
            return None

        def kill(self):
            pass

        def wait(self, timeout=None):
            waited.append(timeout)
            return 0

    process_utils.end_process_group(Child())
    assert waited == [5]

    process_utils.end_process_group(Child(), timeout=2)
    assert waited == [5, 2]


class _Child:
    """A running child with a pid, as end_process_group sees a Popen."""

    pid = 99

    def __init__(self) -> None:
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


def test_on_windows_a_child_is_stopped_with_its_whole_tree(monkeypatch):
    # The Job handle identifies owned descendants even after the root exits.
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        agent_backends.subprocess,
        "run",
        lambda *_a, **_k: pytest.fail("PID-based taskkill is unsafe"),
    )
    child = _Child()
    closed = []
    child._blindpilot_job = SimpleNamespace(close=lambda: closed.append(True))

    process_utils.end_process_group(child)

    assert closed
    assert child.killed, "the exact root still needs to be stopped"


def test_on_windows_an_unowned_process_only_kills_the_exact_root(monkeypatch):
    monkeypatch.setattr(process_utils.platform, "system", lambda: "Windows")

    def broken_run(_argv, **_kwargs):
        pytest.fail("an unowned PID must never be used for a tree sweep")

    monkeypatch.setattr(process_utils.subprocess, "run", broken_run)
    child = _Child()

    process_utils.end_process_group(child)

    assert child.killed


def test_on_windows_an_exited_root_still_closes_its_owned_job(monkeypatch):
    monkeypatch.setattr(process_utils.platform, "system", lambda: "Windows")
    child = _Child()
    child.poll = lambda: 0
    closed = []
    child._blindpilot_job = SimpleNamespace(close=lambda: closed.append(True))

    process_utils.end_process_group(child)

    assert closed
    assert not child.killed


def test_off_windows_no_tree_kill_is_attempted(monkeypatch):
    monkeypatch.setattr(process_utils.platform, "system", lambda: "Linux")
    monkeypatch.setattr(process_utils.os, "killpg", lambda *_a: None, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(
        process_utils.subprocess,
        "run",
        lambda *_a, **_k: pytest.fail("taskkill is a Windows tool"),
    )

    process_utils.end_process_group(_Child())


def test_opencode_is_stopped_with_its_tree_on_windows(monkeypatch):
    # opencode's terminate-then-wait courtesy is for its SQLite database on
    # POSIX. On Windows terminate() is TerminateProcess, which asks nothing
    # and leaves the children, so the tree is ended in one go instead.
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    closed = []

    class _Proc(_Child):
        def terminate(self):
            pytest.fail("terminate() would end the parent and orphan its children")

    server = agent_backends.OpencodeServer.__new__(agent_backends.OpencodeServer)
    server._proc = _Proc()
    server._proc._blindpilot_job = SimpleNamespace(close=lambda: closed.append(True))
    server.stop()

    assert closed


def test_stopping_an_already_exited_server_still_closes_its_pipes():
    """A dead server's pipes are still file handles until something closes them.

    Both stops used to return early when the process had already exited, so
    one restart's worth of stdin/stdout/stderr handles leaked per dead server.
    """

    class _Pipe:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class _Gone:
        pid = 99

        def __init__(self):
            self.stdin = _Pipe()
            self.stdout = _Pipe()
            self.stderr = _Pipe()

        def poll(self):
            return 7

        def kill(self):
            pytest.fail("a finished process must not be killed")

        def wait(self, timeout=None):
            return 7

    codex_proc = _Gone()
    agent_backends.CodexServer(codex_proc).stop()
    assert codex_proc.stdin.closed and codex_proc.stdout.closed and codex_proc.stderr.closed

    opencode_proc = _Gone()
    server = agent_backends.OpencodeServer.__new__(agent_backends.OpencodeServer)
    server._proc = opencode_proc
    server.stop()
    assert (
        opencode_proc.stdin.closed and opencode_proc.stdout.closed and opencode_proc.stderr.closed
    )


def test_a_probe_keeps_stderr_when_stdout_also_said_something(monkeypatch):
    """A CLI that painted a banner and then failed used to lose the failure."""
    import sys

    monkeypatch.setattr(agent_backends, "login_shell_path_dirs", list)
    code, text = agent_backends._probe_backend(
        sys.executable,
        [
            "-c",
            "import sys; sys.stdout.write('banner\\n'); "
            "sys.stderr.write('the real error\\n'); sys.exit(3)",
        ],
        60,
    )

    assert code == 3
    assert "banner" in text
    assert "the real error" in text


# ----- /status -----
#
# The status command is offered for every backend, because not one of them
# answers it in the headless mode BlindPilot drives them in: Claude Code's own
# /status is interactive-only, and Codex, FreeBuff and opencode have no status
# command at all. Each is asked in the way it can answer, and the answers are
# written the same way, so the report reads the same whichever is selected.


def _hermes_pool(monkeypatch, tmp_path, pool: dict, active: str = "") -> None:
    """Point Hermes at a credential pool of this test's own making."""
    home = tmp_path / "hermes-home"
    home.mkdir(exist_ok=True)
    payload: dict = {"version": 1, "credential_pool": pool}
    if active:
        payload["active_provider"] = active
    (home / "auth.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))


def test_a_tilde_in_hermes_home_names_the_same_directory_everywhere(monkeypatch, tmp_path):
    """HERMES_HOME=~/alt is one directory, not a literal "~" folder.

    The status report and the settings menu used to take the value as written
    while the Hermes launcher and the history reader expanded it, so the two
    halves of BlindPilot looked for auth.json and config.yaml in different
    places. Every existing test set an absolute path, which is why it held.
    """
    from hermes_backend import hermes_home

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", "~/alt-hermes")
    assert agent_backends._hermes_home() == tmp_path / "alt-hermes"
    assert agent_backends._hermes_home() == hermes_home()


def _status_lines(report: str) -> dict[str, str]:
    return {
        caption.strip(): value.strip()
        for caption, _sep, value in (line.partition(":") for line in report.splitlines())
        if caption.strip()
    }


def test_status_says_so_when_the_backend_is_not_installed(monkeypatch):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: None)
    for backend in agent_backends.BACKEND_IDS:
        fields = _status_lines(backend_status(backend))
        assert fields["Backend"] == backend_label(backend)
        assert fields["Command line"] == "not installed"


def test_every_backend_reports_whether_it_is_signed_in(monkeypatch, tmp_path, fake_home):
    """Whichever backend is selected, the report answers the same question."""
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "cli")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (
            (0, "9.9.9")
            if args == ["--version"]
            else (0, "gemini-3.8-flash-high\tGemini 3.8 Flash (High)")
            if args == ["models"]
            else (0, '{"loggedIn": true}' if args[0] == "auth" else "Logged in using ChatGPT")
        ),
    )
    credential = tmp_path / ".config" / "manicode" / "credentials.json"
    credential.parent.mkdir(parents=True)
    credential.write_text(
        json.dumps({"default": {"authToken": "t", "fingerprintId": "i", "fingerprintHash": "h"}}),
        encoding="utf-8",
    )
    data = tmp_path / "opencode-data"
    data.mkdir()
    (data / "auth.json").write_text(json.dumps({"anthropic": {"type": "api"}}), encoding="utf-8")
    monkeypatch.setattr(agent_backends, "_opencode_data_dir", lambda: data)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    # Copilot signs in from a token variable or `gh auth`; give it the token so
    # the answer does not depend on whether gh happens to be installed here.
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "t")
    _hermes_pool(monkeypatch, tmp_path, {"anthropic": [{"id": "1", "label": "claude_code"}]})
    # Muse, like Hermes above, gets an adapter-level answer rather than the
    # machine's real one (this machine has a live WSL Muse and its account).
    monkeypatch.setattr(agent_backends, "_muse_signed_in_checked", lambda: True)
    monkeypatch.setattr(agent_backends, "_muse_version_probe", lambda: "9.9.9")
    monkeypatch.setattr(agent_backends, "_muse_account_lines", lambda: ["Signed in: yes"])
    # muse.ai answers `muse-cli status` from its gateway; the fake stands in
    # for the user's real cloud agent.
    import museai_backend

    monkeypatch.setattr(museai_backend, "museai_status", lambda timeout=20: {"vm_id": "vm"})
    # Gemini CLI's Google sign-in is the credentials it cached; agy answers
    # `agy models` only when it is signed in.
    gemini = tmp_path / ".gemini"
    gemini.mkdir()
    (gemini / "settings.json").write_text(
        json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}}), encoding="utf-8"
    )
    (gemini / "oauth_creds.json").write_text("{}", encoding="utf-8")

    for backend in agent_backends.BACKEND_IDS:
        fields = _status_lines(backend_status(backend))
        assert fields["Backend"] == backend_label(backend)
        assert fields["Command line"] == "cli"
        assert fields["Version"] == "9.9.9"
        assert fields["Signed in"] == "yes", backend
        # No backend leaves a person wondering whether a balance was read.
        assert any(name.startswith("Credit balance") for name in fields), backend


def test_status_reads_the_account_out_of_claude_auth_status(monkeypatch):
    """Claude Code's auth status answers in JSON, which is where the account is."""
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "claude")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (
            (0, "2.1.257 (Claude Code)")
            if args == ["--version"]
            # Its own output arrives wrapped in the escape sequences it draws
            # with, which a screen reader would otherwise spell out.
            else (
                0,
                "\x1b[G"
                + json.dumps(
                    {
                        "loggedIn": True,
                        "authMethod": "claude.ai",
                        "email": "person@example.com",
                        "orgName": "Example",
                        "subscriptionType": "pro",
                    }
                )
                + "\x1b[2G",
            )
        ),
    )
    fields = _status_lines(backend_status(BACKEND_CLAUDE))
    assert fields["Signed in"] == "yes"
    assert fields["Account"] == "person@example.com"
    assert fields["Subscription"] == "pro"
    assert fields["Signed in with"] == "claude.ai"
    assert fields["Organisation"] == "Example"


def test_status_reports_a_signed_out_backend_rather_than_guessing(monkeypatch, tmp_path, fake_home):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "cli")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (
            (0, "9.9.9") if args == ["--version"] else (1, '{"loggedIn": false}')
        ),
    )
    empty = tmp_path / "opencode-empty"
    empty.mkdir()
    monkeypatch.setattr(agent_backends, "_opencode_data_dir", lambda: empty)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    _hermes_pool(monkeypatch, tmp_path, {})
    # Muse reads its credentials off disk and its version through WSL; both
    # are pointed at nothing, the same way every other backend is fenced off
    # from the real machine this suite runs on.
    monkeypatch.setattr(agent_backends, "_muse_signed_in_checked", lambda: False)
    monkeypatch.setattr(agent_backends, "_muse_version_probe", lambda: "")
    monkeypatch.setattr(agent_backends, "_muse_account_lines", lambda: ["Signed in: no"])

    for backend in agent_backends.BACKEND_IDS:
        fields = _status_lines(backend_status(backend))
        assert fields["Signed in"] == "no", backend
        assert "not reported" not in fields.get("Credit balance", ""), backend
    assert _status_lines(backend_status(BACKEND_OPENCODE))["Connected providers"] == "none"


def test_status_keeps_a_providers_own_words_when_it_stops_answering_in_json(monkeypatch):
    """A future Claude Code that drops the JSON still has something to say."""
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "claude")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (
            (0, "9.9.9") if args == ["--version"] else (0, "Logged in as person@example.com")
        ),
    )
    report = backend_status(BACKEND_CLAUDE)
    assert "Signed in: yes" in report
    assert "Logged in as person@example.com" in report


def test_status_separates_a_no_from_a_provider_that_could_not_be_asked(monkeypatch):
    """A CLI that will not run at all is a different answer from signed out."""
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "cli")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (0, "9.9.9") if args == ["--version"] else (None, ""),
    )
    assert "Signed in: could not ask Claude Code" in backend_status(BACKEND_CLAUDE)
    assert "Signed in: could not ask Codex" in backend_status(BACKEND_CODEX)


def test_status_names_the_opencode_providers_that_are_connected(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "opencode")
    monkeypatch.setattr(
        agent_backends, "_probe_backend", lambda _binary, _args, _timeout: (0, "1.18.25")
    )
    data = tmp_path / "opencode-data"
    data.mkdir()
    (data / "auth.json").write_text(
        json.dumps({"opencode-go": {"type": "api"}, "anthropic": {"type": "oauth"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_backends, "_opencode_data_dir", lambda: data)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    fields = _status_lines(backend_status(BACKEND_OPENCODE))
    assert fields["Connected providers"] == "anthropic, opencode-go"


def _failing_opencode_server(monkeypatch, error: str) -> None:
    def fail():
        raise OSError(error)

    monkeypatch.setattr(agent_backends, "opencode_server", fail)
    monkeypatch.setattr(agent_backends, "_opencode_server_path", "/opt/opencode/bin/opencode")


def test_opencode_provider_list_failure_keeps_opencodes_words_and_logs_them(monkeypatch, caplog):
    error = "Error: Database is not empty and has no session table"
    _failing_opencode_server(monkeypatch, error)
    with caplog.at_level("WARNING", logger="blindpilot.opencode"):
        providers, connected, message = agent_backends.opencode_providers()
    assert (providers, connected) == ([], set())
    assert message.startswith("The provider list is empty because opencode did not start")
    assert error in message
    assert "older version" in message
    assert "Do not delete that database" in message
    records = [r.getMessage() for r in caplog.records if r.name == "blindpilot.opencode"]
    assert len(records) == 1
    assert error in records[0]
    assert "/opt/opencode/bin/opencode" in records[0]


def test_opencode_provider_list_failure_only_explains_the_database_when_it_is_that(
    monkeypatch,
):
    _failing_opencode_server(monkeypatch, "EADDRINUSE: address already in use")
    _providers, _connected, message = agent_backends.opencode_providers()
    assert "EADDRINUSE: address already in use" in message
    assert "database" not in message.casefold()
    assert message.endswith("The full error is in BlindPilot's log.")


def test_opencode_server_start_failure_never_repeats_its_password(monkeypatch):
    seen: list[str] = []

    def fake_popen(_args, **kwargs):
        password = kwargs["env"]["OPENCODE_SERVER_PASSWORD"]
        seen.append(password)
        return SimpleNamespace(
            stdout=io.StringIO(f"server failed, password was {password}\n"),
            poll=lambda: 1,
        )

    monkeypatch.setattr(agent_backends, "subprocess_env", lambda _binary: {})
    monkeypatch.setattr(agent_backends, "owned_popen", fake_popen)
    with pytest.raises(OSError) as raised:
        agent_backends.OpencodeServer("opencode")
    assert seen and seen[0]
    assert seen[0] not in str(raised.value)
    assert "password was [password]" in str(raised.value)


def test_status_reports_the_freebuff_account_from_its_stored_credentials(
    monkeypatch, tmp_path, fake_home
):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "freebuff")
    monkeypatch.setattr(
        agent_backends, "_probe_backend", lambda _binary, _args, _timeout: (0, "0.0.163")
    )
    credential = tmp_path / ".config" / "manicode" / "credentials.json"
    credential.parent.mkdir(parents=True)
    credential.write_text(
        json.dumps(
            {
                "default": {
                    "name": "A Person",
                    "email": "person@example.com",
                    "authToken": "secret-token",
                    "fingerprintId": "secret-id",
                    "fingerprintHash": "secret-hash",
                }
            }
        ),
        encoding="utf-8",
    )
    report = backend_status(BACKEND_FREEBUFF)
    fields = _status_lines(report)
    assert fields["Signed in"] == "yes"
    assert fields["Account"] == "A Person"
    assert fields["Email"] == "person@example.com"
    # The stored token is what the account is reached with. A report opened on
    # a shared screen, or read out loud in a room, must not carry it.
    assert "secret" not in report


def _usage_labels(lines: list[str]) -> list[str]:
    return [line.split(":", 1)[0] for line in lines]


def test_usage_reports_the_windows_claude_code_names_and_no_others(monkeypatch):
    """A plan window the account does not have is left out, not written as unknown."""
    monkeypatch.setattr(
        agent_backends,
        "_claude_usage_payload",
        lambda _binary, _timeout: {
            "rate_limits_available": True,
            "rate_limits": {
                # Out of order on purpose: the shortest window is what a
                # listener needs first, and the answer arrives in whatever
                # order the endpoint sends.
                "seven_day": {"utilization": 40, "resets_at": "2026-09-15T02:00:00+00:00"},
                "five_hour": {"utilization": 3, "resets_at": "2026-09-08T08:50:00+00:00"},
                "seven_day_opus": None,
                "seven_day_sonnet": {"utilization": None, "resets_at": None},
            },
        },
    )
    lines = agent_backends.backend_usage_lines(BACKEND_CLAUDE, "claude")
    assert _usage_labels(lines) == ["Five-hour limit", "Weekly limit"]
    assert "3% used" in lines[0]
    assert "40% used" in lines[1]


def test_usage_puts_the_accounts_own_weekly_window_before_one_models(monkeypatch):
    monkeypatch.setattr(
        agent_backends,
        "_claude_usage_payload",
        lambda _binary, _timeout: {
            "rate_limits_available": True,
            "rate_limits": {
                "seven_day": {"utilization": 2, "resets_at": "2026-09-15T02:00:00+00:00"},
                "model_scoped": [
                    {
                        "display_name": "Fable",
                        "utilization": 9,
                        "resets_at": "2026-09-15T02:00:00+00:00",
                    }
                ],
            },
        },
    )
    assert _usage_labels(agent_backends.backend_usage_lines(BACKEND_CLAUDE, "claude")) == [
        "Weekly limit",
        "Weekly Fable limit",
    ]


def test_usage_says_nothing_when_the_plan_windows_do_not_apply(monkeypatch):
    """An API key, Bedrock or Vertex session is metered by none of this."""
    monkeypatch.setattr(
        agent_backends,
        "_claude_usage_payload",
        lambda _binary, _timeout: {"rate_limits_available": False, "rate_limits": None},
    )
    assert agent_backends.backend_usage_lines(BACKEND_CLAUDE, "claude") == []


def test_usage_says_nothing_when_the_backend_could_not_be_asked(monkeypatch):
    monkeypatch.setattr(agent_backends, "_claude_usage_payload", lambda _binary, _timeout: None)
    monkeypatch.setattr(agent_backends, "_codex_usage_result", lambda _binary, _timeout: None)
    assert agent_backends.backend_usage_lines(BACKEND_CLAUDE, "claude") == []
    assert agent_backends.backend_usage_lines(BACKEND_CODEX, "codex") == []


def test_usage_names_a_codex_window_by_its_length_not_its_position():
    """Codex's `primary` is the weekly window on some plans and the five-hour one on others."""
    windows = agent_backends._codex_usage_windows(
        {
            "rateLimits": {
                "limitName": None,
                "primary": {"usedPercent": 5, "windowDurationMins": 10080, "resetsAt": 1789436033},
                "secondary": None,
            },
            "rateLimitsByLimitId": {
                "codex": {
                    "limitName": None,
                    "primary": {
                        "usedPercent": 5,
                        "windowDurationMins": 10080,
                        "resetsAt": 1789436033,
                    },
                    "secondary": None,
                },
                "codex_spark": {
                    "limitName": "Spark",
                    "primary": {
                        "usedPercent": 0,
                        "windowDurationMins": 300,
                        "resetsAt": 1788858356,
                    },
                    "secondary": {
                        "usedPercent": 1,
                        "windowDurationMins": 10080,
                        "resetsAt": 1789445156,
                    },
                },
            },
        }
    )
    lines = [
        agent_backends._usage_window_line(window)
        for window in agent_backends._ordered_windows(windows)
    ]
    # The same window arrives twice -- once under its limit id and once as the
    # account's own -- and is reported once.
    assert _usage_labels(lines) == [
        "Five-hour Spark limit",
        "Weekly limit",
        "Weekly Spark limit",
    ]


def test_usage_is_not_offered_by_the_backend_that_meters_nothing_of_its_own():
    """opencode spends whichever provider account is connected and meters none."""
    assert agent_backends.backend_usage_lines(BACKEND_OPENCODE, "cli") == []


def test_usage_keeps_two_codex_windows_that_would_be_called_the_same_thing():
    """A window is dropped as a repeat only when the figures say it is one.

    `limitName` and `windowDurationMins` are both nullable, so a limit can
    report two real windows that no name can tell apart. Losing one of those
    would lose a limit rather than a duplicate.
    """
    windows = agent_backends._codex_usage_windows(
        {
            "rateLimits": {
                "limitName": None,
                "primary": {"usedPercent": 12, "windowDurationMins": None, "resetsAt": 1788858356},
                "secondary": {
                    "usedPercent": 40,
                    "windowDurationMins": None,
                    "resetsAt": 1789445156,
                },
            },
            "rateLimitsByLimitId": {
                "codex": {
                    "limitName": None,
                    "primary": {
                        "usedPercent": 12,
                        "windowDurationMins": None,
                        "resetsAt": 1788858356,
                    },
                    "secondary": {
                        "usedPercent": 40,
                        "windowDurationMins": None,
                        "resetsAt": 1789445156,
                    },
                },
            },
        }
    )
    lines = [agent_backends._usage_window_line(window) for window in windows]
    # Two windows, reported once each: the default snapshot is the same limit
    # as the one in the map, and is recognised by its figures rather than by
    # the name the line would carry.
    assert _usage_labels(lines) == ["Primary limit", "Secondary limit"]
    assert "12% used" in lines[0]
    assert "40% used" in lines[1]


def test_usage_reports_the_freebuff_credit_balance_and_when_the_cycle_refills(monkeypatch):
    """FreeBuff counts credits rather than filling a window, and says so."""
    monkeypatch.setattr(
        agent_backends,
        "_freebuff_usage_payload",
        lambda _timeout: {
            "type": "usage-response",
            "usage": 250,
            "remainingBalance": 750,
            "next_quota_reset": "2026-10-08T04:25:51.218Z",
        },
    )
    lines = agent_backends.backend_usage_lines(BACKEND_FREEBUFF, "freebuff")
    assert _usage_labels(lines) == ["Credit balance"]
    # What is left is the figure worth hearing first; the fraction follows it.
    assert "750 credits left" in lines[0]
    assert "250 credits used this cycle" in lines[0]
    assert "25% used" in lines[0]
    assert "resets" in lines[0]


def test_usage_says_what_is_left_even_when_the_cycle_held_nothing(monkeypatch):
    """An empty balance has no fraction to report, and still has a figure."""
    monkeypatch.setattr(
        agent_backends,
        "_freebuff_usage_payload",
        lambda _timeout: {"usage": 0, "remainingBalance": 0, "next_quota_reset": None},
    )
    lines = agent_backends.backend_usage_lines(BACKEND_FREEBUFF, "freebuff")
    assert lines == ["Credit balance: 0 credits left, 0 credits used this cycle"]


# Held before the fixture that keeps the rest of the suite off the network
# replaces it, so the reading itself can still be exercised.
_REAL_FREEBUFF_USAGE_PAYLOAD = agent_backends._freebuff_usage_payload


def test_the_freebuff_balance_is_not_asked_for_when_nobody_is_signed_in(monkeypatch):
    """Signed out there is nothing to ask with, so no request is made."""
    reached = []
    monkeypatch.setattr(agent_backends, "_freebuff_account", lambda: None)
    monkeypatch.setattr(agent_backends, "_freebuff_app_url", lambda: reached.append("url") or "")
    assert _REAL_FREEBUFF_USAGE_PAYLOAD(5) is None
    assert reached == []


def test_usage_names_the_hermes_credentials_that_have_stopped_spending(monkeypatch, tmp_path):
    """Hermes runs on a pool, so what it meters is which of them are spent."""
    _hermes_pool(
        monkeypatch,
        tmp_path,
        {
            "anthropic": [
                {
                    "id": "31033c",
                    "label": "claude_code",
                    "last_status": "exhausted",
                    "last_error_code": 429,
                    "last_error_reason": "usage_limit_reached",
                    "last_error_reset_at": time.time() + 3600,
                }
            ],
            "opencode-go": [
                {
                    "id": "96e19e",
                    "label": "opencode-go",
                    "last_status": "exhausted",
                    "last_error_code": 401,
                    "last_error_reason": "CreditsError",
                    "last_error_message": "Insufficient balance. Manage your billing here: "
                    "https://opencode.ai/workspace/wrk_01/billing",
                    "last_error_reset_at": None,
                }
            ],
            "openrouter": [{"id": "59022e", "label": "openrouter", "last_status": "ok"}],
        },
    )
    lines = agent_backends.backend_usage_lines(agent_backends.BACKEND_HERMES, "hermes")
    # The credential still spending is not news, and is left out.
    assert _usage_labels(lines) == ["Provider anthropic (claude_code)", "Provider opencode-go"]
    # A rate limit comes back on its own and an empty wallet does not, which is
    # the difference worth saying out loud.
    assert "rate limit reached" in lines[0]
    assert "resets" in lines[0]
    assert "out of credits" in lines[1]
    # The provider's own message carries a billing URL, which a report read out
    # loud has no use for.
    assert "opencode.ai" not in "\n".join(lines)


def test_hermes_reports_nothing_while_every_credential_is_still_spending(monkeypatch, tmp_path):
    _hermes_pool(
        monkeypatch,
        tmp_path,
        {"anthropic": [{"id": "1", "label": "claude_code", "last_status": "ok"}]},
    )
    assert agent_backends.backend_usage_lines(agent_backends.BACKEND_HERMES, "hermes") == []


def test_status_names_the_providers_hermes_signed_in_to_rather_than_opencodes(
    monkeypatch, tmp_path
):
    """Hermes holds a credential per provider, and the report names its own."""
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "hermes")
    monkeypatch.setattr(
        agent_backends, "_probe_backend", lambda _binary, _args, _timeout: (0, "1.2.3")
    )
    data = tmp_path / "opencode-data"
    data.mkdir()
    (data / "auth.json").write_text(json.dumps({"opencode-go": {"type": "api"}}), encoding="utf-8")
    monkeypatch.setattr(agent_backends, "_opencode_data_dir", lambda: data)
    _hermes_pool(
        monkeypatch,
        tmp_path,
        {"anthropic": [{"id": "1", "label": "claude_code"}], "copilot": [{"id": "2"}]},
        active="anthropic",
    )
    fields = _status_lines(backend_status(agent_backends.BACKEND_HERMES))
    assert fields["Signed in"] == "yes"
    assert fields["Provider in use"] == "anthropic"
    assert fields["Connected providers"] == "anthropic, copilot"


def test_status_carries_the_usage_windows(monkeypatch):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "claude")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda _binary, args, _timeout: (
            (0, "2.1.263 (Claude Code)") if args == ["--version"] else (0, '{"loggedIn": true}')
        ),
    )
    monkeypatch.setattr(
        agent_backends,
        "_claude_usage_payload",
        lambda _binary, _timeout: {
            "rate_limits_available": True,
            "rate_limits": {
                "five_hour": {"utilization": 3, "resets_at": "2026-09-08T08:50:00+00:00"}
            },
        },
    )
    assert "Five-hour limit" in _status_lines(backend_status(BACKEND_CLAUDE))


def test_question_options_keep_their_previews():
    raw = [
        {
            "question": "Which plan?",
            "multiSelect": False,
            "options": [
                {"label": "Small", "description": "One file.", "preview": "plan: edit one file"},
                {"label": "Big", "description": "Many files."},
            ],
        }
    ]
    parsed = questions._questions(raw, multi_key="multiSelect")
    assert parsed[0].options[0].preview == "plan: edit one file"
    assert parsed[0].options[1].preview == ""
