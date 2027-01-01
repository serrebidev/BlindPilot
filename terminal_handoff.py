# SPDX-License-Identifier: MIT
"""Open an agent in a terminal of its own, on the conversation a tab holds.

Some commands exist only in an agent's own terminal: they draw a screen there,
or change how that terminal looks. BlindPilot lists them with everything else,
and offers to open the conversation where they work.
"""

from __future__ import annotations

import platform
import re
import shlex
import shutil
import subprocess
from typing import Optional

from agent_backends import (
    BACKEND_ANTIGRAVITY,
    BACKEND_CLAUDE,
    BACKEND_CODEX,
    BACKEND_COMMANDCODE,
    BACKEND_COPILOT,
    BACKEND_FREEBUFF,
    BACKEND_GEMINI,
    BACKEND_HERMES,
    BACKEND_MUSE,
    BACKEND_MUSEAI,
    BACKEND_OPENCODE,
    find_backend_cli,
    subprocess_env,
)
from localization import tr

TAG = "[terminal]"


def _rows(text: str) -> list[tuple[str, str]]:
    rows = []
    for line in text.strip().splitlines():
        name, _bar, about = line.strip().partition("|")
        rows.append((f"/{name}", f"{about} {TAG}"))
    return rows


# What each agent's own terminal offers beyond what BlindPilot does itself and
# what the agent runs from a message. Collected from the "/" lists of Claude
# Code 2.1.358, Codex 0.180.0 and Muse Code 1.5.5.
TERMINAL_COMMANDS: dict[str, list[tuple[str, str]]] = {
    BACKEND_CLAUDE: _rows(
        """
        access|View the verification programs your account is in
        artifacts|Browse your published and shared artifacts
        autofix-pr|Watch the current pull request and fix its problems
        background|Send this session to the background
        bug|Report a Claude Code bug or share your session with Anthropic
        cd|Move this session to another folder
        changelog|Read Claude Code's release notes
        chrome|Claude in Chrome settings
        desktop|Continue this session in Claude Desktop
        design|Make a new Design artifact from a brief
        feedback|Send feedback to Anthropic
        hooks|View the hooks set up for tool events
        ide|Manage IDE integrations
        install-github-app|Set up Claude on GitHub for a repository
        install-slack-app|Install the Claude Slack app
        letter|Open your letter from the Claude Code team
        logout|Sign out of your Anthropic account
        mobile|Get the Claude mobile app
        passes|Share a free week of Claude Code
        plugin|Manage Claude Code plugins
        powerup|Learn Claude Code in short lessons
        privacy-settings|View and change your privacy settings
        radio|Listen to Claude FM
        rate-limit-options|Manage usage limits and upgrade options
        remote-env|Choose the default environment for cloud agents
        restart|Restart Claude Code and keep this session
        sandbox|Turn the sandbox on or off
        send-to-project|Send this session's work to a Claude Project
        ship|Open a pull request, review it and watch it
        slides|Make a new Slides deck from a brief
        statusline|Set up the terminal's status line
        steward|Watch your open pull request and fix what comes up
        stickers|Check Claude Code sticker availability
        subtask|Send a subagent off with this conversation's context
        teleport|Resume a cloud session here
        terminal-setup|Set up Shift+Enter for new lines in the terminal
        theme|Change the terminal's theme
        tui|Choose how the terminal screen is drawn
        upgrade|Upgrade your Claude plan
        web-setup|Set up cloud sessions with your GitHub account
        whiteboard|Make a new Whiteboard from a brief
        workflows|Browse running and finished workflows
        """
    ),
    BACKEND_CODEX: _rows(
        """
        agents|Open the agent command center
        daemon|Manage Codex's background server
        daybreak|Learn about broader access for cybersecurity work
        ide|Include the selection and open files from your IDE
        persistent|Turn persistent mode on
        pets|Choose or hide the terminal pet
        raw|Make terminal text easier to select and copy
        rc|Manage remote control of the background server
        statusline|Choose what the terminal's status line shows
        subagents|Switch between this session's subagents
        theme|Choose a syntax highlighting theme
        title|Choose what the terminal's title shows
        tui|Choose the terminal mode for the next start
        vim|Turn Vim keys on or off in the terminal
        worktree|Start or continue a conversation in a new worktree
        """
    ),
    BACKEND_MUSE: _rows(
        """
        cron|List or delete scheduled jobs
        feedback|Send feedback to the Muse Code team
        goal|Start or manage continuous work toward a goal
        hud|Choose what the terminal's status bar shows
        logout|Sign out of Muse Code
        loop|Schedule a prompt that repeats
        onboarding|Read the welcome and key tips again
        questions|Answer waiting questions
        rules|Show which instruction files govern this session
        subagents|View running and past subagents
        tasks|View and manage background tasks and terminals
        theme|Choose the terminal's color theme
        upgrade|Show your subscription plan
        vim|Turn Vim keys on or off in the terminal
        workflows|Browse workflow runs
        """
    ),
}

