"""Claude owns its timers. Keep the owning subscription process available for them."""

from __future__ import annotations

import re
import threading
import time
import weakref
from localization import tr

TOOLS = {"ScheduleWakeup", "CronCreate", "CronDelete", "Monitor"}
_lock = threading.Lock()
_slots: weakref.WeakSet[Waits] = weakref.WeakSet()


class Waits:
    def __init__(self) -> None:
        self.checks: dict[str, tuple[float, str]] = {}
        self.until = 0.0
        self.status = ""

    def record(self, name: str, params: dict, result: str) -> None:
        now = time.monotonic()
        if name == "CronDelete":
            self.checks.pop(str(params.get("id")), None)
        elif name == "ScheduleWakeup":
            self.checks.pop("loop", None)
            delay = params.get("delaySeconds")
            if not params.get("stop") and isinstance(delay, (int, float)):
                delay = max(60, min(3600, delay))
                when = time.strftime("%H:%M", time.localtime(time.time() + delay))
                self.checks["loop"] = (
                    now + delay + 600,
                    tr("Scheduled check at {when}", when=when),
                )
        elif len(self.checks) < 50:
            if name == "CronCreate":
                match = re.search(r"\btask\s+([\w-]+)", result, re.I)
                key = match[1] if match else result[:100]
                label = tr("Scheduled check ({cron})", cron=params.get("cron", ""))
            else:
                key = "watch:" + str(params.get("description", ""))[:100]
                label = tr("Watching {what}", what=key[6:])
            self.checks[key] = (now + 7 * 86400, label)

    def reserve(self, remote: bool, hours: int, limit: int) -> str:
        now = time.monotonic()
        self.checks = {k: v for k, v in self.checks.items() if v[0] > now}
        deadline = max((v[0] for v in self.checks.values()), default=0.0)
        parts = [v[1] for v in list(self.checks.values())[:3]]
        if remote:
            # Never keep a remote bridge online past its chosen window for a timer.
            deadline = now + hours * 3600 if hours else 0.0
            if hours:
                when = time.strftime("%H:%M", time.localtime(time.time() + hours * 3600))
                parts.insert(0, tr("Remote Control online until {when}", when=when))
        with _lock:
            self.until = 0.0
            self.status = ""
            if not deadline:
                return ""
            if sum(other.until > now for other in _slots) >= limit:
                return tr(
                    "Claude tab limit reached. This tab will not stay open for checks or Remote Control."
                )
            _slots.add(self)
            self.until = deadline
            self.status = ". ".join(parts) + "."
            return self.status


def peer_message(event: dict) -> str:
    origin = event.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") != "peer":
        return ""
    body = origin.get("body")
    if not isinstance(body, str) or not body.strip():
        return ""
    name = " ".join(str(origin.get("name") or tr("another Claude session")).split())[:100]
    return tr("From {name}: {body}", name=name, body=body.strip())
