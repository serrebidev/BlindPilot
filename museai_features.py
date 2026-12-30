# SPDX-License-Identifier: MIT
"""The muse.ai account areas beyond chat, as lists with actions.

Each view says how to read its list, how an item is titled and read out, and
what can be done with it. ``MuseAiDialog`` shows any of them; nothing here
touches the GUI, so every call may run on a worker thread. What each command
and gateway method takes is written down in docs/museai-gateway.md.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import agent_backends
import museai_backend
from localization import tr

_READ_SECONDS = 60
#: A file or a whole account's export can be large.
_SAVE_SECONDS = 1800


@dataclass(frozen=True)
class Go:
    """Leave the window and do something in a tab: "open" a chat, or "reply"."""

    kind: str
    value: str
    title: str = ""


@dataclass(frozen=True)
class Link:
    url: str


@dataclass(frozen=True)
class Show:
    title: str
    text: str


@dataclass(frozen=True)
class Reload:
    """Read the list again, searching for ``query`` when it is not None."""

    said: str = ""
    query: Optional[str] = None


@dataclass(frozen=True)
class Pick:
    """More than one thing was meant; the user chooses which."""

    question: str
    options: list[tuple[str, Callable[[], object]]]


@dataclass(frozen=True)
class Action:
    """``run(item, value)`` returns one of the results above. ``value`` is what
    the user typed when there is a question to ``ask``."""

    label: str
    run: Callable[[dict, str], object]
    ask: str = ""
    initial: Callable[[dict], str] = lambda _item: ""
    confirm: str = ""
    when: Callable[[dict], bool] = lambda _item: True
    for_item: bool = True
    multiline: bool = False


@dataclass(frozen=True)
class View:
    title: str
    load: Callable[[str], list[dict]]
    name: Callable[[dict], str]
    actions: tuple[Action, ...] = ()
    read: Optional[Callable[[dict], str]] = None
    # Asked before the first read: a search has nothing to show without it.
    ask: str = ""


# ----- Running muse-cli -----


def _reason(output: str) -> str:
    """What a failed command said, without the gateway's wrapping."""
    found = re.search(r'\\?"message\\?":\\?"((?:[^"\\]|\\[^"])*)', output)
    if "HTTP 429" in output or "status=429" in output:
        return tr("muse.ai had too many requests just now. Wait a moment, then choose Refresh.")
    if "emailMailboxNotFound" in output:
        return tr("This muse.ai has no Muse Mail mailbox.")
    if found:
        return found.group(1).strip().rstrip(".") + "."
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return (lines[-1] if lines else tr("muse.ai could not be reached."))[:300]


def _run(args: list[str], timeout: int = _READ_SECONDS, repeat: bool = False) -> object:
    """One command's answer. ``repeat`` marks a read, which may run again once
    an expired sign-in has been renewed; a change never runs twice."""
    binary = agent_backends.find_backend_cli(agent_backends.BACKEND_MUSEAI)
    if not binary:
        raise ValueError(tr("muse.ai is not installed. Choose Model, Manage Backends."))
    code, text = agent_backends._probe_backend(binary, args, timeout)
    if museai_backend.is_museai_auth_error(code, text):
        renewed, _said = museai_backend.maybe_refresh_museai_cookies(binary=binary)
        if renewed and repeat:
            return _run(args, timeout)
        raise ValueError(
            tr("The muse.ai sign-in had run out and was renewed. Try again.")
            if renewed
            else tr("muse.ai is signed out. Sign in again in Model, Manage Backends.")
        )
    if code is None:
        raise ValueError(tr("muse.ai did not answer in time. Refresh before trying again."))
    payload = museai_backend.json_in(text)
    if code != 0:
        # `download` reports each file's own error on standard output.
        rows = payload if isinstance(payload, list) else []
        errors = [str(r["error"]) for r in rows if isinstance(r, dict) and r.get("error")]
        raise ValueError(errors[0] if errors else _reason(text))
    if payload is None:
        raise ValueError(tr("muse.ai returned an unreadable response."))
    return payload


