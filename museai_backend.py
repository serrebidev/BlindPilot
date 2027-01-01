"""muse.ai backend for BlindPilot.

muse.ai is Meta's personal agent: it runs on its own cloud machine, with its
own connectors, memory and browser, and is not the same product as Muse Code
(the ``muse`` coding CLI this app also drives). BlindPilot talks to it through
``muse-cli`` (PyPI ``muse-cli``, installed with ``uv tool install muse-cli``),
which reaches the agent's gateway with the muse.ai sign-in cookies it keeps
in ``~/.config/muse-cli``.

BlindPilot opens the main chat by default; new conversations are side chats.
A turn is ``muse-cli send
--thread <id> --wait <seconds> <text>``, which prints one JSON object with
the agent's reply (checked with 0.3.35). The turn itself is in
``museai_worker``.

The agent runs somewhere else, so it cannot read files on this machine: the
working folder means nothing to it, and attachments are not passed.

CLI probes go through ``agent_backends._probe_backend`` and binary discovery
through ``agent_backends.find_backend_cli``, resolved at call time, so the
suite's "every backend" tests fence this adapter off the way they fence the
others.

SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import agent_backends
from agent_backends import BACKEND_MUSEAI
from process_utils import no_window_kwargs
from localization import tr


def museai_config_path() -> Path:
    return Path.home() / ".config" / "muse-cli" / "config.json"


def museai_cookies_path() -> Path:
    return Path.home() / ".config" / "muse-cli" / "cookies.txt"


_REFRESH_LOCK = threading.Lock()
_LAST_REFRESH_ATTEMPT = 0.0
_LAST_REFRESH_OK = False
_REFRESH_COOLDOWN_SECONDS = 60.0

_AUTH_ERROR_MARKERS = (
    "auth error",
    "cookies expired",
    "no cookies at",
    "cookies file",
    "-> 401",
    "http 401",
    "hatch_sess",
)


def is_museai_auth_error(code: Optional[int], output: str) -> bool:
    """Whether a failed muse-cli invocation looks like expired/missing cookies."""
    if not code:
        return False
    lowered = (output or "").lower()
    return any(marker in lowered for marker in _AUTH_ERROR_MARKERS)


def _chromium_devtools_port_files() -> list[tuple[str, Path]]:
    """(browser name, DevToolsActivePort path) for Chromium browsers that have one."""
    system = platform.system()
    if system == "Windows":
        local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        candidates = [
            (
                "Brave",
                local / "BraveSoftware" / "Brave-Browser" / "User Data" / "DevToolsActivePort",
            ),
            ("Chrome", local / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"),
            ("Edge", local / "Microsoft" / "Edge" / "User Data" / "DevToolsActivePort"),
            ("Chromium", local / "Chromium" / "User Data" / "DevToolsActivePort"),
        ]
    elif system == "Darwin":
        support = Path.home() / "Library" / "Application Support"
        candidates = [
            ("Brave", support / "BraveSoftware" / "Brave-Browser" / "DevToolsActivePort"),
            ("Chrome", support / "Google" / "Chrome" / "DevToolsActivePort"),
            ("Edge", support / "Microsoft Edge" / "DevToolsActivePort"),
            ("Chromium", support / "Chromium" / "DevToolsActivePort"),
        ]
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        candidates = [
            ("Brave", config / "BraveSoftware" / "Brave-Browser" / "DevToolsActivePort"),
            ("Chrome", config / "google-chrome" / "DevToolsActivePort"),
            ("Chromium", config / "chromium" / "DevToolsActivePort"),
            ("Edge", config / "microsoft-edge" / "DevToolsActivePort"),
        ]
    return [(name, path) for name, path in candidates if path.is_file()]


def _format_netscape_cookies(cookies: list[dict]) -> str:
    """Format CDP cookie dicts as a Netscape cookie file (matching muse-cli auth export)."""
    lines = ["# Netscape HTTP Cookie File"]
    for cookie in cookies:
        domain = str(cookie.get("domain") or "")
        name = str(cookie.get("name") or "")
        value = str(cookie.get("value") or "")
        if not domain or not name:
            continue
        expires = cookie.get("expires")
        try:
            expires_int = int(expires) if expires and float(expires) > 0 else 0
        except (TypeError, ValueError):
            expires_int = 0
        lines.append(
            "\t".join(
                [
                    domain,
                    "TRUE" if domain.startswith(".") else "FALSE",
                    str(cookie.get("path") or "/"),
                    "TRUE" if cookie.get("secure") else "FALSE",
                    str(expires_int),
                    name,
                    value,
                ]
            )
        )
    return "\n".join(lines) + "\n"


def _write_museai_cookies(cookies: list[dict]) -> Path:
    """Atomically write muse.ai cookies to muse-cli's cookies.txt."""
    dest = museai_cookies_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".refresh.tmp")
    content = _format_netscape_cookies(cookies)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(str(tmp), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if platform.system() != "Windows":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, dest)
    return dest


