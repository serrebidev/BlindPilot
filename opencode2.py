"""opencode 2's HTTP API, translated to the shapes BlindPilot already uses.

opencode 2 (the ``@opencode/cli`` package) replaced opencode 1's server API
rather than extending it: everything moved under ``/api``, list answers come
wrapped as ``{"location": ..., "data": ...}``, the working directory is the
``location[directory]`` query parameter, providers are signed in to through
"integrations", questions arrive as forms, and a turn is narrated by
``session.*`` events whose body is ``data`` rather than ``properties``.

Everything here is a pure function over the JSON the server's published
OpenAPI document (version 2.5.1) describes, so it can be tested without an
opencode installed. Nothing here starts a process or opens a connection; that
stays in ``agent_backends`` and the worker. BlindPilot speaks only this API:
a version 1 binary is refused before it is ever started.
"""

from __future__ import annotations

import json
import re
from typing import Optional

import questions
from localization import tr

# What ``opencode --version`` prints: ``opencode v2.5.1`` for opencode 2, a
# bare ``1.14.3`` for opencode 1.
_VERSION_RE = re.compile(r"(?<![\d.])v?(\d+)\.(\d+)(?:\.(\d+))?")

# The table opencode 1 keeps conversations in, and the one opencode 2 moves
# them to when it upgrades the database both of them share. opencode 1 cannot
# open the database once that has happened (upstream issue #61106).
V1_SESSION_TABLE = "session"
V2_SESSION_TABLE = "session_v2"


def major_version(text: str) -> int:
    """The major version in ``--version`` output, or 0 if there is none."""
    found = _VERSION_RE.search(text or "")
    return int(found.group(1)) if found else 0


def database_needs_upgrade(tables: set[str]) -> bool:
    """Whether starting opencode 2 would upgrade an opencode 1 database.

    True only for a database that still has opencode 1's conversations and
    none of opencode 2's: that is the one case where starting opencode 2 would
    change the file in a way opencode 1 cannot undo.
    """
    return V1_SESSION_TABLE in tables and V2_SESSION_TABLE not in tables


def location(cwd: Optional[str]) -> Optional[dict]:
    """The ``location`` query parameter, sent the deepObject way."""
    return {"location[directory]": cwd} if cwd else None


def data(payload: object) -> object:
    """The ``data`` member of a response envelope, or the payload itself."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _items(payload: object) -> list[dict]:
    found = data(payload)
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


# ----- catalog: providers, models, commands -----


def model_ref(model: str, variant: str = "") -> Optional[dict]:
    """``provider/model`` as opencode 2's ``Model.Ref``, or None."""
    provider, _, name = (model or "").partition("/")
    provider, name = provider.strip(), name.strip()
    if not provider or not name:
        return None
    ref = {"id": name, "providerID": provider}
    if variant:
        ref["variant"] = variant
    return ref


def catalog(providers: object, models: object, default: object, commands: object) -> dict:
    """The four catalog answers as the catalog dict opencode 1's code reads.

    ``providers`` is ``GET /api/provider``, ``models`` is ``GET /api/model``,
    ``default`` is ``GET /api/model/default`` and ``commands`` is
    ``GET /api/command``. A model's variants become the keys of a dict, the
    shape opencode 1 used, so the effort picker needs no second reader.
    """
    names: dict[str, str] = {}
    disabled: set[str] = set()
    for provider in _items(providers):
        provider_id = str(provider.get("id") or "")
        if not provider_id:
            continue
        names[provider_id] = str(provider.get("name") or provider_id)
        if provider.get("activation") == "disabled":
            disabled.add(provider_id)
    grouped: dict[str, dict] = {}
    for model in _items(models):
        provider_id = str(model.get("providerID") or "")
        model_id = str(model.get("id") or "")
        if not provider_id or not model_id or provider_id in disabled:
            continue
        if model.get("enabled") is False:
            continue
        variants: dict[str, dict] = {
            str(variant["id"]): {}
            for variant in model.get("variants") or []
            if isinstance(variant, dict) and variant.get("id")
        }
        grouped.setdefault(provider_id, {})[model_id] = {
            "name": str(model.get("name") or model_id),
            "variants": variants,
        }
    chosen = data(default)
    configured = ""
    if isinstance(chosen, dict) and chosen.get("providerID") and chosen.get("id"):
        configured = f"{chosen['providerID']}/{chosen['id']}"
    return {
        "providers": [
            {"id": provider_id, "name": names.get(provider_id, provider_id), "models": entries}
            for provider_id, entries in sorted(grouped.items())
        ],
        "default": {},
        "model": configured,
        "commands": command_list(commands),
    }