def _read(*args: str) -> object:
    return _run(list(args), repeat=True)


def _raw(method: str, body: Optional[dict] = None) -> dict:
    args = ["raw", method] + (["--body", json.dumps(body)] if body is not None else [])
    answer = _run(args)
    # Some methods answer without the gateway's usual envelope.
    if isinstance(answer, dict) and "ok" not in answer:
        return answer
    return museai_backend.museai_result(answer)


def _rows(found: object, key: str = "") -> list[dict]:
    if key:
        found = found.get(key) if isinstance(found, dict) else None
    if not isinstance(found, list):
        raise ValueError(tr("muse.ai returned an unreadable list."))
    return [row for row in found if isinstance(row, dict)]


# ----- Reading items out -----


def _words(value: object) -> str:
    return str(value or "").replace("_", " ").strip()


def _label(key: str) -> str:
    return _words(key).capitalize()


def spell(value: object, skip: tuple[str, ...] = (), depth: int = 0) -> list[str]:
    """Any answer as spoken lines, "Label: value", leaving out ids, picture
    addresses and empty fields."""
    if isinstance(value, dict):
        lines: list[str] = []
        for key, part in value.items():
            if (
                key in skip
                or key.startswith("_")
                or key == "id"
                or key.endswith(("_id", "_ids", "_token", "photo_url", "avatar_url", "icon_url"))
                or part in (None, "", [], {})
            ):
                continue
            if isinstance(part, bool):
                lines.append(f"{_label(key)}: {tr('Yes') if part else tr('No')}")
            elif isinstance(part, (dict, list)):
                if depth < 4:
                    inner = spell(part, skip, depth + 1)
                    if inner:
                        lines += [f"{_label(key)}:", *inner]
            elif key.endswith("_at_ms") and isinstance(part, (int, float)):
                try:
                    spoken = museai_backend._spoken_time(part / 1000)
                except (OverflowError, OSError, ValueError):
                    continue
                lines.append(f"{_label(key.removesuffix('_ms'))}: {spoken}")
            else:
                lines.append(f"{_label(key)}: {part}")
        return lines
    if isinstance(value, list):
        return [line for part in value for line in spell(part, skip, depth)]
    return [str(value)] if value not in (None, "") else []


def _text(value: object) -> str:
    return "\n".join(spell(value)) or tr("Nothing to show.")


def _named(item: dict) -> str:
    for key in ("title", "name", "display_name", "subject", "label", "filename"):
        if item.get(key):
            return str(item[key])
    return tr("Untitled")


def _change(said: str, args: Callable[[dict, str], list[str]]) -> Callable[[dict, str], object]:
    def run(item: dict, value: str) -> object:
        _run(args(item, value))
        return Reload(said)

    return run


def _need(value: str) -> str:
    if not value.strip():
        raise ValueError(tr("Type something first."))
    return value.strip()


# ----- Saving files -----


def save_folder() -> Path:
    return Path.home() / "Downloads" / "muse.ai"


def _saved(answer: object) -> str:
    rows = answer if isinstance(answer, list) else [answer]
    files = [str(r["file"]) for r in rows if isinstance(r, dict) and r.get("file")]
    if not files:
        raise ValueError(tr("muse.ai sent no file."))
    return tr("Saved: {files}", files=", ".join(files))


def _save(*args: str, name: str = "") -> str:
    """Save into the muse.ai folder. muse-cli picks a free name itself, except
    where it is told the ``name`` to use."""
    target = save_folder()
    target.mkdir(parents=True, exist_ok=True)
    if name:
        stem = re.sub(r"[^\w.-]+", "_", name)
        target = target / f"{stem}.html"
        if target.exists():
            target = target.with_name(f"{stem} {time.strftime('%Y%m%d-%H%M%S')}.html")
    return _saved(_run([*args, "--output", str(target)], _SAVE_SECONDS))


# ----- Chats, search and messages -----


