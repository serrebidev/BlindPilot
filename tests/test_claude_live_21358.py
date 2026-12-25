"""What driving Claude Code 2.1.358 showed on 2026-12-25, kept from coming back."""

from __future__ import annotations

from dataclasses import replace

import pytest

import blindpilot_app as app
import claude_session as cs
import claude_worker as cw
import limit_resume
from tests.test_claude_session import WANTS, _Proc, _settle
from tests.test_claude_stream_resilience import ANSWER, RESULT, _drive, _FakeProc, _line

UI_STATUS = {"type": "system", "subtype": "ui_status", "plugin": "ponytail", "text": None}


def _turn(*events, **options):
    activity, completed, failures, raised, finished = _drive(
        _FakeProc(iter([_line(event) for event in events])), **options
    )
    assert finished and not raised
    return activity, completed, failures


def _api_error(text):
    return [
        {
            "type": "assistant",
            "error": "rate_limit",
            "message": {"model": "<synthetic>", "content": [{"type": "text", "text": text}]},
        },
        {"type": "result", "is_error": True, "result": text},
    ]


# ----- the held process -----


@pytest.mark.parametrize(
    "event",
    [
        UI_STATUS,
        {"type": "system", "subtype": "hook_response"},
        {"type": "system", "subtype": "task_notification", "task_id": "t"},
        {"type": "rate_limit_event"},
    ],
)
def test_what_is_said_in_passing_does_not_start_a_turn_that_never_ends(event):
    session = cs.ClaudeSession(_Proc(), WANTS)
    woken = []
    session.set_idle_sink(lambda: woken.append(1))
    session._deliver(event)
    session.set_idle_sink(lambda: woken.append(1))
    assert woken == []
    session._deliver({"type": "system", "subtype": "init"})
    assert woken == [1]
    assert session.attach().get(timeout=1) == event, "and it is still there to be read"


@pytest.mark.parametrize("change", [{"api_key": "sk-other"}, {"api_key": ""}, {"chrome": False}])
def test_a_process_is_not_kept_when_who_pays_or_chrome_changes(change):
    wants = replace(WANTS, session_id="s1", api_key="sk-first")
    session = cs.ClaudeSession(_Proc(), wants)
    assert session.can_serve(wants)
    assert not session.can_serve(replace(wants, **change))


def test_plan_mode_is_asked_for_again_after_an_approved_plan_left_it(monkeypatch):
    proc = _Proc()
    session = cs.ClaudeSession(proc, replace(WANTS, permission_mode="plan"))
    session.attach()
    proc.stdout.feed({"type": "system", "subtype": "status", "permissionMode": "default"})
    assert _settle(lambda: session.wants.permission_mode == "default")
    asked = []
    monkeypatch.setattr(
        session, "send_control", lambda kind, **k: asked.append((kind, k)) or {"subtype": "success"}
    )
    assert session.set_permission_mode("plan")
    assert asked == [("set_permission_mode", {"mode": "plan"})]


@pytest.mark.parametrize(
    "line",
    [
        '"%dp0%\\bin\\claude.exe"   %*',
        '"%~dp0bin\\claude.exe" %*',
        '"%CLAUDE_HERE%\\claude.exe" %*',
    ],
)
def test_the_program_behind_a_cmd_wrapper_is_started_itself(line, tmp_path, monkeypatch):
    if cs.os.name != "nt":
        pytest.skip("cmd wrappers are a Windows thing")
    program = tmp_path / "bin" / "claude.exe"
    program.parent.mkdir()
    program.write_bytes(b"")
    monkeypatch.setenv("CLAUDE_HERE", str(program.parent))
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f"@echo off\n{line}\n")
    assert cs._past_wrapper(str(wrapper)) == str(program)
    program.unlink()
    assert cs._past_wrapper(str(wrapper)) == str(wrapper)


# ----- failures -----


def test_a_failed_request_is_heard_once_as_the_failure_it_is():
    text = "There's an issue with the selected model (claude-nope-9)."
    activity, completed, failures = _turn(*_api_error(text))
    assert (activity, completed, failures) == ([], [], [text])


def test_a_failure_after_an_answer_is_heard_once_and_keeps_the_answer():
    activity, completed, failures = _turn(ANSWER, *_api_error("Overloaded"))
    assert activity == [("assistant", "the answer"), ("notice", "Overloaded")]
    assert (completed, failures) == (["the answer"], [])


