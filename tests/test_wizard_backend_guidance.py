"""What the setup wizard says when a backend is not there.

Captured from NVDA on one press of "Install Hermes": a promise, a lie about
npm on a machine that has npm, and a fragment spliced into a sentence. The
root was that the only install machinery was npm's, so a backend that does
not come from npm — Hermes ships its own installer — was offered an install
that runs nothing and then reports npm as the reason.

Hermes is now installed through its own official installer, so every backend
the registry holds is installable in the wizard on Windows, macOS and Linux.
These tests pin what the user hears in every branch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import blindpilot_app as app
import installers
import portable_node
from agent_backends import (
    BACKEND_CLAUDE,
    BACKEND_CODEX,
    BACKEND_COMMANDCODE,
    BACKEND_HERMES,
)

wx = pytest.importorskip("wx")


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

    def Hide(self):
        self.shown = False

    def Enable(self, enabled=True):
        self.enabled = enabled

    def Disable(self):
        self.enabled = False

    def SetValue(self, text):
        self.text = text

    def Wrap(self, _width):
        pass

    def Layout(self):
        pass


class _Wizard:
    """A wizard as far as the check code is concerned: the attributes it
    touches, none of the chrome it would need on screen."""

    def __init__(self, backend):
        self.backend = backend
        self._backend_path = None
        self._step = 1
        self._cli_status = _Widget()
        self._cli_detail = _Widget()
        self._cli_log = _Widget()
        self._cli_install_btn = _Widget()
        self._cli_update_btn = _Widget()
        self._cli_path_btn = _Widget()
        self._cli_check_btn = _Widget()
        self._next_btn = _Widget()
        self._back_btn = _Widget()
        self._pages = [_Widget(), _Widget(), _Widget()]
        self._signin_btn = _Widget()
        self._already_btn = _Widget()
        self._open_page_btn = _Widget()
        self._signin_status = _Widget()
        # The check now says it is checking before it dispatches the work, so
        # this path is reached even when a plan Account exists.
        self._show_signin_status = lambda text: app.SetupWizard._show_signin_status(self, text)
        self._signin_intro = _Widget()
        self._welcome_text = _Widget()
        self._done_text = _Widget()
        self._login = None
        self._hidden_login = None

    def _find_selected_cli(self):
        return None

    def _selected_install_argv(self):
        return app.SetupWizard._selected_install_argv(self)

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

    def _run_login(self):
        return app.SetupWizard._run_login(self)

    def _run_hidden_login(self, binary):
        return app.SetupWizard._run_hidden_login(self, binary)

    def _stop_hidden_login(self):
        return app.SetupWizard._stop_hidden_login(self)

    def Layout(self):
        pass

    def __bool__(self):
        return True


def _said(monkeypatch):
    spoken: list[str] = []
    monkeypatch.setattr(app, "announce", lambda text, urgent=False: spoken.append(text))
    return spoken


def test_an_npm_backend_without_node_promises_node_not_npm(monkeypatch, wx_app):
    """Regression pin for an npm backend on a clean machine: the guidance is
    about Node.js, and the npm lie never appears anywhere."""
    wizard = _Wizard(BACKEND_CODEX)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: None)

    app.SetupWizard._check_npm_backend_cli(wizard)

    assert wizard._cli_install_btn.shown
    assert "Node.js" in wizard._cli_detail.text
    assert "npm could not be installed" not in wizard._cli_detail.text


def test_hermes_is_offered_an_install_of_its_own(monkeypatch, wx_app):
    """Hermes installs through its official installer now, so the wizard
    offers it — with Hermes' instructions, not npm's."""
    wizard = _Wizard(BACKEND_HERMES)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "C:/npm/npm.cmd")
    monkeypatch.setattr(
        installers, "_hermes_install_argv", lambda: ["powershell.exe", "-Command", "x"]
    )

    app.SetupWizard._check_npm_backend_cli(wizard)

    assert wizard._cli_install_btn.shown
    assert wizard._cli_status.text == "Hermes is not installed."
    assert "official" in wizard._cli_detail.text
    assert "npm" not in wizard._cli_detail.text
    assert "https://hermes-agent.nousresearch.com/docs" in wizard._cli_detail.text


def test_hermes_without_prerequisites_still_gets_its_own_guidance(monkeypatch, wx_app):
    """No PowerShell (or no curl): the message names what is missing and the
    manual instructions, never npm."""
    wizard = _Wizard(BACKEND_HERMES)
    monkeypatch.setattr(portable_node, "_find_npm", lambda: "C:/npm/npm.cmd")
    monkeypatch.setattr(installers, "_hermes_install_argv", lambda: None)

    app.SetupWizard._check_npm_backend_cli(wizard)

    assert not wizard._cli_install_btn.shown
    assert wizard._cli_status.text == "Hermes was not found."
    assert "https://hermes-agent.nousresearch.com/docs" in wizard._cli_detail.text
    assert "npm" not in wizard._cli_detail.text


def test_hermes_install_backend_goes_through_its_own_installer(monkeypatch):
    """install_backend routes Hermes to install_hermes — never npm."""
    lines: list[str] = []
    monkeypatch.setattr(
        installers,
        "install_hermes",
        lambda log: log("installing through the official installer") or "hermes.exe",
    )

    assert installers.install_backend(BACKEND_HERMES, lines.append) == "hermes.exe"
    assert any("official installer" in line for line in lines)


def test_the_failed_install_message_is_a_sentence_for_every_backend():
    """Hermes' install_command is a fragment ("See https://..."), and the old
    message spliced it after "using", which read as "yourself using See".
    The failure message must carry the command without splicing it into a
    sentence, for every backend the registry holds."""
    for backend in app.BACKENDS:
        message = installers._install_failure_message(backend)
        command = app.BACKENDS[backend].install_command
        assert f"using {command}" not in message
        assert command in message


def test_installing_hermes_promises_nothing_until_it_is_running(monkeypatch, wx_app):
    """The captured burst: the promise and the failures in one breath. The
    promise now belongs to the install that is actually going to run."""
    spoken = _said(monkeypatch)
    wizard = _Wizard(BACKEND_HERMES)
    monkeypatch.setattr(installers, "_hermes_install_argv", lambda: None)

    app.SetupWizard._install_cli(wizard)

    assert not any("This usually takes under a minute" in text for text in spoken)
    assert any("PowerShell" in text or "curl" in text for text in spoken)


class _InlineThread:
    """Runs the wizard's worker on this thread, so the test sees what it did."""

    def __init__(self, target=None, **_kwargs):
        self._target = target

    def start(self):
        if self._target is not None:
            self._target()