def _chat_title(chat: dict) -> str:
    title = tr("Main chat") if chat.get("thread") is False else _named(chat)
    if chat.get("archived"):
        title = tr("Archived: {title}", title=title)
    elif chat.get("pinned"):
        title = tr("Pinned: {title}", title=title)
    return f"{title}, {chat['updated']}" if chat.get("updated") else title


def _side(item: dict) -> bool:
    return item.get("thread") is not False


def _session(kind: str, said: str) -> Callable[[dict, str], object]:
    return _change(said, lambda item, _value: [f"session-{kind}", str(item["session_id"])])


def _chats() -> View:
    return View(
        tr("Chats"),
        lambda _query: [c for c in _rows(_read("threads", "--all")) if c.get("session_id")],
        _chat_title,
        (
            Action(tr("&Open chat"), lambda c, _v: Go("open", str(c["session_id"]), _named(c))),
            Action(
                tr("Re&name…"),
                _change(
                    tr("Renamed."),
                    lambda c, v: ["session-rename", "--", str(c["session_id"]), _need(v)],
                ),
                ask=tr("New name:"),
                initial=lambda c: str(c.get("title") or ""),
                when=_side,
            ),
            Action(
                tr("&Pin"),
                _session("pin", tr("Pinned.")),
                when=lambda c: _side(c) and not c.get("pinned"),
            ),
            Action(
                tr("Un&pin"),
                _session("unpin", tr("Unpinned.")),
                when=lambda c: _side(c) and bool(c.get("pinned")),
            ),
            Action(
                tr("&Archive"),
                _session("archive", tr("Archived.")),
                when=lambda c: _side(c) and not c.get("archived"),
            ),
            Action(
                tr("Take out of &archive"),
                _session("unarchive", tr("Taken out of the archive.")),
                when=lambda c: _side(c) and bool(c.get("archived")),
            ),
            Action(
                tr("&Mark as read"),
                _change(tr("Marked as read."), lambda c, _v: ["seen", str(c["session_id"])]),
            ),
            Action(
                tr("&Delete chat…"),
                _session("delete", tr("Chat deleted.")),
                confirm=tr("Delete the chat {title} from muse.ai? This cannot be undone."),
                when=_side,
            ),
        ),
    )


def _said_by(role: object) -> str:
    return tr("You") if str(role) in ("user", "message.user") else tr("Muse")


def _line(text: object, limit: int = 160) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _search() -> View:
    return View(
        tr("Search results"),
        lambda query: _rows(_read("search", "--limit", "50", "--", query), "hits"),
        lambda h: f"{_said_by(h.get('role'))}, {h.get('at') or ''}: {_line(h.get('text'))}",
        (
            Action(
                tr("&Open chat"),
                lambda h, _v: Go("open", str(h["session_id"]), _line(h.get("text"), 60)),
                when=lambda h: bool(h.get("session_id")),
            ),
            Action(
                tr("&Search again…"),
                lambda _i, value: Reload(query=_need(value)),
                ask=tr("Search muse.ai messages for:"),
                for_item=False,
            ),
        ),
        read=lambda h: str(h.get("text") or h.get("snippet") or ""),
        ask=tr("Search muse.ai messages for:"),
    )


