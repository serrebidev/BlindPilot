"""Stable test fixtures for Windows and screen-reader development machines."""

from __future__ import annotations

import logging
import queue
import shutil
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import pytest

import backend_pool


if sys.platform == "darwin":
    # The app loads AppKit as it starts. Unloaded, the first test to announce
    # anything pays for it inside whatever callback it is timing.
    try:
        import AppKit  # noqa: F401
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def git_commands_use_their_own_repository(monkeypatch):
    """A Git hook's repository must not leak into temporary test repositories.

    Hooks export repository-local variables such as GIT_DIR. Git honours them
    even with ``git -C temporary_folder``, so a test's ``git add`` can otherwise
    replace the real checkout's index. These are the variables reported by
    ``git rev-parse --local-env-vars``; global and system config stay in place.
    """
    for name in (
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_OBJECT_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_REPLACE_REF_BASE",
        "GIT_PREFIX",
        "GIT_SHALLOW_FILE",
        "GIT_COMMON_DIR",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_ambient_github_tokens(monkeypatch):
    """Copilot counts an exported token as a sign-in. CI runners (Forgejo's
    exports GITHUB_TOKEN to every job) and developer shells must not change
    which backends the tests see as signed in."""
    for name in (
        "COPILOT_GITHUB_TOKEN",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GITEA_TOKEN",
        "FORGEJO_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_real_hermes_command_list(monkeypatch):
    """Opening the slash picker on Hermes asks a real Hermes, which a machine
    with Hermes installed would start. Tests about that list set their own."""
    import hermes_backend

    monkeypatch.setattr(hermes_backend, "hermes_slash_commands", lambda _cwd=None: [])


@pytest.fixture(autouse=True)
def no_real_claude_command_list(monkeypatch):
    """The slash picker on Claude Code asks a real Claude Code the same way."""
    import claude_session

    monkeypatch.setattr(claude_session, "fetch_commands", lambda _cwd=None: [])


@pytest.fixture(autouse=True)
def museai_main_chat_is_looked_up_again(monkeypatch):
    """muse.ai's main chat id is remembered per run; each test is a new run."""
    import museai_backend

    monkeypatch.setattr(museai_backend, "_MAIN_SESSION", None)


@pytest.fixture(autouse=True)
def no_real_native_muse(monkeypatch, tmp_path_factory):
    """The developer's own native Windows Muse must not answer for a test.

    Native Muse is found in $MUSE_INSTALL_DIR or %LOCALAPPDATA%\\Programs\\muse;
    pointing the variable at an empty folder keeps every test on the layout it
    sets up itself. Tests about the native install set the variable again.
    """
    monkeypatch.setenv("MUSE_INSTALL_DIR", str(tmp_path_factory.mktemp("no-native-muse")))


@pytest.fixture(autouse=True)
def diagnostics_stay_out_of_the_real_log(request, monkeypatch):
    """Keep everything a test writes down out of the installed app's own log.

    A turn that ends without finishing leaves an account of itself, and tests
    drive that path deliberately. The person running them should not find test
    wreckage in the folder the application they use every day writes to.

    This has to be a blanket redirect rather than a patch on one method:
    `test_startup` calls `main()`, which starts logging for the whole process,
    and any test that reaches an error path writes through it from then on.
    """
    try:
        import diagnostics
    except Exception:
        # A build without it has nothing to redirect, and this fixture must not
        # be the reason its tests cannot run.
        yield
        return
    # This one only asks where the real log would go and writes nothing, so
    # the redirect would leave it testing this fixture instead of log_dir.
    if request.node.name == "test_the_log_does_not_live_in_the_roaming_profile":
        yield
        return
    # Made the same way as `tmp_path` below, for the same reason: pytest's own
    # temporary directories carry an ACL these machines cannot write through.
    logs = Path(tempfile.mkdtemp(prefix="blindpilot-test-logs-"))
    monkeypatch.setattr(diagnostics, "log_dir", lambda: logs)
    try:
        yield
    finally:
        # Every handle released before the directory goes, or Windows refuses
        # to delete a file faulthandler is still holding.
        diagnostics.stop_logging()
        shutil.rmtree(logs, ignore_errors=True)


@pytest.fixture(autouse=True)
def the_usage_report_stays_off_the_network(monkeypatch):
    """No test asks a provider's account service how much credit is left.

    FreeBuff's usage line is one request against the account it signed in with.
    A test that reached it would depend on a network being there, on a live
    account, and on whatever that account's balance happened to be that day.
    The tests that mean to exercise the reading hand it a payload of their own,
    which replaces this.
    """
    try:
        import agent_backends
    except Exception:
        yield
        return
    import commandcode_backend
    import copilot_backend

    monkeypatch.setattr(agent_backends, "_freebuff_usage_payload", lambda _timeout: None)
    monkeypatch.setattr(agent_backends, "_freebuff_get", lambda _path, _timeout: None)
    monkeypatch.setattr(agent_backends, "_freebuff_live_cache", None)
    monkeypatch.setattr(agent_backends, "_codex_activity_result", lambda _binary, _timeout: None)
    monkeypatch.setattr(agent_backends, "_hermes_usage_payload", lambda _binary, _timeout: None)
    monkeypatch.setattr(commandcode_backend, "commandcode_credits", lambda _timeout=10: None)
    monkeypatch.setattr(copilot_backend, "copilot_quota", lambda _binary, _timeout=20: None)
    yield


@pytest.fixture(autouse=True)
def notifications_stay_off_the_desktop(monkeypatch):
    """No test puts a real system notification on the screen.

    A test process is never the active application, so every turn a test
    finishes would otherwise count as one that ended in the background. The
    tests that mean to exercise notifications turn the setting back on.
    """
    try:
        import blindpilot_app
    except Exception:
        yield
        return
    monkeypatch.setattr(blindpilot_app.SETTINGS, "notify_in_background", False)
    yield


@pytest.fixture(autouse=True)
def chat_data_stays_out_of_the_real_folder(monkeypatch):
    """Point Chat mode's data folder at a throwaway directory for every test.

    `accessible_ai.storage.paths.app_data_dir` is where chat.sqlite3 and the
    chat log go, and it creates the folder when asked. Left alone, any test
    that opens Chat mode writes into the installed app's own %APPDATA% folder.
    """
    try:
        from accessible_ai.storage import paths
    except Exception:
        yield
        return
    data = Path(tempfile.mkdtemp(prefix="blindpilot-test-chat-"))
    monkeypatch.setattr(paths, "system_config_dir", lambda: data)
    try:
        yield
    finally:
        # The chat log handler holds the file open on Windows; drop it first.
        chat_logger = logging.getLogger("accessible_ai")
        for handler in list(chat_logger.handlers):
            if (
                isinstance(handler, logging.FileHandler)
                and Path(handler.baseFilename).parent == data
            ):
                chat_logger.removeHandler(handler)
                handler.close()
        shutil.rmtree(data, ignore_errors=True)


@pytest.fixture(autouse=True)
def chat_keys_stay_out_of_the_real_credential_store(request, monkeypatch):
    """Give every test a throwaway in-memory store for Chat mode's API keys.

    Test databases number their Accounts from 1, the same as the installed
    app's, and the key's name is only that number. Left alone, a test that
    deleted its Account 1 deleted the real Account 1's key from Windows
    Credential Manager, so the person running the suite (or pushing, which runs
    it) found their OpenRouter key gone the next time they opened BlindPilot.
    """
    # Those tests exercise the store itself against stand-in backends.
    if request.module.__name__ == "test_chat_credentials":
        yield
        return
    try:
        from accessible_ai.storage.credentials import CredentialStore
    except Exception:
        yield
        return
    keys: dict[int, str] = {}
    monkeypatch.setattr(
        CredentialStore, "get_api_key", lambda _self, account_id: keys.get(account_id, "")
    )
    monkeypatch.setattr(
        CredentialStore,
        "set_api_key",
        lambda _self, account_id, api_key: keys.__setitem__(account_id, api_key),
    )
    monkeypatch.setattr(
        CredentialStore, "delete_api_key", lambda _self, account_id: keys.pop(account_id, None)
    )
    yield


@pytest.fixture(autouse=True)
def the_account_choice_stays_out_of_the_real_settings(request, monkeypatch):
    """Point the Codex backend's Account choice at a throwaway settings folder.

    Every Codex turn reads which Account the backend is set to use, out of the
    same config.json the window keeps its own preferences in. Left alone that is
    the installed application's file: somebody who has chosen a plan Account
    would find the whole suite's Codex tests running turns on it, and a test
    that chose one would write over the choice they made. The folder is handed
    to a test that names this fixture, which is how one chooses an Account.
    """
    # The directory-migration tests exercise blindpilot_config_dir itself:
    # replacing it would leave them testing this lambda instead of the app.
    if request.module.__name__ == "test_macos_directory_migration":
        yield None
        return
    try:
        import agent_backends
    except Exception:
        yield None
        return
    settings = Path(tempfile.mkdtemp(prefix="blindpilot-test-settings-"))
    monkeypatch.setattr(agent_backends, "blindpilot_config_dir", lambda: settings)
    # The window imported that name at import time, so patching the module it
    # came from leaves the window's own `_config_path()` pointing at the real
    # settings file. Patch the window's copy too, but only when it is already
    # loaded: importing it here would pull in wx for tests that do not use it.
    window = sys.modules.get("blindpilot_app")
    if window is not None:
        monkeypatch.setattr(window, "blindpilot_config_dir", lambda: settings)
    try:
        yield settings
    finally:
        shutil.rmtree(settings, ignore_errors=True)


def _forget_every_held_process() -> None:
    """Stop everything the pool is holding and start it again from nothing.

    Replacing the singleton rather than only draining it, because a pool
    carries more than its processes: `on_reap` is a callback the window
    installs, and `drop_all` leaves it in place.

    A window a test closed empties the pool from a thread of its own, up to
    three seconds later, and would empty the next test's pool instead.
    """
    for thread in threading.enumerate():
        if thread.name == "backend-shutdown":
            thread.join(10)
    running = backend_pool._pool
    if running is not None:
        running.drop_all()
    backend_pool._pool = None


@pytest.fixture(autouse=True)
def no_backend_process_outlives_its_test():
    """Empty the shared pool around every test.

    Backends hold their process across turns now, so a test that drives a
    worker leaves its stand-in in a process-wide registry. The next test to
    ask for that backend would be handed the previous test's fake instead of
    starting its own - and with `pytest-randomly` shuffling the order, which
    test that is changes run to run.
    """
    _forget_every_held_process()
    try:
        yield
    finally:
        _forget_every_held_process()


def _settle_announcements() -> None:
    """Leave nothing queued for whatever runs next.

    The screen-reader queue is drained by a daemon thread that reads the
    process-wide speaker, so a line an earlier test queued was delivered while
    the next test had its own `_make_speaker` patched in — and that test counted
    a speaker build it never asked for. Draining at the test boundary gives the
    queue the test's lifetime instead of the process's.
    """
    window = sys.modules.get("blindpilot_app")
    if window is None:
        return
    worker = window._ANNOUNCEMENT_WORKER
    if worker is not None and worker.is_alive():
        # A line already dequeued is mid-delivery; wait for it rather than
        # clearing the queue underneath it.
        window._ANNOUNCEMENT_QUEUE.join()
    while True:
        try:
            window._ANNOUNCEMENT_QUEUE.get_nowait()
        except queue.Empty:
            break
        window._ANNOUNCEMENT_QUEUE.task_done()
    window._SPEAKER = None
    window._SPEAKER_INITIALIZED = False
    window._speaker_retry_after = 0.0


@pytest.fixture(autouse=True)
def no_announcement_outlives_its_test():
    _settle_announcements()
    yield
    _settle_announcements()


@pytest.fixture(autouse=True)
def no_window_timer_or_sound_outlives_its_test(monkeypatch):
    """Stop what a test window leaves running when it is destroyed unclosed.

    Its working sound kept starting players, and its dictation read-back spoke
    the old prompt into whichever test next let the event loop run.
    """
    import earcons

    players = []
    start = earcons.Earcons._start_periodic

    def start_periodic(self, every_seconds):
        players.append(self)
        start(self, every_seconds)

    monkeypatch.setattr(earcons.Earcons, "_start_periodic", start_periodic)
    # Looked up before the test, which may put stand-ins in their place.
    # Some files load the app on a stand-in wx, which has no windows to clean.
    window = sys.modules.get("blindpilot_app")
    if window is not None and not isinstance(getattr(window.wx, "__file__", None), str):
        window = None
    if window is not None:
        frame_class = window.MainFrame
        get_app, top_windows = window.wx.GetApp, window.wx.GetTopLevelWindows
    yield
    for player in players:
        player.stop_progress()
    if window is None or not get_app():
        return
    for top in top_windows():
        if isinstance(top, frame_class):
            for panel in top._session_panels():
                if panel._dictation_timer is not None:
                    panel._dictation_timer.Stop()
                    panel._dictation_timer = None


@pytest.fixture
def tmp_path() -> Path:
    """Use ordinary workspace ACLs instead of pytest's restrictive Windows ACL."""
    root = Path.cwd() / ".test-tmp"
    temporary = root / uuid.uuid4().hex
    # parents=True so a worker that removed the shared root - the cleanup
    # below used to, and it raced another worker creating its own child -
    # recreates it instead of failing with FileNotFoundError.
    temporary.mkdir(parents=True, exist_ok=True)
    try:
        yield temporary
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


@pytest.fixture(scope="session")
def wx_app():
    """One `wx.App` for the whole run, or a skip.

    A wx.App is a process-wide singleton and only one may exist: making a
    second replaces the first, and collecting that second one leaves the
    process with no current app at all. A per-module fixture re-made the app
    each time one was collected, so a test elsewhere that made and dropped its
    own app took the current one with it -- which is how four unrelated tests
    in test_preferences_dialog went red on the Linux runner, where wxGTK
    answers a dialog built without a current app with ``PyNoAppError``, while
    wxMSW often carries on. One app for the session cannot be replaced under
    itself, and every fixture and helper that wants an app asks ``GetApp``
    first, so nothing else makes a second one. The import is inside the try
    because a machine without wxPython has to skip for the same reason as a
    machine without a display, not fail at collection.
    """
    try:
        import wx

        application = wx.GetApp() or wx.App(False)
    except Exception as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display for wxPython: {exc}")
    yield application
    # `Destroy` only queues a top-level window for deletion; the queue is
    # emptied when the event loop next idles, which a test run never lets it
    # do. Left queued at exit, wxMSW tears the app down around windows that
    # still exist and prints "UnregisterClass failed ... Class still has open
    # windows". Closing what is left and letting a main loop idle once --
    # it quits itself as soon as it starts -- frees them.
    for window in wx.GetTopLevelWindows():
        window.Destroy()
    wx.CallAfter(application.ExitMainLoop)
    application.MainLoop()


@pytest.fixture(autouse=True)
def no_window_starts_the_real_freebuff(monkeypatch):
    """Choosing FreeBuff in a window starts its terminal ahead of the first message.

    Where FreeBuff is installed that was the real one, signed in, and it ran on
    until the test process ended.
    """
    window = sys.modules.get("blindpilot_app")
    if window is not None:
        monkeypatch.setattr(window, "prewarm_freebuff", lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def freebuff_console_watchers_end_with_their_test():
    """The watcher outlives its terminal by five seconds, and so its test.

    In the tests after it, it read a stand-in clock dry and called stand-ins
    that fail when used.
    """
    yield
    left = [thread for thread in threading.enumerate() if thread.name == "freebuff-console"]
    if left:
        backends = sys.modules["agent_backends"]
        grace = backends._CONSOLE_GRACE_SECONDS
        backends._CONSOLE_GRACE_SECONDS = -1.0
        try:
            for thread in left:
                thread.join(2)
        finally:
            backends._CONSOLE_GRACE_SECONDS = grace
        assert not any(thread.is_alive() for thread in left), "a terminal's end was never signalled"


@pytest.fixture(autouse=True)
def windows_are_freed_by_the_test_that_made_them(monkeypatch):
    """Let wx delete closed windows, and run late callbacks, before the next test.

    `Destroy` only queues a window. Left alone, dozens pile up until some later
    test yields, and freeing them took over two seconds inside that test's own
    time limit. A callback left over was heard by that test too. This names
    `monkeypatch` so the test's own stand-ins are still in place meanwhile.
    """
    yield
    # Not `wx` itself: some tests put a stand-in there.
    core = sys.modules.get("wx._core")
    application = core.GetApp() if core is not None else None
    if application:
        application.Yield()


@pytest.fixture
def frame(wx_app):
    """A bare top-level window, destroyed however the test ends."""
    import wx

    import blindpilot_app as app

    window = wx.Frame(None)
    window._menu_item = lambda *args, **kwargs: app.MainFrame._menu_item(window, *args, **kwargs)
    try:
        yield window
    finally:
        window.Destroy()


@pytest.fixture(autouse=True)
def no_personal_antigravity_history(monkeypatch):
    monkeypatch.setattr("google_worker.read_antigravity_history", lambda *args: ([], []))