def test_command_code_signs_in_through_a_hidden_terminal(monkeypatch, wx_app):
    """Command Code's login needs a terminal only because its Ink UI refuses to
    start without one. It gets a terminal nobody can see, rather than a console
    window that exists for nothing the user reads or answers.
    """
    spawned: list[tuple[list[str], str]] = []
    ended: list[object] = []
    calls: list[tuple[bool, str]] = []

    class _Finished:
        def isalive(self):
            return False

    terminal = _Finished()
    monkeypatch.setattr(
        app,
        "spawn_hidden_terminal",
        lambda args, cwd: spawned.append((args, cwd)) or terminal,
    )
    monkeypatch.setattr(app, "end_hidden_terminal", ended.append)
    monkeypatch.setattr(app, "backend_auth_ok", lambda _backend: True)
    monkeypatch.setattr(app, "announce", lambda *a, **k: None)
    monkeypatch.setattr(app.threading, "Thread", _InlineThread)
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn, *a: fn(*a))

    wizard = _Wizard(BACKEND_COMMANDCODE)
    wizard._backend_path = "C:/npm/command-code.cmd"
    wizard._on_login_done = lambda ok, failure: calls.append((ok, failure))

    app.SetupWizard._do_login(wizard)

    assert spawned == [(["C:/npm/command-code.cmd", "login"], str(Path.home()))]
    assert ended == [terminal]
    # The CLI is the only thing that knows whether the browser round-trip
    # landed, so the wizard reports what it says rather than what it guessed.
    assert calls == [(True, "")]
    assert wizard._login is None


def test_command_code_sign_in_copy_is_about_an_account(monkeypatch, wx_app):
    """Command Code signs in to an account in a browser. Its copy must not
    promise a terminal window to answer, and must not borrow Hermes' wording
    about a provider and model, which describes a different thing entirely."""
    wizard = _Wizard(BACKEND_COMMANDCODE)
    app.SetupWizard._refresh_backend_copy(wizard)
    text = wizard._signin_intro.text
    assert "provider and model" not in text
    assert "terminal window" not in text
    assert "browser" in text
    assert "command-code login" in text


def test_claude_on_linux_signs_in_from_a_terminal_without_a_code(monkeypatch, wx_app):
    """Linux regression: `claude auth login` demands a pasted code the wizard
    has nowhere to accept. Plain `claude` in a terminal runs the browser
    approve/deny flow instead, and the wizard watches for it to land."""
    launched: list[list[str]] = []
    watched: list[str] = []
    monkeypatch.setattr(app.platform, "system", lambda: "Linux")
    monkeypatch.setattr(app, "_clear_stale_login", lambda *_a: None)
    monkeypatch.setattr(app.threading, "Thread", _InlineThread)
    monkeypatch.setattr(app, "announce", lambda *a, **k: None)

    wizard = _Wizard(BACKEND_CLAUDE)
    wizard._backend_path = "/usr/bin/claude"
    wizard._launch_login_terminal = lambda args: launched.append(args)
    wizard._watch_for_sign_in = lambda backend, _step: watched.append(backend)

    app.SetupWizard._do_login(wizard)

    assert launched == [["/usr/bin/claude"]]
    assert watched == [BACKEND_CLAUDE]
    assert wizard._login is None


def test_claude_on_linux_sign_in_copy_names_the_terminal_keys(monkeypatch, wx_app):
    wizard = _Wizard(BACKEND_CLAUDE)
    monkeypatch.setattr(app.platform, "system", lambda: "Linux")

    app.SetupWizard._refresh_backend_copy(wizard)

    text = wizard._signin_intro.text
    assert "press Enter, then press 1" in text
    assert "approve or deny" in text
    assert "no code to paste" in text
    assert not wizard._open_page_btn.shown