def _messages(chat: str) -> View:
    from museai_worker import strip_widget_tokens, user_text

    def load(_query: str) -> list[dict]:
        found = _read("history", "--thread", chat, "--limit", "200", "--raw")
        rows = []
        for event in _rows(found, "chat_events"):
            body = event.get("payload")
            if not isinstance(body, dict) or event.get("event_name") not in (
                "message.user",
                "message.assistant",
            ):
                continue
            mine = event["event_name"] == "message.user"
            text = str(body.get("content") or body.get("display_text") or "")
            text = (user_text(body) if mine else strip_widget_tokens(text)).strip()
            message_id = str(body.get("message_id") or event.get("message_id") or "")
            if text and message_id:
                role = "user" if mine else "assistant"
                rows.append({"message_id": message_id, "role": role, "text": text})
        # The newest is the one a reply or a deletion is usually about.
        return rows[::-1]

    def delete(kind: str) -> Callable[[dict, str], list[str]]:
        return lambda m, _v: [f"delete-{kind}", str(m["message_id"]), "--thread", chat]

    return View(
        tr("Messages in this chat"),
        load,
        lambda m: f"{_said_by(m['role'])}: {_line(m['text'])}",
        (
            Action(
                tr("&Reply to this message"),
                lambda m, _v: Go("reply", str(m["message_id"]), _line(m["text"], 60)),
            ),
            Action(
                tr("&Delete message and its answer…"),
                _change(tr("Deleted."), delete("turn")),
                confirm=tr(
                    "Delete this message and the answer to it from muse.ai? This cannot be undone. {title}"
                ),
            ),
            Action(
                tr("Delete &only this message…"),
                _change(tr("Deleted."), delete("message")),
                confirm=tr("Delete this message from muse.ai? This cannot be undone. {title}"),
            ),
        ),
        read=lambda m: str(m["text"]),
    )


def _files(chat: str) -> View:
    def load(_query: str) -> list[dict]:
        seen: dict[str, dict] = {}
        for row in _rows(_read("files", "--limit", "200", "--thread", chat)):
            if row.get("path"):
                seen[str(row["path"])] = row
        return list(seen.values())[::-1]

    def name(row: dict) -> str:
        shown = _named({"title": row.get("label"), "name": str(row["path"]).rsplit("/", 1)[-1]})
        return f"{shown}, {row['kind']}" if row.get("kind") else shown

    return View(
        tr("Files in this chat"),
        load,
        name,
        (Action(tr("&Save to Downloads"), lambda f, _v: _save("download", str(f["path"]))),),
    )


def _activity() -> View:
    def name(row: dict) -> str:
        return ", ".join(
            part
            for part in (
                _line(row.get("title")),
                _words(row.get("status")),
                _words(row.get("date")),
            )
            if part
        )

    return View(tr("Activity"), lambda _q: _rows(_read("activity", "--limit", "200")), name)


# ----- Connected services, spaces and devices -----


def _find_link(value: object) -> str:
    if isinstance(value, str):
        return value if re.match(r"https?://", value) else ""
    parts = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return next((url for url in map(_find_link, parts) if url), "")


def _connectors() -> View:
    def load(query: str) -> list[dict]:
        rows = _rows(_read("connectors", *([f"--search={query}"] if query else [])))
        return sorted(rows, key=lambda r: (r.get("state") != "connected", _named(r).casefold()))

    def name(row: dict) -> str:
        state = (
            tr("needs signing in again") if row.get("needs_reauth") else _words(row.get("state"))
        )
        return f"{_named(row)}: {state}"

    def reconnect(row: dict, _value: str) -> object:
        service = str(row["id"])

        def link(account: str = "") -> object:
            answer = _run(
                ["connector-reconnect", service, *(["--account", account] if account else [])]
            )
            url = _find_link(answer)
            if not url:
                raise ValueError(tr("muse.ai gave no sign-in page for this service."))
            return Link(url)

        if not row.get("supports_multiple_accounts"):
            return link()
        detail = _read("connector", service)
        found = detail.get("accounts") if isinstance(detail, dict) else None
        accounts = [a for a in (found if isinstance(found, list) else []) if isinstance(a, dict)]
        accounts = [a for a in accounts if a.get("account_id")]
        if len(accounts) < 2:
            return link(str(accounts[0]["account_id"]) if accounts else "")
        return Pick(
            tr("Which account?"),
            [(_named(a), lambda a=a: link(str(a["account_id"]))) for a in accounts],  # type: ignore[misc]
        )

    def webhooks(row: dict, _value: str) -> object:
        found = _read("connector-webhooks", str(row["id"]))
        sources = found.get("sources") if isinstance(found, dict) else None
        text = _text(sources) if sources else tr("This service has no webhooks.")
        return Show(tr("Webhooks"), text)

    return View(
        tr("Connected services"),
        load,
        name,
        (
            Action(tr("&Sign in again…"), reconnect, when=lambda r: r.get("state") == "connected"),
            Action(tr("&Webhooks"), webhooks, when=lambda r: r.get("state") == "connected"),
            Action(
                tr("&Find a service…"),
                lambda _i, value: Reload(query=value.strip()),
                ask=tr("Find a service. Leave this empty to list them all:"),
                for_item=False,
            ),
        ),
        read=lambda r: _text(_read("connector", str(r["id"]))),
    )


