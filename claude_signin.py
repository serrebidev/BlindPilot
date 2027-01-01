"""When the Claude Code sign-in ends: a warning before, one explanation after.

`claude auth status --text` (2.1.318 and later) names the days it can end on.
Using Claude Code does not put them off; signing in again does. Modelled on
The Chat Place's signin.py (TheIdeaPlace/AIChat, MIT).
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date
from typing import Callable, Optional

import agent_backends
from claude_session import _find_claude
from localization import tr

CONFIG_KEY = "claude_sign_in_warned"
FIRST_CHECK_MS, CHECK_MS = 30 * 1000, 60 * 60 * 1000
WARN_DAYS = 5
# Tabs that stop this close together stopped for the same sign-in.
_TOGETHER_SECONDS = 120.0

_ENDS = re.compile(r"^\s*Sign-in ends:([^(\n]*)", re.MULTILINE)
# Not "Anthropic profile login expired", which signing in does not repair.
_RAN_OUT = re.compile(
    r"(?<!profile )\blogin (?:has )?(?:expired|reached its time limit)\b", re.IGNORECASE
)
_ended_lock = threading.Lock()
_ended_at: Optional[float] = None


def warning(text: str, today: date) -> str:
    """The sentence to say for what `auth status --text` printed, or ""."""
    found = _ENDS.search(text)
    if not found:
        return ""
    try:
        days = sorted(map(date.fromisoformat, re.findall(r"\d{4}-\d\d-\d\d", found[1])))
    except ValueError:
        return ""
    soon = "any day now" in found[1] or "may have ended" in found[1]
    if not soon and not days:
        return ""
    again = tr("To sign in again, run claude auth login in a terminal.")
    if soon or days[0] <= today:
        return f"{tr('Your Claude Code sign-in could end any day now.')} {again}"
    if (days[0] - today).days > WARN_DAYS:
        return ""
    if days[0] == days[-1]:
        said = tr("Your Claude Code sign-in ends on {day}.", day=_day(days[0]))
    else:
        said = tr(
            "Your Claude Code sign-in ends between {first} and {last}.",
            first=_day(days[0]),
            last=_day(days[-1]),
        )
    return f"{said} {again}"


def _day(when: date) -> str:
    return (
        tr("{day} January", day=when.day),
        tr("{day} February", day=when.day),
        tr("{day} March", day=when.day),
        tr("{day} April", day=when.day),
        tr("{day} May", day=when.day),
        tr("{day} June", day=when.day),
        tr("{day} July", day=when.day),
        tr("{day} August", day=when.day),
        tr("{day} September", day=when.day),
        tr("{day} October", day=when.day),
        tr("{day} November", day=when.day),
        tr("{day} December", day=when.day),
    )[when.month - 1]


def ran_out(text: str) -> bool:
    """Whether a turn's error says the sign-in has ended."""
    return bool(_RAN_OUT.search(text))


def ended_message() -> str:
    """Why this turn stopped; tabs that stop with it do not explain again."""
    global _ended_at
    with _ended_lock:
        now, before = time.monotonic(), _ended_at
        _ended_at = now
    if before is not None and now - before < _TOGETHER_SECONDS:
        return tr("This tab stopped too, because the Claude Code sign-in has ended.")
    return tr(
        "Your Claude Code sign-in has ended. Run claude auth login in a terminal, "
        "then send your message again."
    )


class Runner:
    """Looks once a day, on a thread of its own, and warns at most once a day."""

    def __init__(
        self,
        load: Callable[[], dict],
        save: Callable[[dict], bool],
        report: Callable[[str], None],
        today: Callable[[], date] = date.today,
    ) -> None:
        self._load, self._save, self._report, self._today = load, save, report, today
        self._looked: Optional[date] = None

    def check(self) -> None:
        today = self._today()
        if self._looked != today:
            self._looked = today
            threading.Thread(
                target=self.run, args=(today,), name="claude-sign-in", daemon=True
            ).start()

    def run(self, today: date) -> None:
        if self._load().get(CONFIG_KEY) == today.isoformat():
            return
        binary = _find_claude()
        if binary is None:
            return
        status = agent_backends.claude_auth_status(binary, None)
        if status.get("loggedIn") is not True or status.get("authMethod") != "claude.ai":
            return
        _code, text = agent_backends._probe_backend(binary, ["auth", "status", "--text"], 20)
        said = warning(text, today)
        if said:
            self._save({CONFIG_KEY: today.isoformat()})
            self._report(said)
