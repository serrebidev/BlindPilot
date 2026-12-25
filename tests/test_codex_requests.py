"""What Codex asks for mid-turn: approvals, extra permissions, MCP questions, plans, commands."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import agent_backends
import blindpilot_app as app
import codex_requests
from backend_workers.codex_worker import CodexWorker
from test_codex_tasks import _event, _open, _run, _turn_done


def _worker(mode="default", answer=None, questions=None):
    worker = CodexWorker.__new__(CodexWorker)
    worker._permission_mode = mode
    worker.asked = []

    def ask(tool, payload, suggestions):
        worker.asked.append((tool, payload, suggestions))
        return answer

    worker._on_permission = ask
    worker._on_question = (lambda _questions: questions) if questions is not None else None
    worker._on_activity = lambda *_said: None
    worker.sent = []
    worker._send = worker.sent.append
    return worker


def _ask(worker, method, params):
    worker._handle_server_request({"id": 7, "method": method, "params": params})
    return worker.sent[-1]["result"]


COMMAND = {
    "command": "git push",
    "cwd": "/repo",
    "proposedExecpolicyAmendment": ["git", "push"],
    "availableDecisions": ["accept", "acceptForSession", "decline"],
}


@pytest.mark.parametrize(
    ("answer", "decision"),
    [
        ({"behavior": "allow"}, "accept"),
        ({"behavior": "allow", "updatedPermissions": [{}]}, "acceptForSession"),
        (
            {"behavior": "allow", "always": True},
            {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": ["git", "push"]}},
        ),
        ({"behavior": "deny", "always": True}, "decline"),
        (None, "decline"),
    ],
)
def test_a_command_can_be_allowed_once_for_the_session_or_always(answer, decision):
    worker = _worker(answer=answer)
    assert worker._ask_codex_permission({"params": COMMAND}, "command") == decision
    kinds = [row["type"] for row in worker.asked[0][2]]
    assert kinds == ["addRules", "codexAlways"]


def test_always_is_not_offered_where_codex_proposes_no_rule():
    assert codex_requests.approval_suggestions({"availableDecisions": ["accept"]}, "x") == []


def test_network_access_names_the_host_and_can_be_always_allowed():
    rule = {"action": "allow", "host": "example.com"}
    params = {
        "command": "curl example.com",
        "networkApprovalContext": {"host": "example.com", "protocol": "https"},
        "proposedNetworkPolicyAmendments": [{"action": "deny", "host": "example.com"}, rule],
    }
    tool, payload = codex_requests.approval_request(params, "command", "tester")
    assert tool == "network access to example.com"
    assert payload["network"] == "https example.com" and payload["asked by agent"] == "tester"
    always = codex_requests.approval_suggestions(params, tool)[-1]
    assert always["decision"] == {"applyNetworkPolicyAmendment": {"network_policy_amendment": rule}}


WANTED = {"network": {"enabled": True}, "fileSystem": None}


@pytest.mark.parametrize(
    ("mode", "answer", "result"),
    [
        ("default", {"behavior": "allow"}, {"permissions": {"network": {"enabled": True}}}),
        (
            "acceptEdits",
            {"behavior": "allow", "updatedPermissions": [{}]},
            {"permissions": {"network": {"enabled": True}}, "scope": "session"},
        ),
        ("default", None, {"permissions": {}}),
        ("plan", {"behavior": "allow"}, {"permissions": {}}),
        ("dontAsk", {"behavior": "allow"}, {"permissions": {}}),
        ("bypassPermissions", None, {"permissions": {"network": {"enabled": True}}}),
    ],
)
def test_extra_permissions_follow_the_mode(mode, answer, result):
    worker = _worker(mode, answer)
    asked = _ask(worker, "item/permissions/requestApproval", {"permissions": WANTED})
    assert asked == result


TOOL = {
    "mode": "form",
    "serverName": "docs",
    "message": "Run search?",
    "requestedSchema": {"type": "object", "properties": {}},
    "_meta": {
        "codex_approval_kind": "mcp_tool_call",
        "tool_title": "Search",
        "persist": ["session", "always"],
    },
}


@pytest.mark.parametrize(
    ("mode", "answer", "result"),
    [
        ("default", {"behavior": "allow"}, {"action": "accept", "content": {}}),
        (
            "default",
            {"behavior": "allow", "always": True},
            {"action": "accept", "content": {}, "_meta": {"persist": "always"}},
        ),
        ("default", {"behavior": "deny"}, {"action": "decline", "content": None}),
        ("plan", {"behavior": "allow"}, {"action": "decline", "content": None}),
        ("bypassPermissions", None, {"action": "accept", "content": {}}),
    ],
)
def test_an_mcp_tool_is_approved_through_the_permission_dialog(mode, answer, result):
    worker = _worker(mode, answer)
    assert _ask(worker, "mcpServer/elicitation/request", TOOL) == result


FORM = {
    "mode": "form",
    "serverName": "shop",
    "message": "Order",
    "requestedSchema": {
        "properties": {
            "count": {"type": "integer", "title": "How many"},
            "gift": {"type": "boolean"},
            "size": {"type": "string", "enum": ["s", "l"], "enumNames": ["Small", "Large"]},
        },
        "required": ["count"],
    },
}


def test_a_form_is_asked_as_questions_and_answered_in_the_servers_types():
    questions = codex_requests.elicitation_questions(FORM)
    assert questions[0].question == "How many" and questions[1].question == "gift (optional)"
    worker = _worker(questions=[["3"], ["No"], ["Large"]])
    assert _ask(worker, "mcpServer/elicitation/request", FORM) == {
        "action": "accept",
        "content": {"count": 3, "gift": False, "size": "l"},
    }


@pytest.mark.parametrize("answers", [None, [[], [], []], [["three"], [], []], [["1.5"], [], []]])
def test_a_form_missing_or_mistyping_an_answer_is_not_sent(answers):
    assert codex_requests.elicitation_result(FORM, answers)["action"] == "cancel"


@pytest.mark.parametrize(
    ("url", "answer", "opens"),
    [
        ("https://example.com/sign-in", {"behavior": "allow"}, True),
        ("https://example.com/sign-in", {"behavior": "deny"}, False),
        ("file:///C:/Windows/system32/calc.exe", {"behavior": "allow"}, False),
    ],
)
def test_a_page_opens_only_when_allowed_and_only_on_the_web(monkeypatch, url, answer, opens):
    opened = []
    monkeypatch.setattr("backend_workers.codex_worker.webbrowser.open", opened.append)
    worker = _worker(answer=answer)
    result = _ask(worker, "mcpServer/elicitation/request", {"mode": "url", "url": url})
    assert opened == ([url] if opens else [])
    assert result["action"] == ("accept" if opens else "decline")


@pytest.mark.parametrize(
    ("method", "result"),
    [
        ("item/permissions/requestApproval", {"permissions": {}}),
        ("mcpServer/elicitation/request", {"action": "cancel", "content": None}),
        ("item/commandExecution/requestApproval", {"decision": "decline"}),
    ],
)
def test_a_request_nobody_is_there_to_answer_is_refused_in_its_own_shape(method, result):
    assert agent_backends._declined_request({"id": 1, "method": method})["result"] == result


def test_a_denied_step_is_kept_and_handed_back_as_codex_reads_it():
    params = {
        "threadId": "denied-thread",
        "turnId": "u",
        "reviewId": "r",
        "startedAtMs": 5,
        "review": {"status": "denied", "riskLevel": "high", "rationale": "risky"},
        "action": {"type": "applyPatch", "filePaths": ["a"]},
    }
    codex_requests.remember_denial(params, "Denied: a")
    codex_requests.remember_denial({**params, "review": {"status": "approved"}}, "no")
    [row] = codex_requests.denials("denied-thread")
    assert row["line"] == "Denied: a"
    assert row["event"]["action"] == {"type": "apply_patch", "file_paths": ["a"]}
    assert row["event"]["risk_level"] == "high" and row["event"]["turn_id"] == "u"
    codex_requests.forget_denial("denied-thread", row)
    assert codex_requests.denials("denied-thread") == []


# ----- plan mode, commands, undo -----


def _turn(proc, *events, planning=False):
    resume = proc._asked("thread/resume")
    result = {"thread": {"id": "t"}, "model": "gpt", "reasoningEffort": "low"}
    if planning:
        result["collaborationMode"] = {"mode": "plan"}
    yield json.dumps({"id": resume["id"], "result": result})
    start = proc._asked("turn/start")
    yield json.dumps({"id": start["id"], "result": {"turn": {"id": "u"}}})
    yield from events
    yield _turn_done("u")


def test_plan_mode_is_codexs_own_and_its_plan_is_kept_for_approval(monkeypatch):
    plan = {"type": "plan", "id": "p", "text": "1. Do it"}
    proc, _said, complete, failed = _run(
        monkeypatch, lambda p: _turn(p, _event("item/completed", turnId="u", item=plan))
    )
    assert not failed and complete == ["1. Do it"]
    sent = proc.sent("turn/start")[0]["params"]["collaborationMode"]
    assert sent["mode"] == "plan"
    assert sent["settings"] == {
        "model": "gpt",
        "reasoning_effort": "low",
        "developer_instructions": None,
    }


@pytest.mark.parametrize("planning", [True, False])
def test_default_mode_is_sent_only_to_a_conversation_that_was_planning(monkeypatch, planning):
    monkeypatch.setattr(agent_backends, "CODEX_PLANNING", set())
    monkeypatch.setattr(
        CodexWorker,
        "_permission_mode",
        property(lambda _s: "default", lambda _s, _v: None),
        raising=False,
    )
    proc, _said, _complete, failed = _run(
        monkeypatch,
        lambda p: _turn(
            p,
            _event("item/agentMessage/delta", turnId="u", itemId="a", delta="ok"),
            planning=planning,
        ),
    )
    assert not failed
    sent = proc.sent("turn/start")[0]["params"].get("collaborationMode")
    assert (sent or {}).get("mode") == ("default" if planning else None)


def test_a_permission_profile_replaces_the_sandbox(monkeypatch):
    proc, _said, _complete, _failed = _run(
        monkeypatch,
        lambda p: _turn(p, _event("item/agentMessage/delta", turnId="u", itemId="a", delta="ok")),
        profile=":read-only",
    )
    assert proc.sent("thread/resume")[0]["params"] == {"threadId": "t", "excludeTurns": True}
    sent = proc.sent("turn/start")[0]["params"]
    assert sent["permissions"] == ":read-only"
    assert "sandbox" not in sent and "sandboxPolicy" not in sent


def test_added_folders_stay_out_of_a_read_only_plan(monkeypatch):
    proc, _said, _complete, failed = _run(
        monkeypatch,
        lambda p: _turn(p, _event("item/agentMessage/delta", turnId="u", itemId="a", delta="ok")),
        additional_dirs=("C:\\other",),
    )
    assert not failed
    assert "writableRoots" not in proc.sent("turn/start")[0]["params"]["sandboxPolicy"]


def test_added_folders_become_writable_roots_of_a_writable_sandbox(monkeypatch):
    monkeypatch.setattr(
        CodexWorker,
        "_permission_mode",
        property(lambda _s: "default", lambda _s, _v: None),
        raising=False,
    )
    proc, _said, _complete, failed = _run(
        monkeypatch,
        lambda p: _turn(p, _event("item/agentMessage/delta", turnId="u", itemId="a", delta="ok")),
        additional_dirs=("C:\\other",),
    )
    assert not failed
    sandbox = proc.sent("turn/start")[0]["params"]["sandboxPolicy"]
    assert sandbox["type"] == "workspaceWrite"
    assert sandbox["writableRoots"] == ["C:\\other"]


def test_a_shell_command_answers_with_what_it_printed(monkeypatch):
    def play(proc):
        yield from _open(proc)
        asked = proc._asked("thread/shellCommand")
        assert asked["params"] == {"threadId": "t", "command": "dir"}
        yield json.dumps({"id": asked["id"], "result": {}})
        yield _event("turn/started", turn={"id": "s"})
        item = {
            "type": "commandExecution",
            "id": "c",
            "command": "dir",
            "aggregatedOutput": "a.txt\n",
            "exitCode": 1,
        }
        yield _event("item/completed", turnId="s", item=item)
        yield _turn_done("s")

    _proc, _said, complete, failed = _run(
        monkeypatch, play, request=("thread/shellCommand", {"command": "dir"})
    )
    assert not failed and complete == ["```\na.txt\n```\n\nExit code 1"]


def test_undo_lists_each_message_by_its_turn():
    turns = [
        {
            "id": "two",
            "items": [
                {"type": "userMessage", "content": [{"type": "text", "text": "Second\nask"}]},
                {"type": "agentMessage", "text": "answer"},
            ],
        },
        {"id": "one", "items": []},
        "noise",
    ]
    assert app.codex_turn_rows(turns) == [
        ("two", "Second ask", "Second\nask"),
        ("one", "A step with no message of yours", ""),
    ]


def test_undo_restores_the_retained_history_and_keeps_a_draft():
    def ask(method, _params, _timeout):
        return {"turnsBackwardsCursor": "retained"} if method == "thread/revert" else {}

    def pages(method, params, _timeout):
        assert method == "thread/turns/list" and params["cursor"] == "retained"
        return [{"id": "kept", "items": [{"type": "agentMessage", "text": "Retained answer"}]}]

    ask.pages = pages
    restored = []
    tab = SimpleNamespace(
        tab_title="Codex title",
        prompt=SimpleNamespace(GetValue=lambda: "draft", SetFocus=lambda: None),
        restore_history=lambda entry, turns: restored.append((entry, turns)),
        _announce=lambda _message: None,
        _change_codex_thread=lambda change, done: done(change(ask)),
    )
    app.SessionPanel._undo_codex_turn(tab, "thread", "discard", "Old prompt")
    [(entry, [retained])] = restored
    assert entry.title == "Codex title" and entry.session_id == "thread"
    assert retained.turn_id == "kept" and retained.response == "Retained answer"
