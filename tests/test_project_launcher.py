"""Remote launching needs opt-in, explicit folder scope and reliable shutdown."""

from contextlib import nullcontext
from types import SimpleNamespace

import blindpilot_app as app
import project_launcher as launcher
from blocking_contract import gui_thread_may_not_block


def test_only_saved_absolute_folders_start_and_queued_updates_die_on_close(
    frame, tmp_path, monkeypatch
):
    workers = []
    queue = []
    spoken = []
    frame._announce_setting = spoken.append
    monkeypatch.setattr(
        launcher.threading,
        "Thread",
        lambda **kwargs: SimpleNamespace(start=lambda: workers.append(kwargs)),
    )
    monkeypatch.setattr(app, "_call_after_alive", lambda fn, *args: queue.append((fn, args)))
    with gui_thread_may_not_block():
        launcher.startup(frame, {})
        assert not workers
        saved = [
            None,
            42,
            "relative",
            tmp_path.anchor,
            str(tmp_path / ".."),
            str(tmp_path),
            str(tmp_path),
        ]
        launcher.startup(frame, {launcher._KEY: saved})
    assert len(workers) == 1
    project, report = workers[0]["args"]
    assert project.folder == tmp_path
    assert project.remember
    report("Running")
    assert not spoken
    with gui_thread_may_not_block():
        launcher.shutdown(frame)
    assert project.stop.is_set()
    for fn, args in queue:
        fn(*args)
    assert not spoken


def test_remote_process_belongs_to_the_folder_and_stops_as_a_group(tmp_path, monkeypatch):
    folder = tmp_path / "my project & echo %USER%"
    folder.mkdir()
    project = launcher._Project(folder, False)
    started = []
    stopped = []
    proc = SimpleNamespace(poll=lambda: None)

    def spawn(command, **kwargs):
        started.append((command, kwargs))
        return proc

    monkeypatch.setattr(launcher.claude_session, "_find_claude", lambda: "claude")
    monkeypatch.setattr(launcher.agent_backends, "subprocess_env", lambda _binary: {})
    monkeypatch.setattr(launcher.owned_process, "owned_popen", spawn)
    monkeypatch.setattr(launcher.process_utils, "end_process_group", stopped.append)
    launcher._run(project, lambda _message: project.stop.set())
    assert stopped == [proc]
    command, kwargs = started[0]
    assert kwargs["cwd"] == str(folder)
    assert command == [
        "claude",
        "remote-control",
        "--spawn",
        "same-dir",
        "--permission-mode",
        "default",
        "--name",
        "BlindPilot my project _ echo _USER_",
    ]


def test_shutdown_during_lookup_cannot_start_a_new_process(tmp_path, monkeypatch):
    project = launcher._Project(tmp_path, False)

    def lookup():
        project.stop.set()
        return "claude"

    monkeypatch.setattr(launcher.claude_session, "_find_claude", lookup)
    monkeypatch.setattr(launcher.agent_backends, "subprocess_env", lambda _binary: {})

    def unexpected_launch(*_args, **_kwargs):
        raise AssertionError("Started a remote process after shutdown")

    monkeypatch.setattr(launcher.owned_process, "owned_popen", unexpected_launch)
    launcher._run(project, lambda _message: None)


def test_stop_takes_effect_even_if_the_saved_folder_cannot_be_forgotten(
    frame, tmp_path, monkeypatch
):
    project = launcher._Project(tmp_path, True)
    frame._project_launchers = {tmp_path: project}
    spoken = []
    frame._announce_setting = spoken.append
    monkeypatch.setattr(app, "_save_config", lambda cfg: False)
    choice = SimpleNamespace(ShowModal=lambda: app.wx.ID_OK, GetSelection=lambda: 2)
    monkeypatch.setattr(app.wx, "SingleChoiceDialog", lambda *a: nullcontext(choice))
    launcher.show_settings(frame)
    assert project.stop.is_set()
    assert tmp_path in frame._project_launchers
    assert "restart next time" in spoken[-1]


def test_add_needs_consent_and_stop_removes_only_the_selected_folder(frame, tmp_path, monkeypatch):
    launcher.startup(frame, {})
    changes = []
    frame._announce_setting = lambda _message: None
    monkeypatch.setattr(app, "_save_config", lambda cfg: changes.append(cfg) is None)
    choice = SimpleNamespace(ShowModal=lambda: app.wx.ID_OK, GetSelection=lambda: 1)
    folder = SimpleNamespace(ShowModal=lambda: app.wx.ID_OK, GetPath=lambda: str(tmp_path))
    monkeypatch.setattr(app.wx, "SingleChoiceDialog", lambda *a: nullcontext(choice))
    monkeypatch.setattr(app.wx, "DirDialog", lambda *a, **k: nullcontext(folder))
    monkeypatch.setattr(
        launcher, "_start", lambda owner, p: owner._project_launchers.update({p.folder: p})
    )

    def deny(_message, _title, style, _parent):
        assert style & app.wx.NO_DEFAULT
        return app.wx.NO

    monkeypatch.setattr(app.wx, "MessageBox", deny)
    launcher.show_settings(frame)
    assert not changes and not frame._project_launchers
    monkeypatch.setattr(app.wx, "MessageBox", lambda *args: app.wx.YES)
    launcher.show_settings(frame)
    assert changes == [{launcher._KEY: [str(tmp_path)]}]
    project = frame._project_launchers[tmp_path]
    other = launcher._Project(tmp_path / "another", False)
    launcher._start(frame, other)
    choice.GetSelection = lambda: 2
    launcher.show_settings(frame)
    assert project.stop.is_set() and not other.stop.is_set()
    assert changes[-1] == {launcher._KEY: []}
    assert list(frame._project_launchers) == [other.folder]
