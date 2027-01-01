"""Keeps a turn and an update of the same agent from running at once.

npm replaces an agent's files in place. A turn started halfway through that
finds no executable, and on Windows a running turn makes the update fail.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Iterator

_changed = threading.Condition()
_turns: dict[str, int] = {}
_updating = ""


def updating() -> str:
    """The agent being updated now, or an empty string."""
    return _updating


def in_turn(backend: str) -> bool:
    with _changed:
        return bool(_turns.get(backend))


@contextmanager
def turn(
    backend: str,
    on_wait: Callable[[], None] = lambda: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Iterator[None]:
    """Hold off updates of `backend`, after letting one that runs finish."""
    with _changed:
        waits = _updating == backend
    if waits:
        on_wait()
    with _changed:
        while _updating == backend and not cancelled():
            _changed.wait(0.2)
        _turns[backend] = _turns.get(backend, 0) + 1
    try:
        yield
    finally:
        with _changed:
            _turns[backend] -= 1
            _changed.notify_all()


@contextmanager
def update(backend: str, only_if_free: bool = False) -> Iterator[bool]:
    """One update at a time. Yields False, holding nothing, if a turn is running
    and `only_if_free` was asked."""
    global _updating
    with _changed:
        while _updating or (not only_if_free and _turns.get(backend)):
            _changed.wait()
        free = not (only_if_free and _turns.get(backend))
        if free:
            _updating = backend
    try:
        yield free
    finally:
        if free:
            with _changed:
                _updating = ""
                _changed.notify_all()
