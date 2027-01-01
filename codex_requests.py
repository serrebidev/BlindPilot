"""What Codex asks for mid-turn, turned into questions and back into answers.

Pure translation between the app-server's shapes and BlindPilot's permission
and question dialogs; the worker does the sending.
"""

from __future__ import annotations

import collections
import math
import re
from typing import Optional, Sequence
from urllib.parse import urlsplit

import agent_backends
from questions import Question, QuestionOption
from localization import tr

# Auto-review denials kept per conversation for /approve, as Codex's own CLI does.
DENIALS_KEPT = 10
_denials: dict[str, "collections.deque[dict]"] = {}


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


# ----- approvals -----


FILE_CHANGE_LINES = {
    "add": "Added: {path}",
    "delete": "Deleted: {path}",
    "update": "Edited: {path}",
}
# Of a change's text, how much the permission dialog shows.
_SHOWN_CHANGE = 20_000


def file_change_lines(changes: object) -> list[str]:
    """What a file change did to each file, one line per file."""
    lines = []
    for change in changes if isinstance(changes, list) else []:
        path = _dict(change).get("path")
        if not path:
            continue
        kind = change.get("kind")
        moved = _dict(kind).get("move_path")
        word = str(_dict(kind).get("type") or kind or "")
        line = tr(FILE_CHANGE_LINES.get(word, "Changed: {path}"), path=path)
        lines.append(tr("{line}, moved to {moved}", line=line, moved=moved) if moved else line)
    return lines


def approval_request(
    params: dict, kind: str, agent: str = "", changes: object = None
) -> tuple[str, dict]:
    """The tool name and the details to show for a command, file or network approval."""
    params = dict(params)
    if params.get("command"):
        params["command"] = agent_backends.codex_command(params["command"])
    network = _dict(params.get("networkApprovalContext"))
    if network.get("host"):
        tool = tr("network access to {host}", host=network["host"])
    else:
        tool = str(params.get("command") or params.get("tool") or kind)
    payload = {key: params[key] for key in ("command", "cwd", "reason") if params.get(key)}
    files = file_change_lines(changes)
    if files:
        payload["files"] = "\n".join(files)
        text = "\n\n".join(
            f"{change['path']}\n{change['diff']}"
            for change in changes  # type: ignore[attr-defined]
            if _dict(change).get("path") and change.get("diff")
        )
        payload["changes"] = (
            text
            if len(text) <= _SHOWN_CHANGE
            else tr("{value}\n(more not shown)", value=text[:_SHOWN_CHANGE])
        )
    if network.get("host"):
        payload["network"] = f"{network.get('protocol') or ''} {network['host']}".strip()
    if params.get("grantRoot"):
        payload["folder"] = params["grantRoot"]
    if params.get("additionalPermissions"):
        payload["permissions"] = permission_lines(_dict(params["additionalPermissions"]))
    if agent:
        payload["asked by agent"] = agent
    return tool, payload