def _spaces(chat: str) -> View:
    def slug(row: dict) -> str:
        return museai_backend._museai_id(row, "slug")

    def share(title: str, *flags: str) -> Callable[[dict, str], object]:
        return lambda s, _v: Show(title, _text(_read("space-share", slug(s), *flags)))

    def open_chat(row: dict, _value: str) -> object:
        found = _read("space-side-chat", slug(row))
        linked = found.get("side_chat_id") if isinstance(found, dict) else None
        if not linked:
            raise ValueError(tr("This Space has no side chat."))
        return Go("open", str(linked), _named(row))

    def card(_item: dict, value: str) -> object:
        return Show(tr("Template"), _text(_read("space-template", "card", "--", _need(value))))

    return View(
        tr("Spaces"),
        lambda _query: _rows(_read("spaces")),
        lambda s: ", ".join(
            part
            for part in (
                _named(s),
                _words(s.get("status")),
                tr("shared") if s.get("shared") else "",
            )
            if part
        ),
        (
            Action(
                tr("Re&name…"),
                _change(tr("Renamed."), lambda s, v: ["space-rename", "--", slug(s), _need(v)]),
                ask=tr("New name:"),
                initial=lambda s: str(s.get("name") or ""),
            ),
            Action(
                tr("&Save as a web page"),
                lambda s, _v: _save("space-export", slug(s), name=slug(s)),
            ),
            Action(tr("&Open its side chat"), open_chat),
            Action(
                tr("&Link it to the current chat"),
                _change(tr("Linked."), lambda s, _v: ["space-side-chat", slug(s), "--set", chat]),
                when=lambda _s: bool(chat),
            ),
            Action(
                tr("&Unlink its side chat"),
                _change(tr("Unlinked."), lambda s, _v: ["space-side-chat", slug(s), "--clear"]),
            ),
            Action(tr("S&haring status"), share(tr("Sharing status"))),
            Action(tr("Sharing se&ttings"), share(tr("Sharing settings"), "--settings")),
            Action(tr("Safety &review"), share(tr("Safety review"), "--review")),
            Action(
                tr("Template ta&bles"),
                lambda s, _v: Show(
                    tr("Template tables"),
                    _text(_run(["space-template", "tables", slug(s)], 130)),
                ),
            ),
            Action(
                tr("&Publish as a template…"),
                _change(tr("Published."), lambda s, _v: ["space-template", "publish", slug(s)]),
                confirm=tr("Publish {title} as a template that other people can use?"),
            ),
            Action(
                tr("&Withdraw the template…"),
                _change(tr("Withdrawn."), lambda s, _v: ["space-template", "withdraw", slug(s)]),
                confirm=tr("Withdraw the template of {title}?"),
            ),
            Action(
                tr("Look at a template from its lin&k…"),
                card,
                ask=tr("Template link:"),
                for_item=False,
            ),
        ),
    )


def _devices() -> View:
    return View(
        tr("Devices"),
        lambda _query: _rows(_read("nodes")),
        lambda n: f"{_named(n)}, {_words(n.get('platform'))}: {_words(n.get('state'))}",
        (
            Action(
                tr("Re&name…"),
                _change(
                    tr("Renamed."),
                    lambda n, v: ["node-rename", "--", str(n["node_id"]), _need(v)],
                ),
                ask=tr("New name:"),
                initial=lambda n: str(n.get("name") or ""),
                when=lambda n: bool(n.get("can_rename")),
            ),
        ),
    )


