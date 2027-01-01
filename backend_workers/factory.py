"""Lazy selection and construction of one backend worker per turn."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from importlib import import_module
from typing import Any, Callable, cast

import backend_gate
from localization import tr

from .contract import (
    _UNSET,
    AntigravityOptions,
    ClaudeOptions,
    CodexOptions,
    CommandcodeOptions,
    CopilotOptions,
    FreebuffOptions,
    GeminiOptions,
    HermesOptions,
    MuseAiOptions,
    MuseOptions,
    OpencodeOptions,
    Worker,
    WorkerCapabilities,
    WorkerOptions,
    WorkerRequest,
)


@dataclass(frozen=True)
class _WorkerSpec:
    module: str
    name: str
    options: type
    capabilities: WorkerCapabilities = WorkerCapabilities()


_WORKERS = {
    "claude": _WorkerSpec("claude_worker", "ClaudeWorker", ClaudeOptions, WorkerCapabilities(True)),
    "codex": _WorkerSpec("backend_workers.codex_worker", "CodexWorker", CodexOptions),
    "freebuff": _WorkerSpec("backend_workers.freebuff_worker", "FreebuffWorker", FreebuffOptions),
    "opencode": _WorkerSpec("backend_workers.opencode_worker", "OpencodeWorker", OpencodeOptions),
    "hermes": _WorkerSpec("hermes_worker", "HermesWorker", HermesOptions),
    "muse": _WorkerSpec("muse_worker", "MuseWorker", MuseOptions),
    "museai": _WorkerSpec("museai_worker", "MuseAiWorker", MuseAiOptions),
    "commandcode": _WorkerSpec("commandcode_worker", "CommandcodeWorker", CommandcodeOptions),
    "gemini": _WorkerSpec("google_worker", "GeminiWorker", GeminiOptions),
    "antigravity": _WorkerSpec("google_worker", "AntigravityWorker", AntigravityOptions),
    "copilot": _WorkerSpec("copilot_backend", "CopilotWorker", CopilotOptions),
}


def worker_capabilities(backend: str) -> WorkerCapabilities:
    """Capabilities known without importing a provider implementation."""
    try:
        return _WORKERS[backend].capabilities
    except KeyError:
        raise KeyError(f"no worker for backend {backend!r}") from None


def worker_options(backend: str, values: Mapping[str, object]) -> WorkerOptions:
    """Construct the selected backend's typed options without loading its worker."""
    try:
        options_type = _WORKERS[backend].options
    except KeyError:
        raise KeyError(f"no worker for backend {backend!r}") from None
    return cast(WorkerOptions, options_type(**values))


def worker_type(backend: str) -> Callable:
    """Load only the selected implementation."""
    try:
        spec = _WORKERS[backend]
    except KeyError:
        raise KeyError(f"no worker for backend {backend!r}") from None
    return cast(Callable, getattr(import_module(spec.module), spec.name))


def create_worker(backend: str, request: WorkerRequest) -> Worker:
    """Return a configured, unstarted worker for the exact backend requested."""
    try:
        spec = _WORKERS[backend]
    except KeyError:
        raise KeyError(f"no worker for backend {backend!r}") from None
    if type(request.options) is not spec.options:
        raise TypeError(
            f"{backend} requires {spec.options.__name__}, got {type(request.options).__name__}"
        )
    options = {
        field.name: getattr(request.options, field.name) for field in fields(request.options)
    }
    if backend == "codex" and options["plan_account"] is _UNSET:
        del options["plan_account"]
    callbacks = request.callbacks
    kwargs = {
        "model": request.model,
        "effort": request.effort,
        "on_session": callbacks.on_session,
        "on_started": callbacks.on_started,
        "on_activity": callbacks.on_activity,
        "on_complete": callbacks.on_complete,
        "on_failed": callbacks.on_failed,
        "on_done": callbacks.on_done,
        "on_question": callbacks.on_question,
        "on_permission": callbacks.on_permission,
        "on_subagent": callbacks.on_subagent,
        **options,
    }
    if backend == "claude":
        kwargs["on_unsolicited"] = callbacks.on_unsolicited
        kwargs["on_suggestion"] = callbacks.on_suggestion
        kwargs["on_tasks"] = callbacks.on_tasks
        kwargs["on_remote"] = callbacks.on_remote
    elif backend == "copilot":
        kwargs["on_tasks"] = callbacks.on_tasks
    worker = worker_type(backend)(
        request.prompt,
        request.session_id,
        request.cwd,
        request.permission_mode,
        **kwargs,
    )
    if backend in ("codex", "freebuff", "opencode"):
        if callbacks.on_tasks is not None:
            worker.on_tasks = callbacks.on_tasks
        if callbacks.on_remote is not None:
            worker.on_remote = callbacks.on_remote
    _wait_for_updates(backend, worker, callbacks.on_activity, callbacks.on_done)
    return cast(Worker, worker)


def _wait_for_updates(
    backend: str, worker: Any, say: Callable[[str, str], None], done: Callable[[], None]
) -> None:
    """Have the turn wait, on its own thread, while this agent is being updated."""
    run = worker.run

    def explain() -> None:
        import agent_backends

        label = agent_backends.backend_label(backend)
        say("notice", tr("Updating {label} first. Your message is sent after.", label=label))

    def waited() -> None:
        with backend_gate.turn(
            backend,
            explain,
            lambda: bool(getattr(worker, "_cancelled", False)),
        ):
            if getattr(worker, "_cancelled", False):
                done()
            else:
                run()

    worker.run = waited
