"""Installed agents are kept current without being asked, and never under a turn."""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest

import agent_backends
import agent_updates
import backend_gate
import installers
import portable_node
from agent_backends import BACKEND_CLAUDE, BACKEND_CODEX, BACKEND_MUSE
from backend_updates import BackendUpdateResult, BackendUpdateState
from backend_workers.factory import _wait_for_updates


@pytest.fixture
def world(monkeypatch):
    """Claude Code and an old Codex are installed; an update makes it new."""
    state = SimpleNamespace(
        installed={BACKEND_CLAUDE: "2.1.0", BACKEND_CODEX: "0.157.1"},
        newest={BACKEND_CLAUDE: "2.1.0", BACKEND_CODEX: "0.180.0"},
        works=True,
        asked=[],
        said=[],
        refreshed=[],
        clock=0.0,
        cfg={},
    )

    def check(backend, force):
        have, new = state.installed[backend], state.newest[backend]
        npm = backend == BACKEND_CODEX
        newer = BackendUpdateState.UPDATE_AVAILABLE
        found = newer if npm and have != new else BackendUpdateState.CURRENT
        source = "npm" if npm else "official_installer"
        return BackendUpdateResult(backend, backend, have, new if npm else None, found, source, 0)

    def update(backend, _log, only_if_free):
        assert only_if_free
        state.asked.append(backend)
        if state.works:
            state.installed[backend] = state.newest[backend]
        return state.works

    monkeypatch.setattr(agent_updates, "_installed", lambda b: b if b in state.installed else None)
    monkeypatch.setattr(installers, "update_backend", update)
    monkeypatch.setattr(installers, "_executable_version", lambda b: state.installed[b])
    monkeypatch.setattr(agent_updates, "_wanted", set())
    state.runner = agent_updates.Runner(
        lambda: state.cfg, state.said.append, state.refreshed.append, lambda: state.clock
    )
    monkeypatch.setattr(state.runner, "_service", SimpleNamespace(check=check))
    return state


def test_an_old_codex_is_updated_and_said_without_being_asked(world):
    world.runner.run()
    assert world.installed[BACKEND_CODEX] == "0.180.0"
    assert world.said == ["Codex was updated to 0.180.0."]
    assert world.refreshed == [BACKEND_CODEX]


def test_an_agent_with_its_own_updater_is_asked_to_update_itself(world):
    world.newest[BACKEND_CLAUDE] = "2.2.0"
    world.runner.run()
    assert set(world.asked) == {BACKEND_CLAUDE, BACKEND_CODEX}
    assert "Claude Code was updated to 2.2.0." in world.said


def test_it_looks_again_hours_later_or_at_once_when_a_model_was_refused(world):
    world.runner.run()
    world.newest[BACKEND_CODEX] = "0.181.0"
    world.runner.run()
    assert world.installed[BACKEND_CODEX] == "0.180.0"
    agent_updates.want(BACKEND_CODEX)
    world.runner.run()
    assert world.installed[BACKEND_CODEX] == "0.181.0"
    world.newest[BACKEND_CODEX] = "0.182.0"
    world.clock = agent_updates.EVERY_SECONDS
    world.runner.run()
    assert world.installed[BACKEND_CODEX] == "0.182.0"


def test_a_running_turn_is_left_alone_and_the_update_follows_it(world):
    with backend_gate.turn(BACKEND_CODEX):
        world.runner.run()
        assert BACKEND_CODEX not in world.asked
    world.runner.run()
    assert BACKEND_CODEX in world.asked


def test_a_failure_is_said_once_after_several_tries(world):
    world.works = False
    world.installed.pop(BACKEND_CLAUDE)
    for _ in range(agent_updates.TRIES + 2):
        world.runner.run()
    assert len(world.asked) == agent_updates.TRIES
    assert len(world.said) == 1 and world.said[0].startswith("Codex could not be updated.")


def test_turned_off_it_updates_nothing(world):
    world.cfg[agent_updates.CONFIG_KEY] = False
    world.runner.run()
    assert world.asked == []


def test_every_backend_has_an_updater():
    assert set(installers.UPDATERS) == set(agent_backends.BACKENDS)


def test_a_turn_waits_for_the_update_of_its_agent_and_says_so():
    said, ran = [], threading.Event()
    worker = SimpleNamespace(run=ran.set)
    _wait_for_updates(
        BACKEND_CODEX, worker, lambda kind, text: said.append((kind, text)), lambda: None
    )
    with backend_gate.update(BACKEND_CODEX):
        turn = threading.Thread(target=worker.run, daemon=True)
        turn.start()
        assert not ran.wait(0.3)
    assert ran.wait(5)
    turn.join(5)
    assert said == [("notice", "Updating Codex first. Your message is sent after.")]