def command_list(payload: object) -> list[tuple[str, str]]:
    """opencode 2's commands as (name, description).

    Unlike opencode 1 it lists skills on a route of their own, so every entry
    here is a command.
    """
    commands = [
        (str(entry.get("name")), str(entry.get("description") or ""))
        for entry in _items(payload)
        if entry.get("name")
    ]
    commands.sort()
    return commands


# ----- /connect: integrations -----


def providers(payload: object) -> tuple[list[tuple[str, str]], set[str]]:
    """``GET /api/integration`` as (id, name) pairs and the connected ids."""
    everything: list[tuple[str, str]] = []
    connected: set[str] = set()
    for integration in _items(payload):
        integration_id = str(integration.get("id") or "")
        if not integration_id:
            continue
        everything.append((integration_id, str(integration.get("name") or integration_id)))
        if any(isinstance(entry, dict) for entry in integration.get("connections") or []):
            connected.add(integration_id)
    everything.sort(key=lambda item: (item[0] not in connected, item[1].casefold()))
    return everything, connected


def form_prompts(fields: object) -> list[dict]:
    """A sign-in form's fields as the prompts the Connect dialog asks.

    Only text and choice fields are asked; the dialog collects strings, and a
    sign-in form that needs a number or a switch is not one this has seen.
    """
    prompts: list[dict] = []
    for field in fields if isinstance(fields, list) else []:
        if not isinstance(field, dict) or field.get("hidden"):
            continue
        if field.get("type") != "string" or not field.get("key"):
            continue
        prompt: dict = {
            "key": str(field["key"]),
            "message": str(field.get("title") or field.get("description") or field["key"]),
            "type": "text",
        }
        if field.get("placeholder"):
            prompt["placeholder"] = str(field["placeholder"])
        options = [option for option in field.get("options") or [] if isinstance(option, dict)]
        if options:
            prompt["type"] = "select"
            prompt["options"] = [
                {
                    "label": str(option.get("label") or option.get("value") or ""),
                    "value": str(option.get("value") or ""),
                    "hint": str(option.get("description") or ""),
                }
                for option in options
            ]
        # The dialog understands one "only if that answer was this" rule.
        conditions = [rule for rule in field.get("when") or [] if isinstance(rule, dict)]
        if len(conditions) == 1 and conditions[0].get("op") == "eq":
            prompt["when"] = {"key": conditions[0].get("key"), "value": conditions[0].get("value")}
        elif conditions:
            continue
        prompts.append(prompt)
    return prompts


def auth_methods(integration: object) -> list[dict]:
    """An integration's sign-in methods in the Connect dialog's shape.

    Key and browser sign-in are offered. "command" runs a program the
    integration names and "external" hands off to another app; neither is
    something BlindPilot does on a person's behalf, and "env" is not a sign-in
    at all, so all three are left to opencode itself.
    """
    info = data(integration)
    methods: list[dict] = []
    for method in (info.get("methods") if isinstance(info, dict) else None) or []:
        if not isinstance(method, dict):
            continue
        kind = method.get("type")
        if kind == "key":
            methods.append(
                {
                    "type": "api",
                    "label": str(method.get("label") or tr("Manually enter API key")),
                    "prompts": form_prompts(method.get("form")),
                }
            )
        elif kind == "oauth" and method.get("id"):
            methods.append(
                {
                    "type": "oauth",
                    "label": str(method.get("label") or tr("Sign in with a browser")),
                    "prompts": form_prompts(method.get("form")),
                    "methodID": str(method["id"]),
                }
            )
    return methods


