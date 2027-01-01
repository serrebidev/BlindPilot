"""Keeps every installed agent at its newest version, without being asked.

Services refuse new models to an old agent and word that as a limit of the
account, so an agent nobody updates stops working for no visible reason.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

import agent_backends
import backend_gate
import installers
from app_updater import version_tuple
from backend_updates import BackendUpdateService, BackendUpdateState
from localization import tr

CONFIG_KEY = "update_agents_automatically"
FIRST_CHECK_MS, CHECK_MS = 15 * 1000, 60 * 1000
EVERY_SECONDS = 6 * 60 * 60
# Another program can hold an agent's files for a moment, so one failure is not said yet.
TRIES = 3

_log = logging.getLogger("blindpilot")
# Asked for by a turn whose model was refused; the next look takes these first.
_wanted: set[str] = set()


def want(backend: str) -> None:
    """Look for an update of this agent at the next check, not hours later."""
    _wanted.add(backend)


def enabled(cfg: dict) -> bool:
    return cfg.get(CONFIG_KEY) is not False


def _installed(backend: str) -> Optional[str]:
    return agent_backends.find_backend_cli(backend)


class Runner:
    """Updates what is due, one agent at a time, on a thread of its own."""

    def __init__(
        self,
        load: Callable[[], dict],
        report: Callable[[str], None],
        updated: Callable[[str], None] = lambda _backend: None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._load, self._report, self._updated, self._now = load, report, updated, now
        self._service = BackendUpdateService()
        self._busy = threading.Lock()
        self._due_at: dict[str, float] = {}
        self._failures: dict[str, int] = {}

    def check(self) -> None:
        if _wanted or any(self._due(backend) for backend in agent_backends.BACKENDS):
            threading.Thread(target=self.run, name="agent-updates", daemon=True).start()

    def _due(self, backend: str) -> bool:
        return self._now() >= self._due_at.get(backend, 0.0)

    def run(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            for backend in agent_backends.BACKENDS:
                if not enabled(self._load()):
                    return
                if backend in _wanted or self._due(backend):
                    self._look(backend)
        finally:
            self._busy.release()

    def _look(self, backend: str) -> None:
        """Update one agent, or leave it due when something is using it."""
        try:
            done = self._update(backend)
        except Exception:
            _log.exception("updating %s failed", backend)
            done = False
        if done is None:
            return
        _wanted.discard(backend)
        if done:
            self._failures[backend] = 0
        else:
            self._failures[backend] = self._failures.get(backend, 0) + 1
            if self._failures[backend] < TRIES:
                return
            if self._failures[backend] == TRIES:
                self._report(
                    tr(
                        "{label} could not be updated. Open Manage Backends to update it and read why.",
                        label=agent_backends.backend_label(backend),
                    )
                )
        self._due_at[backend] = self._now() + EVERY_SECONDS

    def _update(self, backend: str) -> bool | None:
        """True when it is current, False when it failed, None when it has to wait."""
        if backend_gate.in_turn(backend) or _on_a_call(backend):
            return None
        binary = _installed(backend)
        if binary is None or installers.updated_by_system(binary):
            return True
        found = self._service.check(backend, force=True)
        if found.source == "npm" and found.state is BackendUpdateState.CURRENT:
            return True
        # One that cannot say its version is broken, and updating it is the repair.
        if found.state is BackendUpdateState.FAILED and found.installed_version:
            # Nearly always no connection; look again later.
            _log.info("no update check for %s: %s", backend, found.failure_reason)
            return True
        before = found.installed_version or ""
        lines: list[str] = []
        updated = installers.update_backend(backend, lines.append, only_if_free=True)
        if updated is None:
            return None
        if not updated:
            _log.warning("updating %s failed: %s", backend, " | ".join(lines[-12:]))
            return False
        binary = _installed(backend) or binary
        after = ".".join(map(str, version_tuple(installers._executable_version(binary))))
        if version_tuple(after) > version_tuple(before):
            _log.info("updated %s from %s to %s", backend, before, after)
            self._updated(backend)
            self._report(
                tr(
                    "{label} was updated to {version}.",
                    label=agent_backends.backend_label(backend),
                    version=after,
                )
            )
        elif found.state is BackendUpdateState.UPDATE_AVAILABLE:
            _log.warning("%s is still %s after its update", backend, before)
            return False
        return True


def _on_a_call(backend: str) -> bool:
    import museai_call

    return backend == agent_backends.BACKEND_MUSEAI and museai_call.engine_running()