def _read_museai_cookies_cdp(portfile: Path, timeout: float = 15.0) -> list[dict]:
    """Read muse.ai cookies from a running Chromium browser via CDP DevToolsActivePort."""
    parts = portfile.read_text(encoding="utf-8").split()
    if len(parts) < 2:
        raise ValueError("DevToolsActivePort is incomplete")
    port, path = parts[0], parts[1]
    from websocket import create_connection  # type: ignore

    ws = create_connection(f"ws://127.0.0.1:{port}{path}", timeout=timeout)
    try:
        ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
        deadline = time.monotonic() + max(timeout, 5.0)
        while time.monotonic() < deadline:
            raw = ws.recv()
            if not raw:
                break
            msg = json.loads(raw)
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                cookies = (msg.get("result") or {}).get("cookies") or []
                return [
                    c
                    for c in cookies
                    if isinstance(c, dict) and str(c.get("domain") or "").lstrip(".") == "muse.ai"
                ]
        raise TimeoutError("Timed out waiting for browser cookies")
    finally:
        try:
            ws.close()
        except OSError:
            pass


def _restore_museai_cookies(previous: Optional[bytes]) -> None:
    dest = museai_cookies_path()
    try:
        if previous is None:
            dest.unlink(missing_ok=True)
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".restore.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(str(tmp), flags, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(previous)
        if platform.system() != "Windows":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, dest)
    except OSError:
        pass


def refresh_museai_cookies(
    binary: Optional[str] = None,
    cdp_timeout: float = 15.0,
) -> tuple[bool, str]:
    """Try to refresh muse-cli's cookies from Firefox or a running Chromium browser.

    On Firefox this is silent and needs no remote debugging. On Chromium
    (Chrome, Brave, Edge, Chromium) it connects through DevToolsActivePort if
    present; if the browser asks to allow remote debugging, the user must click
    Allow. Each exported session is verified with ``museai_auth_ok`` before
    being accepted, and the previous cookies.txt is restored if none work.
    Never raises; returns ``(ok, message)``.
    """
    dest = museai_cookies_path()
    try:
        previous: Optional[bytes] = dest.read_bytes() if dest.is_file() else None
    except OSError:
        previous = None

    last_error = ""
    cli = binary or agent_backends.find_backend_cli(BACKEND_MUSEAI)
    if cli:
        code, _text = agent_backends._probe_backend(
            cli, ["auth", "export", "--browser", "firefox"], 20
        )
        if code == 0:
            if museai_auth_ok():
                return True, tr("Refreshed muse.ai sign-in from Firefox.")
            last_error = tr("Firefox sign-in has expired.")

    portfiles = _chromium_devtools_port_files()
    for browser_name, portfile in portfiles:
        try:
            cookies = _read_museai_cookies_cdp(portfile, timeout=cdp_timeout)
        except Exception as exc:
            last_error = f"{browser_name}: {exc}"
            continue
        if any(c.get("name") == "hatch_sess" and c.get("value") for c in cookies):
            try:
                _write_museai_cookies(cookies)
            except OSError as exc:
                last_error = tr(
                    "{browser_name}: could not save cookies ({error})",
                    browser_name=browser_name,
                    error=exc,
                )
                continue
            if museai_auth_ok():
                return True, tr(
                    "Refreshed muse.ai sign-in from {browser_name}.", browser_name=browser_name
                )
            last_error = tr("{browser_name} sign-in has expired.", browser_name=browser_name)
            continue
        last_error = tr("{browser_name} is not signed in to muse.ai.", browser_name=browser_name)

    _restore_museai_cookies(previous)
    if last_error:
        return False, last_error
    return False, tr("No signed-in Firefox or debugging-enabled Chromium browser was found.")