def test_claude_off_linux_still_uses_the_code_login(monkeypatch, wx_app):
    wizard = _Wizard(BACKEND_CLAUDE)
    monkeypatch.setattr(app.platform, "system", lambda: "Windows")

    assert not app.SetupWizard._claude_linux_login(wizard)
    assert app.SetupWizard._terminal_login_args(wizard) == ["auth", "login"]


def test_hermes_sign_in_copy_still_names_its_provider_picker(monkeypatch, wx_app):
    """Hermes' "login" is its model picker, so its copy stays as it was."""
    wizard = _Wizard(BACKEND_HERMES)
    app.SetupWizard._refresh_backend_copy(wizard)
    assert "provider and model" in wizard._signin_intro.text
    assert "terminal window" in wizard._signin_intro.text


def test_codex_setup_uses_the_plan_account_instead_of_asking_for_another_login(monkeypatch):
    """One sign-in: a connected ChatGPT plan Account means no Codex login step.

    The plan Account is also saved as the backend's choice, so the default
    survives the wizard closing rather than evaporating with it.
    """
    import agent_backends

    plan = agent_backends.PlanAccount(7, "Work plan")
    wizard = _Wizard(BACKEND_CODEX)
    wizard._find_selected_cli = lambda: "codex"
    wizard._plan_account_for_codex = lambda: plan
    wizard._show_plan_account = lambda chosen: app.SetupWizard._show_plan_account(wizard, chosen)
    spoken = _said(monkeypatch)
    checked: list[str] = []
    monkeypatch.setattr(
        app, "backend_auth_ok", lambda backend, **kwargs: checked.append(backend) or False
    )

    # The lookup now runs on a worker so it cannot freeze the wizard, so the
    # test runs that worker inline and joins it here.
    class _Thread:
        def __init__(self, target, daemon=False, name=""):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(app.threading, "Thread", _Thread)
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn, *a: fn(*a))

    app.SetupWizard._check_signin(wizard)

    assert checked == [], "setup asked Codex for a separate sign-in"
    assert agent_backends.codex_plan_account() == plan, "setup did not make it the default"
    assert "Work plan" in wizard._signin_status.text
    assert not wizard._signin_btn.enabled
    assert not wizard._already_btn.enabled
    assert not wizard._open_page_btn.shown, "a sign-in page was still offered"
    assert wizard._signin_status.text in spoken, "the reason was not announced"


def test_codex_setup_asks_for_its_own_login_when_no_plan_account_is_connected():
    """No plan Account: the wizard still offers Codex's own login as before."""
    wizard = _Wizard(BACKEND_CODEX)

    assert app.SetupWizard._plan_account_for_codex(wizard) is None


def test_a_plan_account_that_no_longer_exists_is_not_offered(monkeypatch):
    """A saved choice nothing can run on must not hide the sign-in step."""
    import agent_backends

    assert agent_backends.save_codex_plan_account(agent_backends.PlanAccount(7, "Gone"))
    wizard = _Wizard(BACKEND_CODEX)

    assert app.SetupWizard._plan_account_for_codex(wizard) is None


def _collect_sign_in(monkeypatch, wizard):
    calls: list[tuple[bool, str]] = []
    monkeypatch.setattr(app, "announce", lambda *a, **k: None)
    monkeypatch.setattr(app, "backend_auth_ok", lambda _backend: True)
    monkeypatch.setattr(app.threading, "Thread", _InlineThread)
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn, *a: fn(*a))
    wizard._on_login_done = lambda ok, failure: calls.append((ok, failure))
    return calls


def test_a_stopped_hidden_sign_in_says_nothing_about_the_next_backend(monkeypatch, wx_app):
    wizard = _Wizard(BACKEND_COMMANDCODE)
    wizard._backend_path = "C:/npm/command-code.cmd"
    calls = _collect_sign_in(monkeypatch, wizard)

    class _Terminal:
        def isalive(self):
            # The user goes Back and picks another backend while this one waits.
            wizard._stop_hidden_login()
            wizard.backend = BACKEND_CODEX
            return False

    monkeypatch.setattr(app, "spawn_hidden_terminal", lambda _args, _cwd: _Terminal())
    monkeypatch.setattr(app, "end_hidden_terminal", lambda _terminal: None)

    app.SetupWizard._do_login(wizard)

    assert calls == []


@pytest.mark.parametrize("stopped", [True, False])
def test_a_stopped_sign_in_says_nothing_about_the_next_backend(monkeypatch, wx_app, stopped):
    wizard = _Wizard(BACKEND_CODEX)
    wizard._backend_path = "codex"
    calls = _collect_sign_in(monkeypatch, wizard)

    class _Login:
        failure = ""

        def run(self, *_args, **_kwargs):
            if stopped:
                wizard._login = None
            return 0

    wizard._login = _Login()

    app.SetupWizard._run_login(wizard)

    assert calls == ([] if stopped else [(True, "")])
