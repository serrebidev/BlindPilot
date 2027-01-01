"""Opt-in Claude Remote Control servers for folders selected on this computer."""

from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

import wx

from localization import tr

import agent_backends
import claude_session
import owned_process
import process_utils

_KEY = "project_launcher_folders"
_TITLE = "Project Launcher"


@dataclass
class _Project:
    folder: Path
    remember: bool
    stop: threading.Event = field(default_factory=threading.Event)
    status: str = "Starting"


def _run(project: _Project, report) -> None:
    """One worker owns the process from creation through shutdown."""
    folder = project.folder
    try:
        binary = claude_session._find_claude()
        if not binary:
            report(tr("Stopped. Install Claude Code first."))
            return
        if not folder.is_dir() or not folder.resolve().name:
            report(tr("Stopped. The project folder is unavailable."))
            return
        # The Windows executable can be an npm .cmd shim. Only the display
        # name goes through its command line, never a user-supplied path.
        name = re.sub(r"[^\w .-]", "_", folder.name)[:80]
        env = agent_backends.subprocess_env(binary)
        if project.stop.is_set():
            return
        proc = owned_process.owned_popen(
            [
                binary,
                "remote-control",
                "--spawn",
                "same-dir",
                "--permission-mode",
                "default",
                "--name",
                f"BlindPilot {name}",
            ],
            cwd=str(folder),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **process_utils.own_group_kwargs(),
            **process_utils.no_window_kwargs(),
        )
        try:
            if not project.stop.is_set() and proc.poll() is None:
                report(tr("Running. Check Code in the Claude app for the connection."))
            while proc.poll() is None:
                if project.stop.wait(0.25):
                    return
            report(
                tr(
                    "Stopped. Check your Claude subscription and sign-in. Run claude in the project once to review folder trust."
                )
            )
        finally:
            process_utils.end_process_group(proc)
    except (OSError, ValueError) as exc:
        report(tr("Stopped. Could not launch Claude Code. {exc}", exc=exc))


def _start(frame, project: _Project) -> None:
    import blindpilot_app

    frame._project_launchers[project.folder] = project

    def update(status: str) -> None:
        if not project.stop.is_set() and frame and not frame.IsBeingDeleted():
            project.status = status
            frame._announce_setting(
                tr("Project Launcher, {name}. {status}", name=project.folder.name, status=status)
            )

    def report(status: str) -> None:
        if not project.stop.is_set():
            blindpilot_app._call_after_alive(update, status)

    threading.Thread(target=_run, args=(project, report), name="project-launcher").start()


def startup(frame, cfg: dict) -> None:
    frame._project_launchers = {}
    saved = cfg.get(_KEY)
    if not isinstance(saved, list):
        return
    for value in saved:
        if not isinstance(value, str) or "\x00" in value:
            continue
        folder = Path(value)
        if (
            folder.is_absolute()
            and folder.name
            and ".." not in folder.parts
            and folder not in frame._project_launchers
        ):
            _start(frame, _Project(folder, True))


def shutdown(frame) -> None:
    for project in getattr(frame, "_project_launchers", {}).values():
        project.stop.set()


def show_settings(frame) -> None:
    import blindpilot_app

    projects = list(frame._project_launchers.values())
    choices = [tr("Add a folder for this run"), tr("Add a folder whenever BlindPilot starts")]
    for project in projects:
        status = tr(project.status)
        choices.append(
            tr("Stop and forget {folder}. {status}", folder=project.folder, status=status)
            if project.remember
            else tr("Stop {folder}. {status}", folder=project.folder, status=status)
        )
    with wx.SingleChoiceDialog(
        frame,
        tr(
            "Launch projects from Code in the Claude app or claude.ai/code. "
            "Keep BlindPilot open. Only add trusted folders."
        ),
        _TITLE,
        choices,
    ) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return
        index = dialog.GetSelection()
    saved = [str(p.folder) for p in projects if p.remember]
    if index >= 2:
        project = projects[index - 2]
        project.stop.set()
        if project.remember:
            saved.remove(str(project.folder))
            if not blindpilot_app._save_config({_KEY: saved}):
                project.status = tr("Stopping. Still set to start next time.")
                frame._announce_setting(
                    tr("Could not forget the folder. It will restart next time.")
                )
                return
        del frame._project_launchers[project.folder]
        frame._announce_setting(
            tr("Stopping Project Launcher for {name}.", name=project.folder.name)
        )
        return
    with wx.DirDialog(
        frame, tr("Choose a trusted project folder"), style=wx.DD_DIR_MUST_EXIST
    ) as dlg:
        if dlg.ShowModal() != wx.ID_OK:
            return
        folder = Path(dlg.GetPath())
    if not folder.is_absolute() or not folder.name:
        frame._announce_setting(tr("Choose a project folder inside a drive."))
        return
    if folder in frame._project_launchers:
        frame._announce_setting(
            tr("This folder is already listed. Stop it before adding it again.")
        )
        return
    when = tr("now and whenever BlindPilot starts") if index == 1 else tr("until BlindPilot closes")
    if (
        wx.MessageBox(
            tr(
                "Enable Claude Remote Control for {folder} {when}? Anyone signed in to your Claude account can start sessions on this computer, run commands and approve changes. The folder is a starting location, not a sandbox. Conversations are copied to claude.ai and stay there after you stop.",
                folder=folder,
                when=when,
            ),
            _TITLE,
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            frame,
        )
        != wx.YES
    ):
        return
    if index == 1 and not blindpilot_app._save_config({_KEY: [*saved, str(folder)]}):
        frame._announce_setting(tr("Could not save the folder. Project Launcher did not start."))
        return
    _start(frame, _Project(folder, index == 1))