def maybe_refresh_museai_cookies(
    binary: Optional[str] = None,
    min_interval: float = _REFRESH_COOLDOWN_SECONDS,
) -> tuple[bool, str]:
    """Run ``refresh_museai_cookies`` at most once per cooldown interval.

    Every muse-cli call fails at once when the sign-in runs out. The first one
    here refreshes it; the others wait for that and share its result, with no
    message of their own to show.
    """
    global _LAST_REFRESH_ATTEMPT, _LAST_REFRESH_OK
    with _REFRESH_LOCK:
        now = time.monotonic()
        if _LAST_REFRESH_ATTEMPT and (now - _LAST_REFRESH_ATTEMPT) < min_interval:
            return _LAST_REFRESH_OK, ""
        _LAST_REFRESH_OK, message = refresh_museai_cookies(binary=binary, cdp_timeout=15.0)
        _LAST_REFRESH_ATTEMPT = time.monotonic()
        return _LAST_REFRESH_OK, message


def _json_from(text: str) -> object:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return None


def museai_status(timeout: int = 20) -> Optional[dict]:
    """``muse-cli status`` as a dict, or None when it is missing or signed out."""
    binary = agent_backends.find_backend_cli(BACKEND_MUSEAI)
    if not binary:
        return None
    code, text = agent_backends._probe_backend(binary, ["status"], timeout)
    payload = _json_from(text) if code == 0 else None
    return payload if isinstance(payload, dict) else None


def museai_auth_ok(timeout: int = 20) -> bool:
    """Signed in means the gateway answered ``status`` with the agent's VM."""
    status = museai_status(timeout)
    return bool(status and status.get("vm_id"))


def museai_account_lines() -> list[str]:
    status = museai_status()
    if not status:
        return [tr("Signed in: no")]
    lines = [tr("Signed in: yes")]
    identity = status.get("identity")
    name = identity.get("name") if isinstance(identity, dict) else ""
    if name:
        lines.append(tr("Agent: {name}", name=name))
    if status.get("sessions") is not None:
        lines.append(tr("Chats: {sessions}", sessions=status["sessions"]))
    return lines


def _cli_json(args: list[str], timeout: int = 60) -> object:
    binary = agent_backends.find_backend_cli(BACKEND_MUSEAI)
    if not binary:
        return None
    code, text = agent_backends._probe_backend(binary, args, timeout)
    if code != 0:
        return None
    return json_in(text)


def json_in(text: str) -> object:
    """The first JSON value in a command's output, or None. What muse-cli says
    on its error stream follows the answer and is left out."""
    start = min((i for i in (text.find("["), text.find("{")) if i != -1), default=-1)
    if start == -1:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except ValueError:
        return None


def museai_chats() -> list[dict]:
    """The agent's main chat and side chats, as muse-cli lists them."""
    found = _cli_json(["threads"])
    chats = [c for c in found if isinstance(c, dict)] if isinstance(found, list) else []
    return [c for c in chats if c.get("session_id") and not c.get("archived")]


_MAIN_SESSION: Optional[str] = None


def museai_main_session_id() -> Optional[str]:
    """The main chat's id. It never changes for an account, so it is asked
    for once per run: every later switch to muse.ai skips a round trip."""
    global _MAIN_SESSION
    if _MAIN_SESSION is None:
        _MAIN_SESSION = next(
            (str(c["session_id"]) for c in museai_chats() if c.get("thread") is False), None
        )
    return _MAIN_SESSION


MUSEAI_VIEWS = {
    "approvals": "egress.approvals",
    "schedules": "tasks.list",
    "feed": "feed.list",
    "ideas": "api.idea-cards.list",
    "goals": "goals.list",
}


def museai_result(payload: object) -> dict:
    """Raw commands retain the gateway envelope; errors are not empty views."""
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise ValueError(tr("muse.ai could not be reached. Check your sign-in and try Refresh."))
    result = payload.get("result")
    if not isinstance(result, dict):
        raise ValueError(tr("muse.ai returned an unreadable response."))
    return result


def museai_pending(result: dict) -> list[dict]:
    pending = result.get("pending_approvals", result.get("pending"))
    return [a for a in _museai_records(pending) if a.get("approval_id")]


def _museai_records(value: object) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(tr("muse.ai returned an unreadable list."))
    return value