def test_stop_ends_a_turn_that_waits_for_an_update():
    ran, done = threading.Event(), threading.Event()
    worker = SimpleNamespace(run=ran.set, _cancelled=False)
    _wait_for_updates(BACKEND_CODEX, worker, lambda *_said: None, done.set)
    with backend_gate.update(BACKEND_CODEX):
        turn = threading.Thread(target=worker.run, daemon=True)
        turn.start()
        time.sleep(0.05)
        worker._cancelled = True
        turn.join(5)
        assert not turn.is_alive()
    assert done.is_set() and not ran.is_set()
    assert not backend_gate.in_turn(BACKEND_CODEX)


def test_an_agent_serrebios_updates_is_left_to_it(tmp_path):
    tool = tmp_path / "serrebios-tool"
    tool.touch()
    (tmp_path / "codex").symlink_to(tool) if os.name == "posix" else pytest.skip("Linux only")
    assert installers.updated_by_system(str(tmp_path / "codex"))
    assert not installers.updated_by_system(str(tmp_path / "other"))


def test_a_copy_in_the_persons_own_npm_folder_is_updated_there(monkeypatch, tmp_path):
    windows = agent_backends.platform.system() == "Windows"
    binary = tmp_path / "codex.cmd" if windows else tmp_path / "bin" / "codex"
    modules = tmp_path / "node_modules" if windows else tmp_path / "lib" / "node_modules"
    binary.parent.mkdir(exist_ok=True)
    binary.touch()
    assert portable_node._own_npm_prefix(BACKEND_CODEX, str(binary)) is None
    (modules / "@openai" / "codex").mkdir(parents=True)
    assert portable_node._own_npm_prefix(BACKEND_CODEX, str(binary)) == tmp_path
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "npm")
    argv = portable_node._npm_update_argv(BACKEND_CODEX, tmp_path)
    assert argv[argv.index("--prefix") + 1] == str(tmp_path)
    assert argv[-1] == "@openai/codex@latest"


@pytest.mark.parametrize(
    ("check", "ran"),
    [
        ("✓ Up to date with the latest release (v1.2.0).", False),
        ("→ Selected release available: v1.3.0", True),
    ],
)
def test_hermes_is_updated_by_its_own_command(monkeypatch, check, ran):
    """Its installer keeps an existing copy, so running that updated nothing."""
    asked = []

    def run(argv, log, env=None):
        asked.append(argv[1:])
        log(check)
        return 0

    monkeypatch.setattr(installers, "_hermes_binary_after_install", lambda: "hermes")
    monkeypatch.setattr(installers, "_executable_version", lambda _b: "1.2.0")
    monkeypatch.setattr(installers, "_hermes_installer_env", lambda _log: None)
    monkeypatch.setattr(portable_node, "_run_logged_process", run)
    assert installers._update_hermes("hermes", lambda _line: None)
    assert (["update", "--yes"] in asked) is ran


def test_setup_offers_an_update_for_agents_that_only_update_themselves(monkeypatch):
    """It said "is current" without having looked, and hid the button."""
    wx = pytest.importorskip("wx")
    import blindpilot_app as app

    _app = wx.GetApp() or wx.App(False)
    monkeypatch.setattr(app, "announce", lambda *_a, **_k: None)
    wizard = app.SetupWizard(None, None, BACKEND_MUSE)
    try:
        wizard._step = 1
        result = BackendUpdateResult(
            BACKEND_MUSE, "muse", "1.5.5", None, BackendUpdateState.CURRENT, "official_installer", 0
        )
        wizard._on_backend_update_check(
            wizard._update_check_generation, BACKEND_MUSE, "muse", result
        )
        assert wizard._cli_update_btn.IsShown()
        assert "is installed" in wizard._cli_status.GetLabel()
    finally:
        wizard.Destroy()


def test_manual_update_waits_for_a_turn():
    started = threading.Event()

    def install():
        with backend_gate.update(BACKEND_CODEX) as free:
            if free:
                started.set()

    with backend_gate.turn(BACKEND_CODEX):
        update = threading.Thread(target=install, daemon=True)
        update.start()
        assert not started.wait(0.2)
    update.join(5)
    assert started.is_set()
