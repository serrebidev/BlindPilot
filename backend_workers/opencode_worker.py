"""Provider-specific turn worker; shared lifecycle stays in agent_backends."""

from __future__ import annotations

from typing import Optional

import agent_backends as ab
from agent_backends import OpencodeServer, _TurnWorker
from backend_workers.opencode2_turn import Opencode2Turn
from localization import tr


class OpencodeWorker(_TurnWorker, Opencode2Turn):
    """Run one opencode 2 turn against the shared headless server.

    The turn itself lives in ``Opencode2Turn``; this class owns the worker
    lifecycle: setup, steering, stopping, and finishing.
    """

    _backend = ab.BACKEND_OPENCODE

    # Every route this worker calls names the session, so a turn that has not
    # got one yet carries the empty string rather than None.
    _session_id: str

    def _setup(self) -> None:
        self._session_id = self._session_id or ""
        self._server: Optional[OpencodeServer] = None
        self._stream: object = None
        # Resolved once the turn starts. Working out whether a model offers the
        # chosen effort can mean reading opencode's catalog, and a message can
        # be steered into a running turn from the window's own thread.
        self._variant = ""
        self._emitted: set[str] = set()
        self._answer: list[str] = []
        # Child sessions the subagent tool started for this conversation, with
        # where each stands. A child shares the event stream too.
        self._children: dict[str, str] = {}
        # Tool names by call id, whether the run began, the messages this
        # turn's stream saw queued, and whether this turn declined a
        # permission or a question.
        self._v2_tools = {}
        self._v2_running = False
        self._v2_inbox = set()
        self._v2_declined = False
        self._v2_texts = {}
        # Read by the window when the turn ends.
        self.context_tokens = None
        self.session_replaced = False
        self.lost_session = False

    # ----- what the window drives -----

    def steer(self, text: str) -> bool:
        """Add a message to the turn that is already running.

        opencode admits a prompt sent mid-turn and hands it to the model at the
        next step, which is exactly what steering means here.

        Answers from what this worker already knows and sends on a thread of
        its own, because this is called from the window's thread: a request
        waited on there is a window that stops answering the screen reader.
        Whether the turn is still accepting input is the question being asked,
        and that is known here; a message opencode then refuses is rare enough
        to belong in the transcript rather than in a frozen window.
        """
        if not self.accepting_input() or not self._session_id or self._server is None:
            return False
        self._v2_steer(text)
        return True

    def cancel(self) -> None:
        self._cancelled = True
        self._accepting_input.clear()
        if self._server is not None:
            self._v2_interrupt()
        # Closing the event stream is what unblocks the run loop. The server
        # itself is shared, and stays up for the next turn.
        self._close_stream()

    def _teardown(self) -> None:
        self._close_stream()

    def _close_stream(self) -> None:
        stream = self._stream
        if stream is not None:
            try:
                stream.close()  # type: ignore[attr-defined]
            except Exception:
                pass

    # ----- the turn -----

    def _do_run(self) -> None:
        try:
            self._server = ab.opencode_server()
        except OSError as exc:
            self._fail(ab.opencode_error_text(exc, tr("opencode's server could not be started.")))
            return
        if self._compact and not self._session_id:
            self._fail(tr("There is no opencode conversation to compact yet"))
            return
        # Effort levels are per model in opencode, and it rejects one the model
        # does not define, so the pooled choice from the picker is checked
        # against the model this turn will use.
        if self._effort:
            model = self._model or ab.opencode_default_model(self._cwd)
            if self._effort in ab.opencode_model_efforts(model, self._cwd):
                self._variant = self._effort
        self._v2_run()

    def _as_command(self) -> Optional[tuple[str, str]]:
        """(command, arguments) if the prompt names one of opencode's commands.

        opencode's commands are prompt templates its server expands — the text
        "/init" sent as a message is just those five characters, and would be
        answered rather than run. Anything it does not recognise stays an
        ordinary message, so a sentence that happens to start with a slash is
        not swallowed.
        """
        text = self._prompt.strip()
        if not text.startswith("/"):
            return None
        # Split on any whitespace, not a space: a command sent with attached
        # files has their paths on the lines after it.
        parts = text[1:].split(None, 1)
        if not parts:
            return None
        name, arguments = parts[0], parts[1] if len(parts) > 1 else ""
        known = {command for command, _description in ab.opencode_commands(self._cwd)}
        return (name, arguments.strip()) if name in known else None

    def _finish(self) -> None:
        if self._settled.is_set():
            return
        self._settled.set()
        if self._compact:
            # A compaction produces no answer of its own, so say what happened
            # rather than finishing in silence.
            self._on_complete(tr("Conversation compacted."))
        else:
            # opencode writes an answer as one text part per step, and a step
            # boundary is a paragraph boundary — run together they read as one
            # sentence that was never written.
            self._on_complete("\n\n".join(self._answer).strip())