# How each agent's own command line reopens a conversation by its id.
_RESUME = {
    BACKEND_ANTIGRAVITY: "--conversation",
    BACKEND_CLAUDE: "--resume",
    BACKEND_CODEX: "resume",
    BACKEND_COMMANDCODE: "--resume",
    BACKEND_COPILOT: "--session-id",
    BACKEND_FREEBUFF: "--continue",
    BACKEND_GEMINI: "--resume",
    BACKEND_HERMES: "--resume",
    BACKEND_MUSE: "resume",
    BACKEND_OPENCODE: "--session",
}
# A conversation id goes on a command line, so nothing a shell would read.
_SAFE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def agent_program(backend: str) -> list[str]:
    """The agent's own program. Blocking: finding it can start a login shell."""
    if backend == BACKEND_MUSE:
        import muse_backend

        return list(muse_backend.muse_command() or ())
    if backend == BACKEND_CLAUDE:
        import claude_session

        found = claude_session._find_claude()
    else:
        found = find_backend_cli(backend)
    return [found] if found else []


def agent_command(
    backend: str, command: list[str], session_id: Optional[str]
) -> tuple[list[str], bool]:
    """The command line for the agent, and whether it reopens the conversation."""
    if backend == BACKEND_MUSEAI:
        return [*command, "tui"], False
    flag = _RESUME.get(backend)
    if flag and session_id and _SAFE_ID.fullmatch(session_id):
        return [*command, flag, session_id], True
    return list(command), False


def open_terminal(args: list[str], cwd: str = "") -> None:
    """Run a command in a terminal window. Raises OSError if none could open."""
    where: dict = {"cwd": cwd, "env": subprocess_env(args[0])} if cwd else {}
    system = platform.system()
    if system == "Windows":
        # start opens a console window of its own; the empty title argument is
        # what keeps a quoted path from being read as one.
        subprocess.Popen(["cmd", "/c", "start", "", *args], close_fds=True, **where)
        return
    command = shlex.join(args)
    if system == "Darwin":
        # Terminal opens in the home folder whatever folder it was asked from.
        line = f"cd {shlex.quote(cwd)} && {command}" if cwd else command
        quoted = line.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Terminal" to do script "{quoted}"'
        subprocess.Popen(["osascript", "-e", script], close_fds=True)
        return
    # xterm is last: a screen reader cannot read it.
    for terminal, *how in (
        ("x-terminal-emulator", "-e", *args),
        ("gnome-terminal", "--", *args),
        ("ptyxis", "--", *args),
        ("mate-terminal", "-e", command),
        ("xfce4-terminal", "-e", command),
        ("konsole", "-e", *args),
        ("xterm", "-e", *args),
    ):
        if shutil.which(terminal):
            subprocess.Popen([terminal, *how], close_fds=True, **where)
            return
    raise OSError(tr("no terminal emulator found"))
