"""Track Claude Code's subscription billing signals for Fable turns."""

import math
import re
import time

WINDOW = "seven_day_overage_included"
_overage_until: float | None = None
_weekly: tuple[float | None, float | None] | None = None


def is_fable(model: object) -> bool:
    return isinstance(model, str) and bool(re.search(r"\bfable\b", model, re.IGNORECASE))


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def on_credits() -> bool:
    until = _overage_until
    return until is not None and time.time() < until


def weekly_window() -> tuple[float | None, float | None] | None:
    window = _weekly
    if window is not None and (window[1] is None or window[1] > time.time()):
        return window
    return None


def remember(info: dict) -> bool:
    """Return whether this report says the current request is using credits."""
    global _overage_until, _weekly
    windows = info.get("unifiedWindows")
    weekly = windows.get(WINDOW) if isinstance(windows, dict) else None
    if not isinstance(weekly, dict) and info.get("rateLimitType") == WINDOW:
        weekly = info
    if isinstance(weekly, dict):
        fraction = _number(weekly.get("utilization"))
        resets = _number(weekly.get("resetsAt"))
        _weekly = (None if fraction is None else fraction * 100, resets)
    using_credits = info.get("isUsingOverage")
    if using_credits is True:
        resets = _number(info.get("resetsAt"))
        _overage_until = resets if resets is not None and resets > time.time() else math.inf
    elif using_credits is False:
        _overage_until = None
    return using_credits is True