def approval_suggestions(params: dict, tool: str) -> list[dict]:
    """The longer-lasting answers this request offers, for the permission dialog."""
    offered = params.get("availableDecisions")
    suggestions: list[dict] = []
    if not isinstance(offered, list) or "acceptForSession" in offered:
        suggestions.append(
            {
                "type": "addRules",
                "behavior": "allow",
                "rules": [{"toolName": "Codex", "ruleContent": tool}],
                "destination": "session",
            }
        )
    network = _dict(params.get("networkApprovalContext"))
    if network.get("host"):
        hosts = params.get("proposedNetworkPolicyAmendments")
        for row in hosts if isinstance(hosts, list) else []:
            if _dict(row).get("action") == "allow":
                suggestions.append(
                    {
                        "type": "codexAlways",
                        "label": str(row.get("host") or ""),
                        "decision": {
                            "applyNetworkPolicyAmendment": {"network_policy_amendment": row}
                        },
                    }
                )
                break
        return suggestions
    prefix = params.get("proposedExecpolicyAmendment")
    if isinstance(prefix, list) and prefix:
        words = [str(word) for word in prefix]
        suggestions.append(
            {
                "type": "codexAlways",
                "label": " ".join(words),
                "decision": {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": words}},
            }
        )
    return suggestions


def approval_decision(answer: object, suggestions: Sequence[dict]) -> object:
    """Codex's decision for what the permission dialog answered."""
    reply = _dict(answer)
    if reply.get("behavior") != "allow":
        return "decline"
    if reply.get("always"):
        for row in suggestions:
            if row.get("type") == "codexAlways":
                return row["decision"]
    if reply.get("updatedPermissions"):
        return "acceptForSession"
    return "accept"


def _access_line(access: str, path: object) -> str:
    if access == "read":
        return tr("Read {path}", path=path)
    if access == "write":
        return tr("Write {path}", path=path)
    return f"{access.capitalize()} {path}".strip()


def permission_lines(permissions: dict) -> str:
    """Extra permissions asked for, one per line."""
    lines = []
    if _dict(permissions.get("network")).get("enabled"):
        lines.append(tr("Network access"))
    files = _dict(permissions.get("fileSystem"))
    for access in ("read", "write"):
        paths = files.get(access)
        for path in paths if isinstance(paths, list) else []:
            lines.append(_access_line(access, path))
    entries = files.get("entries")
    for entry in entries if isinstance(entries, list) else []:
        row = _dict(entry)
        where = _dict(row.get("path"))
        special = _dict(where.get("value"))
        named = where.get("path") or where.get("pattern") or special.get("path")
        if not named:
            kind = str(special.get("kind") or "")
            named = {"project_roots": tr("the project folder"), "root": tr("the whole disk")}.get(
                kind, kind.replace("_", " ")
            )
        lines.append(_access_line(str(row.get("access") or ""), named))
    return "\n".join(lines) or tr("Nothing named")


# ----- MCP elicitation -----


def is_tool_approval(params: dict) -> bool:
    meta = _dict(params.get("_meta"))
    return meta.get("codex_approval_kind") == "mcp_tool_call"


def is_confirmation(params: dict) -> bool:
    """A form with nothing to fill in: only allow or deny."""
    return params.get("mode") in ("form", "openai/form") and not _dict(
        _dict(params.get("requestedSchema")).get("properties")
    )


def tool_approval(params: dict) -> tuple[str, dict, list[dict]]:
    """The tool name, details and lasting answers for an MCP confirmation."""
    meta = _dict(params.get("_meta"))
    server = str(meta.get("connector_name") or params.get("serverName") or "MCP")
    tool = str(meta.get("tool_title") or meta.get("tool_name") or "")
    payload: dict = {"request": str(params.get("message") or "")}
    if meta.get("tool_description"):
        payload["description"] = str(meta["tool_description"])
    shown = meta.get("tool_params_display") or meta.get("tool_params")
    if shown:
        payload["details"] = shown
    name = f"{server}: {tool}" if tool else server
    persist = meta.get("persist")
    modes = [persist] if isinstance(persist, str) else persist
    modes = modes if isinstance(modes, list) else []
    suggestions: list[dict] = []
    if "session" in modes:
        suggestions.append(
            {
                "type": "addRules",
                "behavior": "allow",
                "rules": [{"toolName": "Codex", "ruleContent": name}],
                "destination": "session",
            }
        )
    if "always" in modes:
        suggestions.append({"type": "codexAlways", "label": name, "decision": "always"})
    return name, payload, suggestions


def tool_approval_result(answer: object) -> dict:
    reply = _dict(answer)
    if reply.get("behavior") != "allow":
        return {"action": "decline", "content": None}
    result: dict = {"action": "accept", "content": {}}
    if reply.get("always"):
        result["_meta"] = {"persist": "always"}
    elif reply.get("updatedPermissions"):
        result["_meta"] = {"persist": "session"}
    return result


def web_host(url: object) -> str:
    """Where a server's page really is, or "" for an address not to be opened.

    Nothing that hides where it goes: a name before the host, a backslash, a
    character nobody sees, letters of another alphabet. Plain http only on
    this computer.
    """
    if not isinstance(url, str) or not url.isascii() or not url.isprintable():
        return ""
    if " " in url or "\\" in url:
        return ""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return ""
    shown = f"[{host}]" if ":" in host else host
    if parts.netloc.lower() not in (shown, f"{shown}:{port}"):
        return ""
    if not re.fullmatch(r"[a-z0-9._:-]+", host):
        return ""
    local = host in ("localhost", "127.0.0.1", "::1")
    return host if parts.scheme == "https" or (parts.scheme == "http" and local) else ""


def can_show_form(schema: object) -> bool:
    """Whether every field of a form is one the question dialog can ask.

    A form with no fields is a plain yes or no. One with no list of fields is
    a request gone wrong, and a yes to that would be a yes to anything.
    """
    fields = _dict(schema).get("properties")
    if not isinstance(fields, dict):
        return False
    needed = _dict(schema).get("required")
    if needed is not None and (
        not isinstance(needed, list)
        or any(not isinstance(name, str) or name not in fields for name in needed)
    ):
        return False
    return all(
        isinstance(field, dict)
        and "properties" not in field
        and "$ref" not in field
        and (
            field.get("type") in ("string", "number", "integer", "boolean") or bool(_choices(field))
        )
        for field in fields.values()
    )


def _choices(schema: dict) -> list[tuple[str, object]]:
    """(shown, sent) for each value a field offers; empty for a free answer."""
    if schema.get("type") == "boolean":
        return [(tr("Yes"), True), (tr("No"), False)]
    if schema.get("type") == "array":
        schema = _dict(schema.get("items"))
    titled = schema.get("oneOf") or schema.get("anyOf")
    if isinstance(titled, list):
        return [
            (str(_dict(row).get("title") or _dict(row).get("const")), _dict(row).get("const"))
            for row in titled
        ]
    values = schema.get("enum")
    if not isinstance(values, list):
        return []
    names = schema.get("enumNames")
    names = names if isinstance(names, list) and len(names) == len(values) else values
    return [(str(name), value) for name, value in zip(names, values, strict=True)]


def elicitation_questions(params: dict) -> list[Question]:
    """One question per field of an MCP server's form."""
    schema = _dict(params.get("requestedSchema"))
    needed = schema.get("required")
    needed = needed if isinstance(needed, list) else []
    questions = []
    for name, raw in _dict(schema.get("properties")).items():
        field = _dict(raw)
        text = str(field.get("title") or name)
        if field.get("description"):
            text += f": {field['description']}"
        if name not in needed:
            text += tr(" (optional)")
        questions.append(
            Question(
                question=text,
                header=str(params.get("serverName") or ""),
                options=tuple(QuestionOption(label) for label, _value in _choices(field)),
                multi_select=field.get("type") == "array",
                id=name,
                allow_custom=not _choices(field),
            )
        )
    return questions


def elicitation_result(params: dict, answers: Optional[Sequence[Sequence[str]]]) -> dict:
    """The reply to an MCP server's form: its content, or a refusal.

    A required field left empty, or a number that is not one, refuses the form
    rather than sending the server something it did not ask for.
    """
    refused: dict = {"action": "cancel", "content": None}
    if answers is None:
        return refused
    schema = _dict(params.get("requestedSchema"))
    needed = schema.get("required")
    needed = needed if isinstance(needed, list) else []
    content: dict = {}
    for index, (name, raw) in enumerate(_dict(schema.get("properties")).items()):
        field = _dict(raw)
        given = [part for part in (answers[index] if index < len(answers) else []) if part.strip()]
        if not given:
            if name in needed:
                return refused
            continue
        choices = dict(_choices(field))
        values: list[object] = []
        for part in given:
            if choices:
                if part not in choices:
                    return refused
                values.append(choices[part])
            elif field.get("type") in ("number", "integer"):
                try:
                    number = float(part)
                except ValueError:
                    return refused
                if not math.isfinite(number):
                    return refused
                if field.get("type") == "integer" and not number.is_integer():
                    return refused
                values.append(int(number) if number.is_integer() else number)
            else:
                values.append(part)
        content[name] = values if field.get("type") == "array" else values[0]
    return {"action": "accept", "content": content}


# ----- automatic review denials -----


def _snake(value: object) -> object:
    """A review's camelCase words as Codex's core spells them."""
    if not isinstance(value, str):
        return value
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in value)