# ----- Mail and people -----


def _mail() -> View:
    def load(_query: str) -> list[dict]:
        rows: list[dict] = []
        cursor = ""
        # shortcut: the newest 10 pages; add an older-mail action when a mailbox outgrows them.
        for _page in range(10):
            found = _read("email", *([f"--cursor={cursor}"] if cursor else []))
            rows += _rows(found, "threads")
            following = found.get("next_cursor") if isinstance(found, dict) else None
            if not following or following == cursor:
                break
            cursor = str(following)
        return rows

    def letters(thread: dict) -> list[dict]:
        return _rows(_read("email-thread", str(thread["id"])))

    def read(thread: dict) -> str:
        parts = []
        for letter in letters(thread):
            files = [str(a.get("filename")) for a in letter.get("attachments") or []]
            head = spell({k: letter.get(k) for k in ("from", "to", "cc", "date", "authentication")})
            if files:
                head.append(tr("Attachments: {files}", files=", ".join(files)))
            parts.append("\n".join([*head, "", str(letter.get("text") or "")]))
        return "\n\n".join(parts)

    def save(thread: dict, _value: str) -> object:
        saved = [
            _save("email-attachment", str(letter["id"]), str(attachment["index"]))
            for letter in letters(thread)
            for attachment in letter.get("attachments") or []
        ]
        return "\n".join(saved) or tr("There are no attachments.")

    return View(
        tr("Mail"),
        load,
        lambda t: ", ".join(
            str(part) for part in (_named(t), t.get("last_from"), t.get("last_date")) if part
        ),
        (Action(tr("&Save attachments"), save),),
        read=read,
    )


def _people() -> View:
    """muse-cli's peers commands: the agents of people the user trusts."""

    def load(query: str) -> list[dict]:
        if query:
            found = _read("peers-suggestions", f"--search={query}")
            return [dict(p, _kind=tr("Suggestion")) for p in _rows(found, "people")]
        network = _read("peers")
        if not isinstance(network, dict):
            raise ValueError(tr("muse.ai returned an unreadable list."))
        if network.get("availability") == "disabled":
            raise ValueError(tr("The Trusted Network is turned off for this muse.ai."))
        if network.get("peers_error"):
            raise ValueError(_reason(str(network["peers_error"])))
        return [
            dict(row, _kind=kind)
            for kind, rows in (
                (tr("Invitation"), _rows(_read("peers-inbox"), "items")),
                (tr("Connected"), _rows(network.get("peers"), "items")),
                (tr("Suggestion"), _rows(_read("peers-suggestions"), "people")),
            )
            for row in rows
        ]

    def invite(person: dict, _value: str) -> object:
        url = _find_link(_read("peers-invite-link", str(person["invite_id"])))
        if not url:
            raise ValueError(tr("muse.ai gave no link for this invitation."))
        return Show(tr("Invitation link"), url)

    def by(command: str, key: str, said: str, label: str, confirm: str) -> Action:
        return Action(
            label,
            _change(said, lambda p, _v: [command, str(p[key])]),
            confirm=confirm,
            when=lambda p: bool(p.get(key)),
        )

    return View(
        tr("People"),
        load,
        lambda p: f"{p['_kind']}: {_named(p)}",
        (
            by(
                "peers-accept",
                "delivery_id",
                tr("Invitation accepted."),
                tr("&Accept invitation…"),
                tr("Accept the invitation from {title}? Your agents can then contact each other."),
            ),
            by(
                "peers-connect",
                "connection_id",
                tr("Connection requested."),
                tr("&Connect…"),
                tr("Connect your muse.ai with {title}?"),
            ),
            by(
                "peers-confirm",
                "relationship_generation_id",
                tr("Request confirmed."),
                tr("Con&firm request…"),
                tr("Confirm the request from {title}?"),
            ),
            Action(tr("Invitation &link"), invite, when=lambda p: bool(p.get("invite_id"))),
            Action(
                tr("&Search people…"),
                lambda _i, value: Reload(query=value.strip()),
                ask=tr("Search for a person. Leave this empty to list everyone again:"),
                for_item=False,
            ),
        ),
    )


