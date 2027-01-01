"""What Claude Code reports about a turn besides its answer, put into words.

Retries, a changed model or permission mode, a saved memory, connected tools
it cannot use, what fills the context, and the summary a compaction leaves.
Pure text, no wx. What is worth saying, and how often, follows The Chat Place
(TheIdeaPlace/AIChat, MIT). The events are as Claude Code 2.1.358 sends them.
"""

from __future__ import annotations

import re
import threading
from pathlib import PurePosixPath

from localization import tr


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


# ----- retries -----


def retry_reason(event: dict) -> str:
    """Why a request is being sent again; also what a retry is said once for."""
    error, status = event.get("error"), _count(event.get("error_status"))
    if error == "overloaded" or status == 529:
        return tr("the service is overloaded")
    if error == "rate_limit" or status == 429:
        return tr("the service is busy")
    if error == "authentication_failed" or status == 401:
        return tr("signing in failed")
    if status:
        return tr("the service had a problem, error {status}", status=status)
    return tr("the service could not be reached")


def retry_status(event: dict) -> str:
    """For Turn Status, which is read later than the wait it would name."""
    return tr(
        "Claude is retrying: {reason}. Attempt {attempt} of {most}.",
        reason=retry_reason(event),
        attempt=_count(event.get("attempt")),
        most=_count(event.get("max_retries")),
    )


def retry_line(event: dict) -> str:
    seconds = round(_count(event.get("retry_delay_ms")) / 1000)
    if seconds < 2:
        return retry_status(event)
    fields = {
        "reason": retry_reason(event),
        "attempt": _count(event.get("attempt")),
        "most": _count(event.get("max_retries")),
    }
    if seconds < 120:
        return tr(
            "Claude is retrying: {reason}. Attempt {attempt} of {most}, next in {seconds} seconds.",
            seconds=seconds,
            **fields,
        )
    return tr(
        "Claude is retrying: {reason}. Attempt {attempt} of {most}, next in {minutes} minutes.",
        minutes=round(seconds / 60),
        **fields,
    )


# ----- model, permission mode and memory -----


def model_name(model: str) -> str:
    """'claude-opus-5-5-20270101' as 'Opus 5.5'; a name of another shape as it came."""
    found = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", model)
    if not found:
        return model
    family, major, minor = found.groups()
    return f"{family.capitalize()} {major}" + (f".{minor}" if minor else "")


def fallback_line(event: dict) -> str:
    new = model_name(str(event.get("fallback_model") or ""))
    old = model_name(str(event.get("original_model") or ""))
    trigger = event.get("trigger")
    if not new or not old:
        return ""
    if trigger == "overloaded":
        return tr("Claude switched to {new} because {old} was overloaded.", new=new, old=old)
    if trigger == "server_error":
        return tr("Claude switched to {new} because {old} had a server error.", new=new, old=old)
    if trigger in ("model_not_found", "permission_denied"):
        return tr(
            "Claude switched to {new} because {old} is not available to you.", new=new, old=old
        )
    return tr("Claude switched to {new} because {old} could not be used.", new=new, old=old)


def mode_line(mode: str) -> str:
    return {
        "default": tr("Claude switched to the default permission mode."),
        "acceptEdits": tr("Claude switched to accept edits mode."),
        "plan": tr("Claude switched to plan mode."),
        "auto": tr("Claude switched to auto mode."),
        "dontAsk": tr("Claude switched to don't ask mode."),
        "bypassPermissions": tr("Claude switched to bypass permissions mode."),
    }.get(mode, "")


def memory_line(event: dict) -> str:
    paths = event.get("written_paths")
    names = [
        PurePosixPath(path.replace("\\", "/")).stem.replace("-", " ").replace("_", " ").strip()
        for path in (paths if isinstance(paths, list) else [])
        if isinstance(path, str)
    ]
    shown = ", ".join(name for name in names if name)
    return tr("Claude saved to memory: {names}.", names=shown) if shown else ""


# ----- connected tools -----

# (server, status) already said since BlindPilot started, in any tab.
_servers_said: set[tuple[str, str]] = set()
_servers_lock = threading.Lock()


def server_line(servers: object) -> str:
    """The connected tools Claude cannot use, each named once per problem."""
    new: dict[str, list[str]] = {"needs-auth": [], "failed": []}
    with _servers_lock:
        for server in servers if isinstance(servers, list) else []:
            if not isinstance(server, dict):
                continue
            name, status = str(server.get("name") or ""), str(server.get("status") or "")
            if name and status in new and (name, status) not in _servers_said:
                _servers_said.add((name, status))
                # "claude.ai Gmail" and "plugin:tools:github" by their own names.
                new[status].append(name.removeprefix("claude.ai ").rsplit(":", 1)[-1])
    lines = []
    if new["needs-auth"]:
        names = ", ".join(new["needs-auth"])
        lines.append(tr("Claude cannot use {names} until you sign in.", names=names))
    if new["failed"]:
        lines.append(tr("Claude could not connect to {names}.", names=", ".join(new["failed"])))
    if lines:
        lines.append(tr("See Utilities, Claude Code Tools, Claude MCP Servers."))
    return " ".join(lines)


# ----- context -----


def context_lines(usage: object) -> list[str]:
    """What fills the context, from Claude Code's `get_context_usage` answer."""
    categories = usage.get("categories") if isinstance(usage, dict) else None
    known = {
        "system_prompt": tr("System prompt"),
        "system_tools": tr("System tools"),
        "mcp_tools": tr("MCP tools"),
        "custom_agents": tr("Custom agents"),
        "memory_files": tr("Memory files"),
        "skills": tr("Skills"),
        "messages": tr("Messages"),
        "autocompact_buffer": tr("Autocompact buffer"),
        "free_space": tr("Free space"),
    }
    lines = []
    for row in categories if isinstance(categories, list) else []:
        if not isinstance(row, dict) or _count(row.get("tokens")) <= 0:
            continue
        name = str(row.get("name") or "").removesuffix(" (deferred)")
        name = known.get(str(row.get("id") or "").removesuffix("_deferred"), name)
        count = f"{row['tokens']:,}"
        if row.get("isDeferred"):
            line = tr("{name}: {count} tokens, loaded when needed", name=name, count=count)
        elif row.get("kind") == "buffer":
            line = tr("{name}: {count} tokens, kept free for compacting", name=name, count=count)
        else:
            line = tr("{name}: {count} tokens", name=name, count=count)
        lines.append(line)
    return ["", tr("What fills the context:"), *lines] if lines else []


# ----- compaction -----

_SUMMARY_START = "This session is being continued from a previous conversation"
# What follows the summary is addressed to the model.
_SUMMARY_END = re.compile(
    r"\n\s*(?:If you need specific details from before compaction"
    r"|(?:Please )?[Cc]ontinue the conversation from where"
    r"|The messages after this summary are)"
)


def compact_summary(event: dict) -> str:
    """The summary a compaction put in place of the conversation, or ""."""
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "\n".join(
            str(block.get("text") or "") for block in content if isinstance(block, dict)
        )
    if not isinstance(content, str) or not content.startswith(_SUMMARY_START):
        return ""
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", content, flags=re.DOTALL)
    return _SUMMARY_END.split(text.partition("Summary:")[2], maxsplit=1)[0].strip()