def denial_event(params: dict) -> Optional[dict]:
    """The event ``thread/approveGuardianDeniedAction`` takes back, or None.

    The notification is camelCase and the event Codex's core reads is
    snake_case; its own terminal does this same translation.
    """
    review = _dict(params.get("review"))
    action = _dict(params.get("action"))
    if review.get("status") != "denied" or not action.get("type"):
        return None
    event: dict = {
        "id": str(params.get("reviewId") or ""),
        "turn_id": str(params.get("turnId") or ""),
        "started_at_ms": params.get("startedAtMs") or 0,
        "status": "denied",
        "action": {
            str(_snake(key)): (_snake(value) if key in ("type", "source", "protocol") else value)
            for key, value in action.items()
        },
    }
    if isinstance(action.get("permissions"), dict):
        event["action"]["permissions"] = {
            str(_snake(key)): value for key, value in action["permissions"].items()
        }
    for theirs, ours in (
        ("completedAtMs", "completed_at_ms"),
        ("targetItemId", "target_item_id"),
        ("decisionSource", "decision_source"),
    ):
        if params.get(theirs) is not None:
            event[ours] = params[theirs]
    for theirs, ours in (
        ("riskLevel", "risk_level"),
        ("userAuthorization", "user_authorization"),
        ("rationale", "rationale"),
    ):
        if review.get(theirs) is not None:
            event[ours] = review[theirs]
    return event


def remember_denial(params: dict, line: str) -> None:
    """Keep a denied action so /approve can offer it, newest first."""
    thread_id, event = str(params.get("threadId") or ""), denial_event(params)
    if not thread_id or event is None:
        return
    kept = _denials.setdefault(thread_id, collections.deque(maxlen=DENIALS_KEPT))
    kept.appendleft({"event": event, "line": line})


def denials(thread_id: str) -> list[dict]:
    return list(_denials.get(thread_id, ()))


def forget_denial(thread_id: str, row: dict) -> None:
    kept = _denials.get(thread_id)
    if kept is not None and row in kept:
        kept.remove(row)