def museai_items(view: str) -> list[dict]:
    # shortcut: current gateway page only; add paging when older feed or idea pages are needed.
    result = museai_result(_cli_json(["raw", MUSEAI_VIEWS[view]]))
    if view == "approvals":
        recent = result.get("recent_approvals", result.get("recent")) or []
        return [dict(a, _pending=True) for a in museai_pending(result)] + [
            dict(a, _pending=False) for a in _museai_records(recent)
        ]
    if view == "schedules":
        return _museai_records(result.get("schedules"))
    if view == "goals":
        pending = [(goal, "") for goal in reversed(_museai_records(result.get("goals")))]
        goals, seen = [], set()
        while pending:
            goal, parent = pending.pop()
            goal_id = _museai_id(goal, "goal_id", "id")
            if goal_id in seen:
                continue
            seen.add(goal_id)
            goals.append(dict(goal, parent_title=parent))
            children = _museai_records(goal.get("subGoals", goal.get("sub_goals", [])) or [])
            pending.extend((child, str(goal.get("title") or "")) for child in reversed(children))
        return goals
    if view == "feed":
        return [
            dict(unit, date=day.get("local_date", ""), edition=edition.get("kind", ""))
            for day in _museai_records(result.get("days"))
            for edition in _museai_records(day.get("editions", []))
            for unit in _museai_records(edition.get("units", []))
        ]
    return [
        dict(card, section=section.get("title", ""))
        for section in _museai_records(result.get("sections"))
        for card in _museai_records(section.get("cards", section.get("ideas", [])))
    ]


def museai_item_title(view: str, item: dict) -> str:
    display = item.get("display") or {}
    if not isinstance(display, dict):
        raise ValueError(tr("muse.ai returned unreadable item details."))
    title = str(
        display.get("summary_title")
        or item.get("title")
        or item.get("display_name")
        or (tr("Heartbeat") if item.get("is_heartbeat") else tr("Untitled"))
    )
    if view == "approvals":
        # Decisions arrive as ids (allow_always, timed_out); a screen reader
        # would spell the underscore out.
        decision = tr(str(item.get("decision") or "Recent").replace("_", " ").capitalize())
        title = f"{tr('Pending') if item.get('_pending') else decision}: {title}"
    elif view == "schedules" and item.get("enabled") is False:
        title = tr("Disabled: {title}", title=title)
    elif view in ("goals", "suggestions") and item.get("status"):
        title = f"{item['status']}: {title}"
    if view == "goals" and item.get("parent_title"):
        title += tr(" (under {parent})", parent=item["parent_title"])
    return title


def _spoken_time(stamp: float) -> str:
    """Seconds since 1970 as this computer's own date and time, in words."""
    when = datetime.fromtimestamp(stamp).strftime("%A %B %d %Y, %I:%M %p")
    return when.replace(" 0", " ")