def test_an_error_the_result_does_not_repeat_is_still_read():
    activity, completed, _failures = _turn(_api_error("Something odd")[0], RESULT)
    assert activity == [("assistant", "Something odd")]
    assert completed == ["Something odd"]


def test_a_conversation_that_is_gone_is_named_as_the_reason():
    missing = {
        "type": "result",
        "subtype": "error_during_execution",
        "is_error": True,
        "errors": ["No conversation found with session ID: 1"],
        "startup_failure_reason": "resume_target_not_found",
    }
    _activity, _completed, failures = _turn(missing)
    assert failures == [
        "No conversation found with session ID: 1. Start a new conversation to go on."
    ]


def test_a_rejected_api_key_does_not_send_anyone_to_sign_in():
    _a, _c, failures = _turn(*_api_error("Invalid API key"), api_key="sk-ant-bad")
    assert failures == [cw.API_KEY_HINT]
    _a, _c, failures = _turn(*_api_error("Invalid API key"))
    assert failures == [cw.AUTH_HINT]


@pytest.mark.parametrize(
    "message, waits, switches",
    [
        ("You've hit your session limit · resets 1pm", True, True),
        ("You’ve hit your Opus weekly limit · resets Dec 28", True, True),
        ("You've hit your monthly spend limit", False, True),
        ("You've hit your fast limit", False, False),
        ("You have reached your context limit", False, False),
    ],
)
def test_claudes_own_words_for_a_limit_are_known(message, waits, switches):
    assert limit_resume.is_usage_limit_failure(message) is waits
    assert limit_resume.credit_exhausted(message) is switches


def test_compacting_says_it_worked_rather_than_that_nothing_was_said():
    activity, completed, failures = _turn(
        {
            "type": "system",
            "subtype": "compact_boundary",
            "compact_metadata": {"pre_tokens": 86571, "post_tokens": 16593},
        },
        RESULT,
    )
    assert activity == [("notice", "Conversation compacted from 86,571 to 16,593 tokens")]
    assert (completed, failures) == ([""], [])


def test_the_current_model_is_read_out_of_its_backticks():
    assert app._parse_current_model("Current model: `Opus 5.6 (default)`\n") == ("Opus 5.6", "")


# ----- tools -----


def test_a_command_the_system_refused_is_not_called_refused_by_claude():
    event = {"tool_result_meta": [{"id": "t", "permission_decision": {"decision": "accept"}}]}
    assert not cw._was_refused(event, "t", "EACCES: permission denied")
    event["tool_result_meta"][0]["permission_decision"]["decision"] = "reject"
    assert cw._was_refused(event, "t", "This command requires approval")
    # An older CLI, with only the words.
    assert not cw._was_refused({}, "t", "Exit code 126\n./x: Permission denied")
    assert cw._was_refused({}, "t", "Permission to use Bash has been denied.")


def test_a_subagents_report_is_read_without_the_frame_around_it():
    framed = (
        "[Subagent hand-back] The text below is the final report. The report follows:\n It ran."
    )
    activity, _completed, _failures = _turn(
        {
            "type": "user",
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": "t", "content": framed}]
            },
            "tool_use_result": {"agentId": "a", "content": [{"type": "text", "text": "It ran."}]},
        },
        ANSWER,
        RESULT,
    )
    assert activity[0] == ("result", "It ran.")


def test_a_command_run_by_an_agent_reports_to_that_agents_row():
    reports = []
    _turn(
        {"type": "system", "subtype": "task_started", "task_id": "a", "description": "/review"},
        {
            "type": "assistant",
            "parent_tool_use_id": "forked-command-code-review",
            "agent_id": "a",
            "message": {"content": [{"type": "text", "text": "Looking."}]},
        },
        ANSWER,
        RESULT,
        on_subagent=lambda *report: reports.append(report),
    )
    assert {report[0] for report in reports} == {"a"}


def test_a_cli_too_old_for_thinking_text_is_asked_without_it(monkeypatch):
    monkeypatch.setattr(cs, "thinking_display", True)
    assert not cw.ClaudeWorker._retry_without_thinking_display("something else")
    assert cw.ClaudeWorker._retry_without_thinking_display(
        "error: unknown option '--thinking-display'"
    )
    assert "--thinking-display" not in cs.build_command("claude", WANTS, "stdio")