def _travelers() -> View:
    return View(
        tr("Travelers"),
        lambda _query: _rows(_read("travelers"), "travelers"),
        lambda t: (
            _named(t)
            if _named(t) != tr("Untitled")
            else " ".join(str(t[k]) for k in ("first_name", "last_name") if t.get(k)) or _named(t)
        ),
    )


# ----- The agent itself -----


def _voices() -> View:
    def load(query: str) -> list[dict]:
        rows: list[dict] = []
        while len(rows) < 5000:
            found = _read(
                "voices",
                "--limit",
                "500",
                "--offset",
                str(len(rows)),
                *([f"--search={query}"] if query else []),
            )
            page = _rows(found, "voices")
            rows += page
            total = found.get("total") if isinstance(found, dict) else None
            if not page or not isinstance(total, int) or len(rows) >= total:
                break
        return rows

    def use(voice: dict, _value: str) -> object:
        _raw("voice.active_voice.save", {"voice_id": str(voice["id"]), "source": "settings"})
        return Reload(tr("Muse now speaks as {name}.", name=_named(voice)))

    return View(
        tr("Voices"),
        load,
        lambda v: tr("In use: {name}", name=_named(v)) if v.get("selected") else _named(v),
        (
            Action(tr("&Use this voice"), use, when=lambda v: not v.get("selected")),
            Action(
                tr("&Search voices…"),
                lambda _i, value: Reload(query=value.strip()),
                ask=tr("A name, an accent or a tone. Leave this empty to list every voice:"),
                for_item=False,
            ),
        ),
    )


def _account() -> View:
    def load(_query: str) -> list[dict]:
        status = _read("status")
        if not isinstance(status, dict):
            raise ValueError(tr("muse.ai returned an unreadable response."))
        identity = status.get("identity") if isinstance(status.get("identity"), dict) else {}
        unread = status.get("unread") if isinstance(status.get("unread"), dict) else {}
        voice = _read("voice")
        feed = _read("feed-status")
        rows = (
            (tr("Agent"), (identity or {}).get("name")),
            (tr("Chats"), status.get("sessions")),
            (tr("Unread messages"), (unread or {}).get("unread_count")),
            (tr("Voice"), voice.get("voice_name") if isinstance(voice, dict) else None),
        )
        found = [{"title": f"{label}: {value}"} for label, value in rows if value is not None]
        return found + [{"title": line} for line in spell(feed)]

    def wake(_item: dict, _value: str) -> object:
        answer = _run(["wake"])
        status = answer.get("status") if isinstance(answer, dict) else None
        if not isinstance(status, int) or not 200 <= status < 300:
            raise ValueError(tr("muse.ai's computer could not be woken."))
        return tr("Waking muse.ai's computer.")

    return View(
        tr("Account"),
        load,
        lambda row: str(row["title"]),
        (
            Action(tr("&Wake muse.ai's computer"), wake, for_item=False),
            Action(
                tr("A&vatar"),
                lambda _i, _v: Show(tr("Avatar"), _text(_read("avatar"))),
                for_item=False,
            ),
            Action(
                tr("&Download all my muse.ai data"),
                lambda _i, _v: _save("export-data"),
                for_item=False,
            ),
        ),
    )


# ----- Additions to the feed, schedules and goals windows -----