def museai_item_text(view: str, item: dict) -> str:
    lines = [museai_item_title(view, item)]
    if view == "approvals":
        display = item.get("display") or item
        question = display.get("permission_question") or {}
        payload = item.get("payload") or {}
        if not isinstance(question, dict) or not isinstance(payload, dict):
            raise ValueError(tr("muse.ai returned unreadable approval details."))
        network = payload.get("network_payload") or item
        rows = display.get("detail_rows", [])
        if (
            not isinstance(network, dict)
            or not isinstance(rows, list)
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise ValueError(tr("muse.ai returned unreadable approval details."))
        for key in (
            "purpose_summary",
            "scope_summary",
            "reason",
            "short_explanation",
            "rich_explanation",
        ):
            if display.get(key):
                lines.append(str(display[key]))
        if question.get("text"):
            lines.append(str(question["text"]))
        for row in rows:
            lines.append(f"{row.get('label', '')}: {row.get('value', '')}")
        for key in ("host", "port", "scheme", "method", "path"):
            if network.get(key):
                lines.append(f"{key.title()}: {network[key]}")
    elif view == "schedules":
        lines += [tr("Disabled") if item.get("enabled") is False else tr("Enabled")]
        for key, label in (("schedule_key", tr("Schedule")), ("timezone", tr("Timezone"))):
            if item.get(key):
                lines.append(f"{label}: {item[key]}")
        # Seconds since 1970, which is no use read aloud.
        stamp = item.get("next_run_at_utc")
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            try:
                lines.append(tr("Next run: {spoken_time}", spoken_time=_spoken_time(stamp)))
            except (OverflowError, OSError, ValueError):
                pass
        elif stamp:
            lines.append(tr("Next run: {stamp}", stamp=stamp))
    else:
        content = item.get("content") or {}
        for key in (
            "date",
            "edition",
            "section",
            "kicker",
            "summary",
            "body_md",
            "prerequisiteNotes",
            "buildStatus",
            "description",
            "status",
            "momentum",
            "result_summary",
            "error_text",
        ):
            if item.get(key):
                lines.append(str(item[key]))
        for key in ("title", "summary", "buildSummary"):
            if isinstance(content, dict) and content.get(key):
                lines.append(str(content[key]))
        for part in _museai_records(item.get("items") or []):
            if isinstance(part, dict) and isinstance(part.get("content"), dict):
                lines.extend(
                    str(value)
                    for value in part["content"].values()
                    if isinstance(value, str) and value
                )
        for update in _museai_records(item.get("updates") or []):
            lines.extend(
                str(update[key]) for key in ("title", "summary", "description") if update.get(key)
            )
    return "\n\n".join(dict.fromkeys(lines))


def museai_read_item(view: str, item: dict) -> dict:
    if view == "goals":
        result = _museai_call("goals.get", {"id": _museai_id(item, "goal_id", "id")})
        goal = result.get("goal")
        if not isinstance(goal, dict):
            raise ValueError(tr("muse.ai could not read this goal."))
        return dict(
            goal, updates=result.get("updates", []), suggestions=result.get("suggestions", [])
        )
    if view != "ideas":
        return item
    found = _cli_json(["idea", str(item.get("id") or item.get("ideaCardId") or "")])
    card = found.get("card") if isinstance(found, dict) else None
    if not isinstance(card, dict):
        raise ValueError(tr("muse.ai could not read this idea."))
    for part in _museai_records(card.get("items") or []):
        if part.get("content") is not None and not isinstance(part["content"], dict):
            raise ValueError(tr("muse.ai returned unreadable idea parts."))
    return dict(card, section=item.get("section", ""))


def museai_goal_suggestions(goal: dict) -> list[dict]:
    detail = museai_read_item("goals", goal)
    rows = _museai_records(detail.get("suggestions") or [])
    result = []
    for row in rows:
        idea = row.get("idea") or {}
        if not isinstance(idea, dict):
            raise ValueError(tr("muse.ai returned an unreadable goal suggestion."))
        result.append(
            dict(
                row,
                title=idea.get("title", tr("Untitled suggestion")),
                summary=idea.get("summary", ""),
                description=idea.get("rationale", ""),
            )
        )
    return result


def _museai_id(item: dict, *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    raise ValueError(tr("This muse.ai item has no usable ID. Refresh and try again."))


def _museai_call(method: str, params: Optional[dict] = None, body: Optional[dict] = None) -> dict:
    args = ["raw", method]
    for key, value in (params or {}).items():
        args += ["--param", f"{key}={value}"]
    if body is not None:
        args += ["--body", json.dumps(body)]
    return museai_result(_cli_json(args))


def museai_idea_id(item: dict) -> str:
    if "unit_id" in item:
        action = item.get("idea_action")
        if not isinstance(action, dict):
            raise ValueError(tr("This feed post has no executable idea."))
        return _museai_id(action, "idea_id")
    return _museai_id(item, "ideaCardId", "id")


def museai_run_idea(item: dict, item_ids: Optional[list[str]] = None) -> dict:
    idea_id = museai_idea_id(item)
    body: dict = {"ideaCardId": idea_id, "mode": "full"}
    if item_ids is not None:
        if not item_ids or any(
            not isinstance(value, str) or not value.strip() for value in item_ids
        ):
            raise ValueError(tr("Select at least one part of the idea to run."))
        body.update(mode="selectedItems", itemIds=item_ids)
    result = _museai_call("api.idea-cards.execute", {"ideaCardId": idea_id}, body)
    if result.get("status") not in ("queued", "accepted"):
        raise ValueError(
            tr("muse.ai did not confirm that the idea started. Refresh before trying again.")
        )
    return result


def museai_action_session(result: dict) -> str:
    chat = result.get("chat")
    if chat is None:
        return ""
    if not isinstance(chat, dict):
        raise ValueError(tr("The action started, but muse.ai returned unreadable chat details."))
    session = chat.get("session_id", chat.get("sessionId"))
    return session if isinstance(session, str) else ""


def museai_run_schedule(item: dict) -> dict:
    return _museai_call("tasks.run", {"job_id": _museai_id(item, "id")}, {})


def museai_schedule_history(item: dict) -> str:
    job_id = _museai_id(item, "id")
    result = _museai_call("tasks.runs", body={"job_id": job_id, "limit": 100})
    runs = _museai_records(result.get("runs"))
    lines = []
    for run in runs:
        if run.get("job_id") != job_id:
            continue
        stamp = run.get("scheduled_for_utc")
        try:
            if not isinstance(stamp, (str, int, float)):
                raise ValueError("Missing run time")
            when = _spoken_time(float(stamp))
        except (TypeError, ValueError, OverflowError, OSError):
            when = tr("Unknown time")
        lines.append(
            "\n".join(
                str(value)
                for value in (
                    when,
                    run.get("status", tr("Unknown status")),
                    run.get("trigger_reason", ""),
                    run.get("result_summary", ""),
                    run.get("error_text", ""),
                )
                if value
            )
        )
    return "\n\n".join(lines) or tr("No run history for this schedule.")


def museai_item_links(item: dict) -> list[str]:
    text = str(item.get("body_md") or "")
    urls = re.findall(r"https?://(?:[^\s<>\"()]|\([^\s<>\"()]*\))+", text)
    attachment = item.get("attachment")
    if isinstance(attachment, dict):
        urls += [
            attachment[key] for key in ("social_embed_url",) if isinstance(attachment.get(key), str)
        ]
    result = []
    for url in urls:
        url = url.rstrip(".,;!")
        try:
            parsed = urlsplit(url)
            if parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username:
                result.append(url)
        except ValueError:
            continue
    return list(dict.fromkeys(result))


def museai_goal_status(item: dict, status: str) -> dict:
    if status not in {"active", "paused", "completed", "retired"}:
        raise ValueError("Unsupported muse.ai goal status.")
    goal_id = _museai_id(item, "goal_id", "id")
    return _museai_call("goals.update", {"id": goal_id}, {"status": status})


def museai_goal_edit(item: dict, title: str, description: str) -> dict:
    if not title.strip():
        raise ValueError(tr("A goal needs a title."))
    return _museai_call(
        "goals.update",
        {"id": _museai_id(item, "goal_id", "id")},
        {"title": title.strip(), "description": description},
    )


def museai_goal_delete(item: dict) -> dict:
    return _museai_call("goals.delete", {"id": _museai_id(item, "goal_id", "id")})


def museai_goal_decide(goal_id: str, suggestion: dict, decision: str) -> dict:
    if decision not in {"accepted", "dismissed"}:
        raise ValueError("Unsupported muse.ai suggestion decision.")
    _museai_id({"id": goal_id}, "id")
    suggestion_id = _museai_id(suggestion, "suggestion_id", "suggestionId", "id")
    return _museai_call(
        "goals.suggestions.decide",
        {"goal_id": goal_id, "suggestion_id": suggestion_id},
        {"decision": decision},
    )


def museai_allowed_decisions(approval: dict) -> set[str]:
    options = approval.get("decision_options")
    if options is None:
        return {"allow_once", "deny"}
    if not isinstance(options, list):
        raise ValueError(tr("muse.ai returned unreadable approval choices."))
    return {
        str(option.get("kind")) if isinstance(option, dict) else str(option) for option in options
    } & {"allow_once", "deny"}


def museai_decision_args(approval_id: str, decision: str, reason: str = "") -> list[str]:
    if not approval_id or decision not in {"allow_once", "deny"}:
        raise ValueError(tr("Choose a pending approval and Allow once or Deny."))
    body = {"approval_id": approval_id, "decision": decision}
    if reason:
        body["reason"] = reason
    return [
        "raw",
        "egress.approval.decide",
        "--param",
        f"approval_id={approval_id}",
        "--body",
        json.dumps(body),
    ]


def museai_decide(approval_id: str, decision: str, reason: str = "") -> None:
    museai_result(_cli_json(museai_decision_args(approval_id, decision, reason)))


def snapshot_decision_text(choice: dict, past: bool = False) -> str:
    """One decision as transcript lines, in the panel's own words: the
    choices spelled out, with the pick marked when the decision has one.
    `past` means the user wrote something after it instead of picking.
    Blank lines between, or Markdown makes one paragraph, one row, of it all."""
    picked = choice.get("selected")
    lines = [tr("Muse asked you to choose:") if picked or past else tr("Muse asks you to choose:")]
    for option in choice.get("options") or []:
        line = tr("Option: {option}", option=" ".join(option.split()))
        if picked == option:
            line += tr(" (answered)")
        lines.append(line)
    if past and not picked:
        lines.append(tr("You answered in your own words."))
    return "\n\n".join(lines)


def _snapshot_message_text(body: dict, skip: frozenset = frozenset(), past: bool = False) -> str:
    """One finished agent message as transcript text: its words, with any
    inline-widget placeholder replaced by what the widget carries, so a
    decision reads as its question and options instead of the raw token the
    web app swaps for them. Choices whose index is in `skip` are left out:
    the snapshot moves the chat's newest decision to the very end (see
    `museai_chat_snapshot`), so it is not also said here."""
    from museai_worker import message_choices, strip_widget_tokens

    text = strip_widget_tokens(str(body.get("content") or body.get("display_text") or "")).strip()
    blocks = [
        snapshot_decision_text(choice, past)
        for index, choice in enumerate(message_choices(body))
        if index not in skip
    ]
    return "\n\n".join(part for part in [text, *blocks] if part)


def museai_chat_snapshot(
    session_id: str, limit: int = 300
) -> tuple[list[tuple[str, str]], int, int, dict | None]:
    """One chat as (what was asked, everything the agent said back) pairs, the
    newest sequence read, the user's newest message, and the waiting decision.

    Everything means every message the agent posted after the question --
    status updates included -- joined in order, as the turn showed them.

    The read is the raw history, not the CLI's flattened text: only the raw
    payload carries a message's widgets, and a decision (an option widget)
    lives in them. The flattened text holds the widget's placeholder token
    and nothing else, so a snapshot taken from it showed the raw token and
    none of the choices.
    """
    found = _cli_json(["history", "--thread", session_id, "--limit", str(limit), "--raw"])
    events = found.get("chat_events") if isinstance(found, dict) else None
    if not isinstance(events, list):
        # Shown as an empty chat, this would look like a lost conversation.
        # The main chat may also be another account's by now, so ask again.
        global _MAIN_SESSION
        _MAIN_SESSION = None
        raise ValueError(tr("muse.ai's chat could not be read. Check your connection and sign-in."))
    # A decision still waiting for its answer is presented at the very end of the
    # transcript, after the latest message: a reader working from the
    # bottom of the list (where the newest message is) finds the question
    # and its options there, not buried above whatever was said after it.
    # Answered and older decisions stay attached to their own messages: muse.ai
    # marks one answered only when an option was picked, so anything the user
    # wrote after it counts as the answer too.
    from museai_worker import (
        _seq,
        is_finished,
        message_choices,
        seen_seq,
        sent_file,
        user_text,
    )

    newest: tuple[int, int, dict] | None = None
    last_user = -1
    for position, event in enumerate(events):
        if isinstance(event, dict) and event.get("event_name") == "message.user":
            newest, last_user = None, position
        if not isinstance(event, dict) or event.get("event_name") != "message.assistant":
            continue
        raw = event.get("payload")
        body: dict = raw if isinstance(raw, dict) else {}
        if not is_finished(body):
            continue
        for index, choice in enumerate(message_choices(body)):
            # The worker's fallback id, so a later turn finds it in the list.
            message_id = body.get("message_id") or event.get("message_id") or ""
            choice["id"] = choice["id"] or f"{message_id}#{index}"
            newest = None if choice.get("selected") else (position, index, choice)
    moved = snapshot_decision_text(newest[2]) if newest else ""
    turns: list[tuple[str, list[str]]] = []
    asked = 0
    for position, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        raw = event.get("payload")
        body = raw if isinstance(raw, dict) else {}
        if event.get("event_name") == "message.user":
            text = user_text(body)
            if text:
                turns.append((text, []))
                asked = max(asked, _seq(event, body))
        elif posted := sent_file(event, body):
            if not turns:
                turns.append(("", []))
            turns[-1][1].append(posted)
        elif event.get("event_name") == "message.assistant":
            if not is_finished(body):
                continue
            skip = frozenset({newest[1]}) if newest and newest[0] == position else frozenset()
            text = _snapshot_message_text(body, skip, position < last_user)
            if not text:
                continue
            if not turns:
                turns.append(("", []))
            turns[-1][1].append(text)
    pairs = [(prompt, "\n\n".join(said)) for prompt, said in turns]
    if moved and pairs:
        prompt, said = pairs[-1]
        pairs[-1] = (prompt, "\n\n".join(part for part in [said, moved] if part))
    return pairs, seen_seq(events), asked, newest[2] if newest and pairs else None


def museai_chat_turns(session_id: str, limit: int = 300) -> list[tuple[str, str]]:
    return museai_chat_snapshot(session_id, limit)[0]


def museai_latest_seq(session_id: str) -> int:
    """The newest thing the agent posted in a chat, finished or not; 0 if it
    cannot be read.

    What an open muse.ai tab compares against to notice muse.ai working again
    (or still) after a turn has ended.
    """
    found = _cli_json(["history", "--thread", session_id, "--limit", "5", "--raw"], 30)
    events = found.get("chat_events") if isinstance(found, dict) else None
    from museai_worker import _seq, sent_file

    seqs = []
    for event in events if isinstance(events, list) else []:
        raw = event.get("payload") if isinstance(event, dict) else None
        body = raw if isinstance(raw, dict) else {}
        if isinstance(event, dict) and (
            event.get("event_name") == "message.assistant" or sent_file(event, body)
        ):
            seqs.append(_seq(event, body))
    return max(seqs, default=0)


def find_uv() -> Optional[str]:
    """uv on PATH, or in the per-user bin folder its own installer uses.

    A GUI process inherits a PATH that often lacks ~/.local/bin, so the
    folder is checked directly as well -- the same allowance the Muse
    launcher discovery makes for the folder its installer writes to.
    """
    found = shutil.which("uv")
    if found:
        return found
    name = "uv.exe" if platform.system() == "Windows" else "uv"
    candidate = Path.home() / ".local" / "bin" / name
    return str(candidate) if candidate.is_file() else None


def museai_lacks_voice(uv: str) -> bool:
    """Whether muse-cli is a plain uv tool, installed without its voice extra.

    A tool installed with a version limit, from git or from a folder is the
    user's own choice, and is left alone.
    """
    try:
        listed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [uv, "tool", "dir"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
            **no_window_kwargs(),
        )
        receipt = Path(listed.stdout.strip()) / "muse-cli" / "uv-receipt.toml"
        tool = tomllib.loads(receipt.read_text(encoding="utf-8")).get("tool", {})
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return tool.get("requirements") == [{"name": "muse-cli"}]


def _usable_python(candidate: Optional[str]) -> Optional[str]:
    """A Python that is really Python, or None.

    The python.exe a fresh Windows puts on PATH is the Microsoft Store
    stub: running it opens the Store instead of running anything, so a
    path under WindowsApps is not a Python BlindPilot can install with.
    """
    if not candidate:
        return None
    if platform.system() == "Windows" and "windowsapps" in candidate.lower():
        return None
    return candidate


def museai_install_argv(upgrade: bool = False) -> Optional[list[str]]:
    """How to install (or upgrade) muse-cli: uv first, then pip for this user.

    None when this machine has neither uv nor a usable Python; the caller
    answers that by installing uv itself, so a fresh computer -- which has
    neither -- still gets muse-cli automatically.
    """
    uv = find_uv()
    if uv:
        return [uv, "tool", "upgrade" if upgrade else "install", "muse-cli"]
    # A frozen build's sys.executable is BlindPilot itself, not a Python.
    python = None if getattr(sys, "frozen", False) else sys.executable
    python = _usable_python(python)
    if python is None:
        for name in ("python3", "python", "py"):
            python = _usable_python(shutil.which(name))
            if python:
                break
    if not python:
        return None
    return [python, "-m", "pip", "install", "--user", "--upgrade", "muse-cli"]


MUSEAI_MISSING_PREREQ = (
    "muse.ai needs muse-cli, a Python package, and BlindPilot could not "
    "install uv (the tool that installs it) automatically. Install uv "
    "(https://docs.astral.sh/uv/) or Python yourself, then choose Install "
    "again, or run: uv tool install muse-cli"
)