def credential_ids(integration: object) -> tuple[list[str], list[str]]:
    """The stored credentials an integration is connected through, and the
    environment variables it is connected through instead."""
    info = data(integration)
    stored: list[str] = []
    environment: list[str] = []
    for connection in (info.get("connections") if isinstance(info, dict) else None) or []:
        if not isinstance(connection, dict):
            continue
        if connection.get("type") == "credential" and connection.get("id"):
            stored.append(str(connection["id"]))
        elif connection.get("type") == "env" and connection.get("name"):
            environment.append(str(connection["name"]))
    return stored, environment


def authorization(attempt: object) -> dict:
    """A started OAuth attempt as the dict the Connect dialog reads.

    The dialog asks for a pasted code when ``method`` is ``"code"``, which is
    what opencode 2 calls ``mode``.
    """
    info = data(attempt)
    if not isinstance(info, dict):
        return {}
    return {
        "url": str(info.get("url") or ""),
        "instructions": str(info.get("notice") or info.get("instructions") or ""),
        "method": str(info.get("mode") or ""),
        "attemptID": str(info.get("attemptID") or ""),
    }


def attempt_outcome(status: object) -> tuple[bool, str]:
    """(finished, error) for a polled OAuth attempt; error is "" on success."""
    info = data(status)
    state = str(info.get("status") or "") if isinstance(info, dict) else ""
    if state == "complete":
        return True, ""
    if state == "failed":
        message = str(info.get("message") or "") if isinstance(info, dict) else ""
        return True, message or tr("The sign-in failed.")
    if state == "expired":
        return True, tr("The sign-in expired before it was finished. Try again.")
    return False, ""


# ----- a turn -----


def parse_event(line: str) -> Optional[tuple[str, dict]]:
    """One ``data:`` line of ``GET /api/event`` as (type, data), or None."""
    line = line.strip()
    if not line.startswith("data:"):
        return None
    try:
        event = json.loads(line[5:].strip())
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    body = event.get("data")
    return str(event.get("type") or ""), body if isinstance(body, dict) else {}


def event_session(kind: str, body: dict) -> str:
    """The conversation an event belongs to; a form names it inside itself."""
    if kind == "form.created":
        form = body.get("form")
        return str(form.get("sessionID") or "") if isinstance(form, dict) else ""
    return str(body.get("sessionID") or "")


def error_text(error: object, fallback: str) -> str:
    """A ``Session.StructuredError`` as one sentence."""
    if isinstance(error, dict):
        message = str(error.get("message") or "").strip()
        if message:
            return message
        kind = str(error.get("type") or "").strip()
        if kind:
            return kind
    return fallback


def execution_error(error: object) -> str:
    """Why a run failed, with what to do about it where that is known.

    ``provider.no-route`` is what opencode 2 answers when the model's
    provider is not signed in (or the model does not exist): its message
    names the model but not the way out.
    """
    message = error_text(error, tr("opencode reported an error"))
    if isinstance(error, dict) and error.get("type") == "provider.no-route":
        message = tr(
            "{message}. Type /connect to sign in to its provider, or choose another model.",
            message=message.rstrip("."),
        )
    return message


def prompt_tokens(tokens: object) -> int:
    """The context a step carried: what was sent, cached or not."""
    if not isinstance(tokens, dict):
        return 0
    cache = tokens.get("cache")
    cache = cache if isinstance(cache, dict) else {}
    counts = (tokens.get("input"), cache.get("read"), cache.get("write"))
    return int(sum(count for count in counts if isinstance(count, (int, float))))


# Longest change shown in the permission dialog, in characters.
_SHOWN_CHANGE = 20_000


def permission_details(request: dict) -> tuple[str, dict]:
    """A ``permission.asked`` request as the permission dialog's tool and details."""
    action = str(request.get("action") or tr("a tool"))
    resources = [str(item) for item in request.get("resources") or []]
    metadata = request.get("metadata")
    details: dict = {}
    if request.get("message"):
        details["reason"] = str(request["message"])
    if resources:
        details["command" if action == "shell" else "for"] = "\n".join(resources)
    files = metadata.get("files") if isinstance(metadata, dict) else None
    changes = "\n\n".join(
        str(entry["patch"])
        for entry in (files if isinstance(files, list) else [])
        if isinstance(entry, dict) and entry.get("patch")
    )
    if changes:
        cut = len(changes) > _SHOWN_CHANGE
        details["changes"] = changes[:_SHOWN_CHANGE] + (tr("\n(more not shown)") if cut else "")
    return action, details


