"""Setting up muse-cli completely: the Chrome sign-in reader and the wizard.

Maria's report: BlindPilot does not automatically set up muse-cli. The
install itself worked, but signing in from Chrome on Windows or Linux goes
through agent-browser, an npm package muse-cli's own instructions have the
user install by hand -- BlindPilot installed neither it nor Node, and the
wizard's generic terminal text never mentioned Chrome's remote-debugging
step, so the sign-in terminal could only fail. Worse, the sign-in is a
one-shot copy whose console closed the moment it exited, taking the
failure text with it.

These tests pin the fix: Install also installs agent-browser through the
portable Node machinery, the wizard tells a muse.ai user the steps their
browser actually needs, and the muse.ai sign-in terminal stays open.
"""

from __future__ import annotations

import pytest

import blindpilot_app as app
import installers
import portable_node
from agent_backends import BACKEND_COPILOT, BACKEND_MUSEAI

wx = pytest.importorskip("wx")


# ---------------------------------------------------------------------------
# portable_node: finding and installing agent-browser


def test_find_agent_browser_prefers_path(monkeypatch):
    monkeypatch.setattr(portable_node.shutil, "which", lambda _name: "/usr/bin/agent-browser")

    assert portable_node.find_agent_browser() == "/usr/bin/agent-browser"


def test_find_agent_browser_finds_the_managed_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(portable_node.shutil, "which", lambda _name: None)
    monkeypatch.setattr(portable_node.platform, "system", lambda: "Linux")
    (tmp_path / "agent-browser").write_text("#!/bin/sh\n")
    monkeypatch.setattr(portable_node, "_managed_npm_bin_dir", lambda: tmp_path)

    assert portable_node.find_agent_browser() == str(tmp_path / "agent-browser")


def test_find_agent_browser_missing_is_none(monkeypatch, tmp_path):
    monkeypatch.setattr(portable_node.shutil, "which", lambda _name: None)
    monkeypatch.setattr(portable_node, "_managed_npm_bin_dir", lambda: tmp_path)

    assert portable_node.find_agent_browser() is None


def test_agent_browser_install_argv_uses_the_managed_prefix(monkeypatch, tmp_path):
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "/opt/node/npm")
    monkeypatch.setattr(portable_node, "_managed_npm_prefix", lambda: tmp_path)

    argv = portable_node.agent_browser_install_argv()

    assert argv == [
        "/opt/node/npm",
        "install",
        "--global",
        "--prefix",
        str(tmp_path),
        "agent-browser",
    ]


def test_agent_browser_install_argv_is_none_without_npm(monkeypatch):
    monkeypatch.setattr(portable_node, "_find_npm", lambda: None)

    assert portable_node.agent_browser_install_argv() is None


# ---------------------------------------------------------------------------
# installers: the reader is part of installing muse-cli


def _reader_absent(monkeypatch):
    """Pretend agent-browser is nowhere, on a pretend Windows."""
    monkeypatch.setattr(installers.platform, "system", lambda: "Windows")
    monkeypatch.setattr(portable_node, "find_agent_browser", lambda: None)


def test_cookie_reader_installs_through_the_managed_npm(monkeypatch):
    _reader_absent(monkeypatch)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "/opt/node/npm")
    monkeypatch.setattr(
        portable_node,
        "agent_browser_install_argv",
        lambda: ["/opt/node/npm", "install", "--global", "agent-browser"],
    )
    runs = []
    monkeypatch.setattr(
        portable_node,
        "_run_logged_process",
        lambda argv, _log, env=None: runs.append(argv) or 0,
    )
    monkeypatch.setattr(portable_node, "_npm_environment", lambda _npm: {})
    monkeypatch.setattr(installers.install_path, "_add_to_process_path", lambda _path: None)
    # The first look found nothing (see _reader_absent); the second, after
    # the install, finds it.
    looks = {"count": 0}

    def find_after_install():
        looks["count"] += 1
        return None if looks["count"] == 1 else "/managed/bin/agent-browser"

    monkeypatch.setattr(portable_node, "find_agent_browser", find_after_install)

    log: list[str] = []
    installers._ensure_museai_cookie_reader(log.append)

    assert runs == [["/opt/node/npm", "install", "--global", "agent-browser"]]
    assert any("agent-browser" in line for line in log)


def test_cookie_reader_installs_portable_node_when_there_is_no_npm(monkeypatch):
    _reader_absent(monkeypatch)
    state = {"npm": None, "node_installed": False, "looks": 0}
    monkeypatch.setattr(portable_node, "_find_npm", lambda: state["npm"])

    def install_node(_log):
        state["node_installed"] = True
        state["npm"] = "/managed/npm"
        return "/managed/npm"

    def find_reader():
        state["looks"] += 1
        return None if state["looks"] == 1 else "/managed/bin/agent-browser"

    monkeypatch.setattr(portable_node, "find_agent_browser", find_reader)
    monkeypatch.setattr(portable_node, "install_portable_node", install_node)
    monkeypatch.setattr(
        portable_node, "agent_browser_install_argv", lambda: ["/managed/npm", "install"]
    )
    monkeypatch.setattr(portable_node, "_run_logged_process", lambda *_a, **_k: 0)
    monkeypatch.setattr(portable_node, "_npm_environment", lambda _npm: {})
    monkeypatch.setattr(installers.install_path, "_add_to_process_path", lambda _path: None)

    installers._ensure_museai_cookie_reader(lambda _line: None)

    assert state["node_installed"]


