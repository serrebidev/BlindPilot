"""One turn against opencode 2's server, for ``OpencodeWorker``.

opencode 2 narrates a turn through ``session.*`` events instead of opencode
1's message parts: a block of the answer ends with ``session.text.ended``
carrying its whole text, a tool is named by ``session.tool.input.started``
and run by ``session.tool.called``, and the turn ends with
``session.execution.succeeded``, ``.failed`` or ``.interrupted``. Questions
arrive as forms. The shapes are the ones opencode 2.5.1's published OpenAPI
document gives; ``opencode2`` holds the translation.

This is a mixin so the worker class, its callbacks and its lifecycle stay the
one ``OpencodeWorker``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

import agent_backends as ab
import opencode2
from markdown_rows import SentenceStreamer
from localization import tr


# The events that end a run, one way or another.
_ENDINGS = frozenset(
    (
        "session.execution.succeeded",
        "session.execution.failed",
        "session.execution.interrupted",
        "session.idle",
        "session.compaction.ended",
        "session.compaction.failed",
    )
)


class Opencode2Turn:
    """The opencode 2 half of ``OpencodeWorker``.

    Every attribute used here is set by ``_TurnWorker`` or by
    ``OpencodeWorker._setup``; the annotations are for the type checker.
    """

    _server: Any
    _session_id: str
    _cwd: str
    _prompt: str
    _model: str
    _variant: str
    _permission_mode: str
    _compact: bool
    _attachments: list
    _cancelled: bool
    _children: dict[str, str]
    _emitted: set[str]
    _answer: list[str]
    _on_activity: Any
    _on_subagent: Any
    _on_question: Any
    _on_permission: Any
    _on_session: Any
    _on_started: Any
    _accepting_input: Any
    _settled: Any
    _stream: object

    _v2_tools: dict[str, str]
    _v2_running: bool
    _v2_inbox: set[str]
    _v2_declined: bool
    _v2_texts: dict[str, list]
    context_tokens: Optional[tuple[int, int]]
    session_replaced: bool
    lost_session: bool

    if TYPE_CHECKING:
        # Provided by _TurnWorker and OpencodeWorker. Declared only for the
        # type checker: defined here at run time they would shadow the real
        # ones in the method resolution order.
        def _fail(self, message: str) -> None: ...

        def _finish(self) -> None: ...

        def _as_command(self) -> Optional[tuple[str, str]]: ...

    # ----- requests -----

    def _v2_session_path(self, session: str = "") -> str:
        return f"/api/session/{ab._path_part(session or self._session_id)}"

    def _v2_prompt_body(self, text: str, with_attachments: bool = True) -> dict:
        """The message as ``POST /api/session/{id}/prompt`` takes it."""
        files: list[dict] = []
        named: list[str] = []
        if with_attachments:
            for path in self._attachments:
                attachment = opencode2.file_attachment(ab._opencode_file_part(path))
                if attachment is not None:
                    files.append(attachment)
                elif str(path or "").strip():
                    named.append(str(path).strip())
        if named:
            listing = "\n".join(named)
            text = (
                f"{text}\n\nAttached files (please read them):\n{listing}"
                if text
                else f"Attached files (please read them):\n{listing}"
            )
        body: dict = {"text": text}
        if files:
            body["files"] = files
        return body

    def _v2_model(self) -> Optional[dict]:
        """The model and effort this turn asks for, if it asks for one."""
        model = self._model or ""
        if not model and self._variant:
            # An effort alone still has to name the model it applies to.
            model = ab.opencode_default_model(self._cwd)
        return opencode2.model_ref(model, self._variant)

    def _v2_agents(self) -> set[str]:
        listed = self._server.request(
            "GET", "/api/agent", params=opencode2.location(self._cwd), timeout=60
        )
        found = opencode2.data(listed)
        return {
            str(agent.get("id"))
            for agent in (found if isinstance(found, list) else [])
            if isinstance(agent, dict) and agent.get("id") and agent.get("mode") != "subagent"
        }

    def _v2_open_session(self) -> None:
        """Create the conversation, or bring a resumed one up to date.

        opencode 2 keeps the model and agent on the conversation rather than
        on each message, so a resumed conversation is switched to whatever
        this turn asks for. No permission rules are sent: the names opencode
        2 gives its permissions are not in its published API, and a rule
        that names the wrong one would quietly allow or forbid the wrong
        thing. Each request is answered by mode as it arrives instead.
        """
        server = self._server
        ab.opencode2_load_location(server, self._cwd)
        plan = self._permission_mode == "plan"
        if plan and "plan" not in self._v2_agents():
            raise OSError(
                tr(
                    "This opencode has no plan agent, so plan mode cannot be used. "
                    "Choose another permission mode."
                )
            )
        ref = self._v2_model()
        if not self._session_id:
            body: dict = {"location": {"directory": self._cwd}} if self._cwd else {}
            if ref is not None:
                body["model"] = ref
            if plan:
                body["agent"] = "plan"
            created = opencode2.data(server.request("POST", "/api/session", body=body, timeout=120))
            session_id = created.get("id") if isinstance(created, dict) else None
            if not session_id:
                raise OSError(tr("opencode did not return a conversation id"))
            self._session_id = str(session_id)
            return
        if ref is not None:
            server.request(
                "POST", f"{self._v2_session_path()}/model", body={"model": ref}, timeout=60
            )
        info = opencode2.data(server.request("GET", self._v2_session_path(), timeout=60))
        current = str(info.get("agent") or "") if isinstance(info, dict) else ""
        wanted = ""
        if plan and current != "plan":
            wanted = "plan"
        elif not plan and current == "plan":
            # Leaving plan mode: back to opencode's building agent.
            agents = self._v2_agents() - {"plan"}
            wanted = "build" if "build" in agents else ""
            if not wanted:
                self._on_activity(
                    "notice", tr("opencode has no build agent to return to; still using plan.")
                )
        if wanted:
            server.request(
                "POST", f"{self._v2_session_path()}/agent", body={"agent": wanted}, timeout=60
            )

    def _v2_start(self) -> None:
        """Send this turn's message, command or compaction."""
        command = None if self._compact else self._as_command()
        if self._compact:
            self._server.request("POST", f"{self._v2_session_path()}/compact", body={}, timeout=120)
        elif command is not None:
            name, arguments = command
            body = self._v2_prompt_body(arguments)
            self._server.request(
                "POST",
                f"{self._v2_session_path()}/command",
                body={"name": name, **body},
                timeout=120,
            )
        else:
            self._server.request(
                "POST",
                f"{self._v2_session_path()}/prompt",
                body=self._v2_prompt_body(self._prompt),
                timeout=120,
            )

    def _v2_steer(self, text: str) -> None:
        """Send a message into the running turn, from a thread of its own."""
        server, path = self._server, f"{self._v2_session_path()}/prompt"
        body = {**self._v2_prompt_body(text, with_attachments=False), "delivery": "steer"}

        def deliver() -> None:
            try:
                server.request("POST", path, body=body, timeout=60)
            except (OSError, ValueError) as exc:
                if not self._cancelled:
                    detail = ab.opencode_error_text(exc, tr("the request failed"))
                    self._on_activity(
                        "tool",
                        tr("opencode did not take the steering message: {detail}", detail=detail),
                    )

        ab.threading.Thread(target=deliver, daemon=True).start()

    def _v2_interrupt(self) -> None:
        server = self._server
        for child, status in list(self._children.items()):
            if status != ab.SUBAGENT_RUNNING:
                continue
            try:
                server.request("POST", f"{self._v2_session_path(child)}/interrupt", timeout=10)
            except (OSError, ValueError):
                pass
        if self._session_id:
            try:
                server.request("POST", f"{self._v2_session_path()}/interrupt", timeout=30)
            except (OSError, ValueError):
                pass

    # ----- the turn -----

    def _v2_run(self) -> None:
        # Subscribing before anything is sent is what makes the first words of
        # the answer part of this turn. The stream covers every location.
        try:
            self._stream = self._server.open("GET", "/api/event", timeout=None)
        except (OSError, ValueError) as exc:
            self._fail(ab.opencode_error_text(exc, tr("Could not follow opencode's progress.")))
            return
        try:
            problem = ""
            try:
                self._v2_open_session()
            except (OSError, ValueError) as exc:
                problem = ab.opencode_error_text(
                    exc, tr("Could not start an opencode conversation.")
                )
            if problem.startswith("Session not found") and self._session_id:
                # Deleted, or in another database: every later message to it
                # would fail the same way.
                self.lost_session = True
                if self._compact:
                    problem = tr("opencode no longer has this conversation. Nothing was compacted.")
                else:
                    self._session_id, problem = "", ""
                    self.session_replaced = True
                    self._on_activity(
                        "notice",
                        tr(
                            "opencode no longer has this conversation. Starting a new one, which "
                            "does not know what was said before."
                        ),
                    )
                    self._v2_open_session()
        except (OSError, ValueError) as exc:
            problem = ab.opencode_error_text(exc, tr("Could not start an opencode conversation."))
        if problem:
            self._fail(problem)
            return
        self._on_session(self._session_id)
        # Stop pressed while the conversation was being opened had nothing to
        # interrupt yet, and opencode runs on alone whatever it is sent.
        if self._cancelled:
            return
        try:
            self._v2_start()
        except (OSError, ValueError) as exc:
            self._fail(ab.opencode_error_text(exc, tr("opencode would not accept the message.")))
            return
        if self._cancelled:
            self._v2_interrupt()
            return
        self._accepting_input.set()
        self._on_started()
        self._v2_read_events()

    def _v2_read_events(self) -> None:
        stream = self._stream
        assert stream is not None
        try:
            for raw in stream:  # type: ignore[attr-defined]
                if self._cancelled:
                    return
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                parsed = opencode2.parse_event(line)
                if parsed is None:
                    continue
                kind, body = parsed
                if self._v2_event(kind, body):
                    return
        except Exception as exc:
            # Deliberately broad: Stop closes the connection from another
            # thread mid-read.
            if not self._cancelled:
                self._fail(ab.opencode_error_text(exc, tr("opencode's event stream ended")))
            return
        finally:
            self._accepting_input.clear()
        if not self._cancelled:
            self._fail(tr("opencode closed the connection before the turn finished"))

    def _v2_event(self, kind: str, body: dict) -> bool:
        """Handle one event. True when the turn is over."""
        session = opencode2.event_session(kind, body)
        if kind == "session.created":
            # A subagent can start its own, and its requests need answers too.
            parent = body.get("parentID")
            if session and parent and (parent == self._session_id or parent in self._children):
                self._v2_child_started(session, body)
            return False
        if session in self._children:
            self._v2_child_event(session, kind, body)
            return False
        if not session or session != self._session_id:
            return False
        if kind in _ENDINGS and not self._v2_running:
            # The stream is subscribed to before anything is sent, so the end
            # of the run before this one can still be on it: a Stop that has
            # only just been acted on ends the last run after the next one
            # was asked for. Only a run seen starting here is this turn's.
            return False
        if kind in ("session.execution.started", "session.compaction.started"):
            self._v2_running = True
            if kind == "session.compaction.started" and not self._compact:
                self._on_activity(
                    "notice", tr("The conversation is nearly full. opencode is summarizing it.")
                )
        elif kind == "session.inbox.enqueued":
            self._v2_inbox.add(str(body.get("inboxID") or ""))
        elif kind == "session.inbox.delivered":
            # Sent into a run already going, the message starts no run of its
            # own; its delivery is what says this turn is under way.
            if str(body.get("inboxID") or "") in self._v2_inbox:
                self._v2_running = True
        elif kind == "session.text.delta":
            self._v2_text(body, str(body.get("delta") or ""))
        elif kind == "session.text.ended":
            text = str(body.get("text") or "").strip()
            key = f"text:{body.get('assistantMessageID')}:{body.get('ordinal')}"
            if text and key not in self._emitted:
                self._emitted.add(key)
                self._answer.append(text)
                if key in self._v2_texts:
                    # The whole text settles it, had a piece not arrived.
                    whole, heard = str(body["text"]), self._v2_texts[key][1]
                    if whole.startswith(heard):
                        self._v2_text(body, whole[len(heard) :], ended=True)
                    self._v2_flush_text()
                else:
                    self._on_activity("assistant", text)
        elif kind == "session.reasoning.ended":
            text = str(body.get("text") or "").strip()
            key = f"reasoning:{body.get('assistantMessageID')}:{body.get('ordinal')}"
            if text and key not in self._emitted:
                self._emitted.add(key)
                self._on_activity("thinking", text)
        elif kind == "session.tool.input.started":
            self._v2_tools[str(body.get("id") or "")] = str(body.get("name") or tr("tool"))
        elif kind == "session.tool.called":
            name = self._v2_tools.get(str(body.get("id") or ""), tr("tool"))
            # What was said before the tool is read before it.
            self._v2_flush_text()
            self._v2_child_resumed(name, body.get("input"))
            if name != "question":
                self._on_activity("tool", ab._opencode_tool_label(name, body.get("input")))
        elif kind == "session.step.ended":
            used = opencode2.prompt_tokens(body.get("tokens"))
            if used:
                self.context_tokens = (used, 0)
        elif kind == "session.tool.success":
            output = opencode2.tool_output(body.get("content"))
            if output:
                self._on_activity("result", output)
        elif kind == "session.tool.failed":
            name = self._v2_tools.get(str(body.get("id") or ""), tr("tool"))
            self._on_activity(
                "result", opencode2.error_text(body.get("error"), tr("{name} failed", name=name))
            )
        elif kind == "session.retry.scheduled":
            reason = opencode2.error_text(body.get("error"), "")
            line = tr("opencode is retrying (attempt {attempt})", attempt=body.get("attempt") or 1)
            self._on_activity("tool", f"{line}: {reason}" if reason else line)
        elif kind == "permission.asked":
            self._v2_permission(body)
        elif kind == "form.created":
            self._v2_form(body.get("form"))
        elif kind == "session.compaction.failed" and self._compact:
            self._fail(opencode2.error_text(body.get("error"), tr("opencode could not compact")))
            return True
        elif kind == "session.compaction.ended" and self._compact:
            self._finish()
            return True
        elif kind in ("session.execution.succeeded", "session.idle"):
            if any(status == ab.SUBAGENT_RUNNING for status in self._children.values()):
                # opencode 2's subagents work in the background: the run that
                # started one can end first, and the subagent's result then
                # starts another run of this conversation to report it. The
                # turn is that whole exchange, so it waits for that run.
                self._v2_running = False
                return False
            self._v2_context_window()
            self._finish()
            return True
        elif kind == "session.execution.failed":
            self._fail(opencode2.execution_error(body.get("error")))
            return True
        elif kind == "session.execution.interrupted":
            reason = str(body.get("reason") or "")
            if reason == "superseded":
                # A steering message restarted the run; the turn goes on.
                return False
            if self._cancelled:
                return True
            if reason == "user" and self._v2_declined:
                # Declining a permission or a question is, to opencode 2, the
                # person stopping the run: it ends the turn there rather than
                # carrying on without. That is the answer it was given, not a
                # failure, and the decline itself was already spoken.
                self._on_activity("notice", tr("opencode ended the turn there."))
                self._finish()
                return True
            self._fail(
                tr("opencode stopped the turn ({reason})", reason=reason or tr("interrupted"))
            )
            return True
        return False

    def _v2_text(self, body: dict, delta: str, ended: bool = False) -> None:
        """Speak the answer a sentence at a time while it is written."""
        key = f"text:{body.get('assistantMessageID')}:{body.get('ordinal')}"
        if key in self._emitted and not ended:
            return
        if key not in self._v2_texts:
            self._v2_flush_text()
            streamer = SentenceStreamer(lambda text: self._on_activity("assistant", text))
            self._v2_texts[key] = [streamer, ""]
        self._v2_texts[key][0].feed(delta)
        self._v2_texts[key][1] += delta

    def _v2_flush_text(self) -> None:
        for streamer, _heard in self._v2_texts.values():
            streamer.flush()

    def _v2_context_window(self) -> None:
        """How large the model's window is, which the event stream does not say."""
        if self.context_tokens is None:
            return
        try:
            usage = opencode2.data(
                self._server.request(
                    "GET",
                    f"/api/experimental/session/{ab._path_part(self._session_id)}/context/usage",
                    timeout=3,
                )
            )
            window = usage.get("window") if isinstance(usage, dict) else None
            limit = window.get("limit") if isinstance(window, dict) else None
        except (OSError, ValueError):
            return
        if isinstance(limit, int):
            self.context_tokens = (self.context_tokens[0], limit)

    # ----- agents the task tool started -----

    def _v2_child_started(self, child: str, body: dict) -> None:
        self._children[child] = ab.SUBAGENT_RUNNING
        name = ab.subagent_line(body.get("title") or body.get("agent"), 80)
        self._on_subagent(child, name or tr("Subagent"), ab.SUBAGENT_RUNNING, "")

    def _v2_child_resumed(self, tool: str, arguments: object) -> None:
        """Follow a subagent that is sent more work: it is not created again."""
        if tool != "subagent" or not isinstance(arguments, dict):
            return
        child = str(arguments.get("sessionID") or "")
        if child and child != self._session_id and child not in self._children:
            self._v2_child_started(child, {"title": arguments.get("description")})

    def _v2_child_event(self, child: str, kind: str, body: dict) -> None:
        if kind == "session.execution.started":
            if self._children[child] != ab.SUBAGENT_RUNNING:
                # Another round, such as reading what its own subagent found.
                self._children[child] = ab.SUBAGENT_RUNNING
                self._on_subagent(child, "", ab.SUBAGENT_RUNNING, tr("Working again"))
        elif kind == "session.text.ended":
            text = ab.subagent_line(body.get("text"))
            key = f"text:{body.get('assistantMessageID')}:{body.get('ordinal')}"
            if text and key not in self._emitted:
                self._emitted.add(key)
                self._on_subagent(child, "", "", text)
        elif kind == "session.tool.input.started":
            self._v2_tools[str(body.get("id") or "")] = str(body.get("name") or tr("tool"))
        elif kind == "session.tool.called":
            name = self._v2_tools.get(str(body.get("id") or ""), tr("tool"))
            self._v2_child_resumed(name, body.get("input"))
            self._on_subagent(child, "", "", ab._opencode_tool_label(name, body.get("input")))
        elif kind == "permission.asked":
            # A subagent asks its permissions on the same stream.
            self._v2_permission(body)
        elif kind == "form.created":
            self._v2_form(body.get("form"))
        else:
            status = {
                "session.execution.succeeded": ab.SUBAGENT_COMPLETED,
                "session.execution.failed": ab.SUBAGENT_FAILED,
                "session.execution.interrupted": ab.SUBAGENT_STOPPED,
            }.get(kind)
            if status and self._children.get(child) != status:
                self._children[child] = status
                detail = opencode2.error_text(body.get("error"), "") if body.get("error") else ""
                self._on_subagent(child, "", status, detail or ab.subagent_finished_line(status))

    # ----- permissions and questions -----

    def _v2_send(self, method: str, path: str, body: Optional[dict], is_question: bool) -> bool:
        try:
            self._server.request(method, path, body=body, timeout=30)
            return True
        except (OSError, ValueError) as exc:
            problem = ab.opencode_error_text(
                exc,
                tr("opencode would not accept a question")
                if is_question
                else tr("opencode would not accept a permission request"),
            )
        # Unanswered, the turn waits for an answer that is never coming.
        self._on_activity(
            "notice",
            tr("Could not answer a question: {problem}", problem=problem)
            if is_question
            else tr("Could not answer a permission request: {problem}", problem=problem),
        )
        return False

    def _v2_permission(self, body: dict) -> None:
        """Answer a permission request the way the chosen mode says to."""
        request_id = str(body.get("id") or "")
        owner = str(body.get("sessionID") or self._session_id)
        if not request_id:
            return
        action = str(body.get("action") or "")
        mode = self._permission_mode
        reason, by_person = "", False
        if mode in ("bypassPermissions", "auto"):
            # Never "always": opencode 2 saves that for the whole project, and
            # it would go on allowing in the stricter modes and in opencode itself.
            reply = "once"
        elif mode == "acceptEdits" and action in ("edit", "write", "patch"):
            reply = "once"
        elif mode in ("default", "acceptEdits") and self._on_permission is not None:
            tool, details = opencode2.permission_details(body)
            try:
                asked = self._on_permission(tool, details, [])
            except Exception:  # noqa: BLE001 - an unanswered request would hang the turn
                asked = {}
            asked = asked if isinstance(asked, dict) else {}
            reply = "once" if asked.get("behavior") == "allow" else "reject"
            reason, by_person = str(asked.get("message") or ""), True
        else:
            reply = "reject"
        if reply == "reject" and not reason:
            # A bare rejection ends the whole turn; one with a reason is read by
            # the model, which goes on without the tool.
            reason = "The permission mode does not allow this. Continue without it."
        answered = self._v2_send(
            "POST",
            f"{self._v2_session_path(owner)}/permission/{ab._path_part(request_id)}/reply",
            {"decision": reply, "message": reason} if reply == "reject" else {"decision": reply},
            is_question=False,
        )
        if answered and reply == "reject":
            self._v2_declined = True
            if by_person:
                # The person was asked, and heard their own answer.
                return
            self._on_activity(
                "tool",
                tr("Declined {action} — the permission mode does not allow it", action=action)
                if action
                else tr("Declined a request — the permission mode does not allow it"),
            )

    def _v2_form(self, form: object) -> None:
        """Put a form's fields to the person as questions, and send the answers."""
        if not isinstance(form, dict) or not form.get("id"):
            return
        owner = str(form.get("sessionID") or self._session_id)
        path = f"{self._v2_session_path(owner)}/form/{ab._path_part(str(form['id']))}"
        asked = opencode2.form_questions(form)
        answers = self._on_question(asked) if (asked and self._on_question) else None
        if asked:
            self._on_activity("tool", ab.questions.question_summary(asked, answers))
        if answers is None:
            if self._v2_send("DELETE", path, None, is_question=True):
                self._v2_declined = True
            return
        self._v2_send(
            "POST",
            f"{path}/reply",
            {"answer": opencode2.form_answer(form, answers)},
            is_question=True,
        )