def _feed_actions() -> tuple[Action, ...]:
    def react(reaction: str) -> Callable[[dict, str], object]:
        def run(unit: dict, _value: str) -> object:
            _run(["feed-react", museai_backend._museai_id(unit, "unit_id"), reaction])
            return tr("Reaction sent.")

        return run

    def prompt() -> str:
        found = _read("feed-prompt")
        inner = found.get("prompt") if isinstance(found, dict) else None
        return str((inner or {}).get("full_prompt") or "") if isinstance(inner, dict) else ""

    def change(_item: dict, value: str) -> object:
        _raw("feed.prompt.update", {"prompt": _need(value)})
        return tr("Feed instructions saved.")

    def renew(_item: dict, _value: str) -> object:
        answer = _raw("feed.regenerate", {})
        if answer.get("already_in_progress"):
            return tr("muse.ai is already making a new feed.")
        return tr("muse.ai is making a new feed. Refresh in a few minutes.")

    return (
        Action(tr("&Love"), react("love")),
        Action(tr("Li&ke"), react("like")),
        Action(tr("Disli&ke"), react("dislike")),
        Action(tr("&Make a new feed now"), renew, for_item=False),
        Action(
            tr("Read feed &instructions"),
            lambda _i, _v: Show(tr("Feed instructions"), prompt()),
            for_item=False,
        ),
        Action(
            tr("&Change feed instructions…"),
            change,
            ask=tr("What should muse.ai put in your feed?"),
            initial=lambda _i: prompt(),
            for_item=False,
            multiline=True,
        ),
    )


def _schedule_actions() -> tuple[Action, ...]:
    def task(command: str) -> Callable[[dict, str], list[str]]:
        return lambda s, _v: [command, museai_backend._museai_id(s, "id")]

    return (
        Action(
            tr("&Pause"),
            _change(tr("Schedule paused."), task("task-pause")),
            when=lambda s: bool(s.get("pausable")) and s.get("enabled") is not False,
        ),
        Action(
            tr("R&esume"),
            _change(tr("Schedule resumed."), task("task-resume")),
            when=lambda s: bool(s.get("pausable")) and s.get("enabled") is False,
        ),
        Action(
            tr("Recent r&uns"),
            lambda s, _v: Show(
                tr("Recent runs"),
                _text(_read("task-runs", f"--job={museai_backend._museai_id(s, 'id')}"))
                or tr("Nothing recorded yet."),
            ),
        ),
        Action(
            tr("&Delete schedule…"),
            _change(tr("Schedule deleted."), task("task-delete")),
            confirm=tr("Delete the schedule {title}? This cannot be undone."),
            when=lambda s: not s.get("is_heartbeat"),
        ),
    )


def _goal_actions() -> tuple[Action, ...]:
    def activity(goal: dict, _value: str) -> object:
        goal_id = museai_backend._museai_id(goal, "goal_id", "id")
        try:
            found = _read("goal-actions", goal_id)
        except ValueError as exc:
            if "not found" not in str(exc):
                raise
            found = None
        return Show(tr("Goal activity"), _text(found) if found else tr("Nothing recorded yet."))

    return (Action(tr("&Activity"), activity),)


#: Every view beyond the ones museai_backend reads, in menu order.
VIEW_NAMES = (
    "chats",
    "search",
    "messages",
    "files",
    "activity",
    "connectors",
    "spaces",
    "devices",
    "mail",
    "people",
    "travelers",
    "voices",
    "account",
)
#: Views that need to know which chat the current tab has open.
CHAT_VIEWS = ("messages", "files", "spaces")


def open_view(name: str, chat: str = "") -> Optional[View]:
    """The view called ``name``, or None for one museai_backend reads."""
    if name in CHAT_VIEWS:
        return {"messages": _messages, "files": _files, "spaces": _spaces}[name](chat)
    build = {
        "chats": _chats,
        "search": _search,
        "activity": _activity,
        "connectors": _connectors,
        "devices": _devices,
        "mail": _mail,
        "people": _people,
        "travelers": _travelers,
        "voices": _voices,
        "account": _account,
    }.get(name)
    return build() if build else None


def extra_actions(name: str) -> tuple[Action, ...]:
    """What the feed, schedules and goals windows can do beyond their buttons."""
    build = {"feed": _feed_actions, "schedules": _schedule_actions, "goals": _goal_actions}.get(
        name
    )
    return build() if build else ()


def read_item(view: View, item: dict) -> str:
    return view.read(item) if view.read else "\n".join([view.name(item), "", _text(item)])