def test_cookie_reader_reports_instead_of_failing_without_node(monkeypatch):
    _reader_absent(monkeypatch)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: None)
    monkeypatch.setattr(portable_node, "install_portable_node", lambda _log: None)

    log: list[str] = []
    installers._ensure_museai_cookie_reader(log.append)

    assert any("Firefox" in line for line in log)


def test_cookie_reader_is_not_needed_on_macos(monkeypatch):
    monkeypatch.setattr(installers.platform, "system", lambda: "Darwin")

    def forbidden():
        raise AssertionError("macOS reads Chromium itself; no reader is looked for")

    monkeypatch.setattr(portable_node, "find_agent_browser", forbidden)

    installers._ensure_museai_cookie_reader(lambda _line: None)


def test_cookie_reader_already_present_is_left_alone(monkeypatch):
    monkeypatch.setattr(installers.platform, "system", lambda: "Windows")
    monkeypatch.setattr(portable_node, "find_agent_browser", lambda: "/usr/bin/agent-browser")

    def forbidden(*_a, **_k):
        raise AssertionError("nothing is installed when the reader is there")

    monkeypatch.setattr(portable_node, "_find_npm", forbidden)

    installers._ensure_museai_cookie_reader(lambda _line: None)


# ---------------------------------------------------------------------------
# The wizard: what a muse.ai user is told, and a terminal that stays open


class _Widget:
    def __init__(self):
        self.text = ""
        self.shown = False
        self.enabled = True

    def SetLabel(self, text):
        self.text = text

    def GetLabel(self):
        return self.text

    def Show(self, show=True):
        self.shown = show

    def Enable(self, enabled=True):
        self.enabled = enabled

    def Layout(self):
        pass


class _Wizard:
    """A wizard as far as the copy and the login command are concerned."""

    def __init__(self, backend):
        self.backend = backend
        self._backend_path = None
        self._pages = [_Widget(), _Widget(), _Widget(), _Widget(), _Widget()]
        self._signin_btn = _Widget()
        self._already_btn = _Widget()
        self._open_page_btn = _Widget()
        self._signin_status = _Widget()
        self._signin_intro = _Widget()
        self._welcome_text = _Widget()
        self._done_text = _Widget()
        self._cli_install_btn = _Widget()
        self._cli_update_btn = _Widget()

    def _claude_linux_login(self):
        return app.SetupWizard._claude_linux_login(self)

    def _login_needs_terminal(self):
        return app.SetupWizard._login_needs_terminal(self)

    def _login_watched(self):
        return app.SetupWizard._login_watched(self)

    def _terminal_login_args(self):
        return app.SetupWizard._terminal_login_args(self)

    def _login_terminal_command(self, binary):
        return app.SetupWizard._login_terminal_command(self, binary)

    def Layout(self):
        pass

    def __bool__(self):
        return True


def test_wizard_tells_a_windows_chrome_user_the_debugging_step(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Windows")
    wizard = _Wizard(BACKEND_MUSEAI)

    app.SetupWizard._refresh_backend_copy(wizard)

    assert "chrome://inspect/#remote-debugging" in wizard._signin_intro.text
    assert "Firefox" in wizard._signin_intro.text


def test_wizard_tells_a_mac_user_to_sign_in_in_the_browser_first(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Darwin")
    wizard = _Wizard(BACKEND_MUSEAI)

    app.SetupWizard._refresh_backend_copy(wizard)

    assert "Safe Storage" in wizard._signin_intro.text
    assert "remote debugging" not in wizard._signin_intro.text


def test_museai_signin_terminal_stays_open_on_windows(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Windows")
    wizard = _Wizard(BACKEND_MUSEAI)

    assert wizard._login_terminal_command("muse-cli") == [
        "cmd",
        "/k",
        "muse-cli",
        "auth",
        "export",
    ]


def test_museai_signin_terminal_waits_for_enter_on_linux(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Linux")
    wizard = _Wizard(BACKEND_MUSEAI)

    command = wizard._login_terminal_command("muse-cli")

    assert command[:2] == ["bash", "-c"]
    assert "muse-cli auth export" in command[2]
    assert "read -r _" in command[2]


def test_museai_signin_terminal_is_plain_on_macos(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Darwin")
    wizard = _Wizard(BACKEND_MUSEAI)

    assert wizard._login_terminal_command("muse-cli") == ["muse-cli", "auth", "export"]


def test_other_backends_signin_terminal_is_unchanged(monkeypatch):
    monkeypatch.setattr(app.platform, "system", lambda: "Windows")
    wizard = _Wizard(BACKEND_COPILOT)

    assert wizard._login_terminal_command("copilot") == ["copilot", "login"]
