"""What opencode 2.6.7 does, measured against a stand-in model in December 2026."""

import agent_backends
import opencode2
from test_opencode2 import _Server, _event, _turn

RUN = _event("session.execution.started")
DONE = _event("session.execution.succeeded")


def _delta(text, message="m1"):
    return _event("session.text.delta", assistantMessageID=message, ordinal=0, delta=text)


def _ended(text, message="m1"):
    return _event("session.text.ended", assistantMessageID=message, ordinal=0, text=text)


def test_the_answer_is_spoken_while_it_is_written_and_before_the_tool(monkeypatch):
    events = [
        RUN,
        _delta("First one. And"),
        _delta(" a second"),
        _event("session.tool.input.started", id="t1", name="grep"),
        _event("session.tool.called", id="t1", input={"path": "C:/project", "pattern": "needle"}),
        _ended("First one. And a second"),
        DONE,
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["activity"] == [
        ("assistant", "First one."),
        ("assistant", " And a second"),
        ("tool", "Searching: needle"),
    ]
    assert seen["complete"] == ["First one. And a second"]


def test_default_mode_asks_and_the_reason_for_a_no_reaches_the_model(monkeypatch):
    asked = []

    def answer(tool, details, suggestions):
        asked.append((tool, details))
        return {"behavior": "deny", "message": "The user denied shell. They said: not now"}

    events = [
        RUN,
        _event("permission.asked", id="per_1", action="shell", resources=["rm x"], save=["*"]),
        DONE,
    ]
    seen, server, _worker = _turn(events, monkeypatch, on_permission=answer)
    assert asked == [("shell", {"command": "rm x"})]
    assert server.sent("POST", "/api/session/ses_2/permission/per_1/reply") == {
        "decision": "reject",
        "message": "The user denied shell. They said: not now",
    }
    assert seen["activity"] == []


def test_yes_is_for_this_once_and_an_edit_shows_its_change(monkeypatch):
    asked = []
    files = {"files": [{"file": "a.txt", "patch": "+hi"}]}
    events = [
        RUN,
        _event("permission.asked", id="per_1", action="edit", resources=["a.txt"], metadata=files),
        DONE,
    ]
    _seen, server, _worker = _turn(
        events,
        monkeypatch,
        on_permission=lambda *args: asked.append(args) or {"behavior": "allow"},
    )
    assert asked == [("edit", {"for": "a.txt", "changes": "+hi"}, [])]
    reply = server.sent("POST", "/api/session/ses_2/permission/per_1/reply")
    assert reply == {"decision": "once"}


def test_a_subagents_own_subagent_can_ask_and_is_waited_for(monkeypatch):
    events = [
        RUN,
        _event("session.created", session="ses_c", parentID="ses_2", title="Outer"),
        _event("session.created", session="ses_g", parentID="ses_c", title="Inner"),
        _event("permission.asked", session="ses_g", id="per_9", action="shell", resources=["x"]),
        _event("session.execution.succeeded", session="ses_c"),
        DONE,
        _event("session.execution.succeeded", session="ses_g"),
        _event("session.execution.started", session="ses_c"),
        _event("session.execution.succeeded", session="ses_c"),
        RUN,
        _ended("All of it."),
        DONE,
    ]
    seen, server, _worker = _turn(events, monkeypatch, permission_mode="bypassPermissions")
    assert server.sent("POST", "/api/session/ses_g/permission/per_9/reply")
    assert seen["complete"] == ["All of it."]
    outer = [report[2] for report in seen["subagent"] if report[0] == "ses_c"]
    assert outer == ["running", "completed", "running", "completed"]


def test_a_subagent_given_more_work_is_followed_again(monkeypatch):
    events = [
        RUN,
        _event("session.tool.input.started", id="t1", name="subagent"),
        _event(
            "session.tool.called", id="t1", input={"sessionID": "ses_old", "description": "More"}
        ),
        _event("permission.asked", session="ses_old", id="per_3", action="read", resources=[]),
        _event("session.execution.succeeded", session="ses_old"),
        DONE,
    ]
    seen, server, _worker = _turn(events, monkeypatch, permission_mode="auto")
    assert server.sent("POST", "/api/session/ses_old/permission/per_3/reply")
    assert seen["subagent"][0][:3] == ("ses_old", "More", "running")


def test_a_conversation_opencode_no_longer_has_starts_afresh(monkeypatch):
    server = _Server()

    def gone():
        raise OSError("Session not found: ses_gone")

    server.replies[("GET", "/api/session/ses_gone")] = gone
    seen, _server, worker = _turn(
        [RUN, _ended("Hello."), DONE], monkeypatch, server=server, session_id="ses_gone"
    )
    assert seen["complete"] == ["Hello."] and seen["session"] == ["ses_2"]
    assert worker.session_replaced and worker.lost_session
    assert "no longer has this conversation" in seen["activity"][0][1]


def test_a_retry_says_why_and_a_full_conversation_says_it_is_shortened(monkeypatch):
    events = [
        RUN,
        _event("session.retry.scheduled", attempt=2, error={"message": "slow down"}),
        _event("session.compaction.started", reason="auto"),
        _event("session.compaction.ended", reason="auto", text="..."),
        DONE,
    ]
    seen, _server, _worker = _turn(events, monkeypatch)
    assert seen["activity"] == [
        ("tool", "opencode is retrying (attempt 2): slow down"),
        ("notice", "The conversation is nearly full. opencode is summarizing it."),
    ]


def test_the_context_size_and_window_reach_the_tab(monkeypatch):
    tokens = {"input": 700, "output": 5, "cache": {"read": 200, "write": 100}}
    server = _Server()
    events = [RUN, _event("session.step.ended", tokens=tokens), DONE]
    path = "/api/experimental/session/ses_2/context/usage"
    server.replies[("GET", path)] = {"data": {"window": {"limit": 5000}}}
    _seen, _server, worker = _turn(events, monkeypatch, server=server)
    assert worker.context_tokens == (1000, 5000)


def test_files_go_with_a_slash_command(monkeypatch, tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("words", encoding="utf-8")
    _seen, server, _worker = _turn(
        [RUN, DONE],
        monkeypatch,
        prompt="/review it",
        commands=[("review", "")],
        attachments=[str(note)],
    )
    sent = server.sent("POST", "/api/session/ses_2/command")
    assert sent["name"] == "review" and sent["text"] == "it" and len(sent["files"]) == 1


def test_a_folder_is_waited_for_until_it_has_agents(monkeypatch):
    server = _Server()
    answers = iter([[], [], [{"id": "build"}]])
    server.replies[("GET", "/api/agent")] = lambda: {"data": next(answers)}
    monkeypatch.setattr(agent_backends.time, "sleep", lambda _s: None)
    agent_backends.opencode2_load_location(server, "/work")
    assert next(answers, None) is None


def test_prompt_tokens_survive_a_missing_cache():
    assert opencode2.prompt_tokens({"input": 5}) == 5
    assert opencode2.prompt_tokens(None) == 0