def tool_output(content: object) -> str:
    """The text a finished tool handed back, files named rather than inlined."""
    lines: list[str] = []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and str(item.get("text") or "").strip():
            lines.append(str(item["text"]).strip())
        elif item.get("type") == "file":
            name = str(item.get("name") or item.get("uri") or "").strip()
            if name:
                lines.append(tr("File: {name}", name=name))
    return "\n".join(lines)


def file_attachment(part: Optional[dict]) -> Optional[dict]:
    """opencode 1's prompt file part as opencode 2's ``PromptInput.FileAttachment``."""
    if not isinstance(part, dict) or not part.get("url"):
        return None
    attachment = {"uri": str(part["url"])}
    if part.get("filename"):
        attachment["name"] = str(part["filename"])
    return attachment


# Form field types a question can be put as. "external" sends the person to a
# web page and has no answer to collect here.
_ASKABLE = ("string", "multiselect", "boolean", "number", "integer")
_YES, _NO = "Yes", "No"


def form_fields(form: object) -> list[dict]:
    """The fields of a form that are put to the person, in order."""
    fields = form.get("fields") if isinstance(form, dict) else None
    return [
        field
        for field in (fields if isinstance(fields, list) else [])
        if isinstance(field, dict)
        and field.get("key")
        and not field.get("hidden")
        and field.get("type") in _ASKABLE
    ]


def form_questions(form: object) -> tuple[questions.Question, ...]:
    """A ``form.created`` form as BlindPilot's questions, one per field."""
    title = str(form.get("title") or "") if isinstance(form, dict) else ""
    asked: list[questions.Question] = []
    for field in form_fields(form):
        kind = field.get("type")
        heading = str(field.get("title") or "").strip()
        detail = str(field.get("description") or "").strip()
        text = detail or heading or title or str(field["key"])
        if kind == "boolean":
            options: tuple[questions.QuestionOption, ...] = (
                questions.QuestionOption(tr(_YES)),
                questions.QuestionOption(tr(_NO)),
            )
        else:
            options = tuple(
                questions.QuestionOption(
                    str(option.get("label") or option.get("value")),
                    str(option.get("description") or ""),
                )
                for option in field.get("options") or []
                if isinstance(option, dict) and (option.get("label") or option.get("value"))
            )
        asked.append(
            questions.Question(
                question=text,
                header=heading if detail else "",
                options=options,
                multi_select=kind == "multiselect",
                id=str(field["key"]),
                allow_custom=kind != "boolean" and (bool(field.get("custom")) or not options),
            )
        )
    return tuple(asked)


def form_answer(form: object, answers: list[list[str]]) -> dict:
    """The person's answers as a ``Form.Answer``: option labels become values.

    A field left unanswered is left out rather than sent empty, so the form's
    own rules about required fields decide what happens to it.
    """
    answer: dict = {}
    for index, field in enumerate(form_fields(form)):
        chosen = [text for text in (answers[index] if index < len(answers) else []) if text]
        if not chosen:
            continue
        kind = field.get("type")
        values = {
            str(option.get("label") or option.get("value")): str(option.get("value") or "")
            for option in field.get("options") or []
            if isinstance(option, dict)
        }
        picked = [values.get(text, text) for text in chosen]
        key = str(field["key"])
        if kind == "multiselect":
            answer[key] = picked
        elif kind == "boolean":
            answer[key] = picked[0] == tr(_YES)
        elif kind in ("number", "integer"):
            try:
                number = float(picked[0])
            except ValueError:
                answer[key] = picked[0]
                continue
            answer[key] = int(number) if kind == "integer" and number.is_integer() else number
        else:
            answer[key] = picked[0]
    return answer
