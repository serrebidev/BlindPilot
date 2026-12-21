"""Banked Codex resets and wait-and-resume when a usage limit stops a turn."""

from __future__ import annotations

import time

import pytest

import agent_backends
import limit_resume


def _result(available: int, rows=None, windows=None) -> dict:
    return {
        "rateLimits": windows,
        "rateLimitResetCredits": {
            "availableCount": available,
            "credits": rows if rows is not None else [],
        },
    }


def test_banked_count_and_rows_come_from_the_answer():
    rows = [
        {
            "id": "RateLimitResetCredit_1",
            "status": "available",
            "grantedAt": 1781654400,
            "expiresAt": 1784246400,
            "title": "Rate-limit reset",
        }
    ]
    result = _result(2, rows=rows)
    assert agent_backends._codex_banked_count(result) == 2
    assert agent_backends._codex_banked_credits(result) == rows


def test_no_banked_credits_means_no_line_in_the_report():
    assert agent_backends._codex_banked_lines(_result(0)) == []
    assert agent_backends._codex_banked_lines({}) == []
    assert agent_backends._codex_banked_lines(None) == []


def test_banked_lines_name_the_count_and_expiry():
    result = _result(
        1,
        rows=[
            {
                "id": "x",
                "grantedAt": 1781654400,
                "expiresAt": 1784246400,
                "title": "Rate-limit reset",
            }
        ],
    )
    lines = agent_backends._codex_banked_lines(result)
    assert lines[0].startswith("Banked resets: 1 available")
    assert "/usage reset" in lines[0]
    assert any("Rate-limit reset" in line for line in lines[1:])


def test_usage_lines_carry_windows_then_banked(monkeypatch):
    monkeypatch.setattr(
        agent_backends,
        "_codex_usage_result",
        lambda _binary, _timeout: _result(
            1,
            windows={
                "limitName": None,
                "primary": {"usedPercent": 5, "windowDurationMins": 300, "resetsAt": 1788858356},
                "secondary": None,
            },
        ),
    )
    lines = agent_backends._codex_usage_lines("codex", 20)
    assert lines[0].startswith("Five-hour limit")
    assert lines[1].startswith("Banked resets: 1 available")


def test_consume_asks_the_app_server_and_returns_the_outcome(monkeypatch):
    seen = {}

    def fake_call(_binary, _timeout, method, params):
        seen["method"] = method
        seen["params"] = params
        return {"outcome": "reset"}

    monkeypatch.setattr(agent_backends, "_codex_call", fake_call)
    outcome = agent_backends.codex_consume_banked_reset("codex", 20, idempotency_key="k-1")
    assert outcome == "reset"
    assert seen["method"] == "account/rateLimitResetCredit/consume"
    assert seen["params"]["idempotencyKey"] == "k-1"
    assert "creditId" not in seen["params"]


def test_consume_passes_an_explicit_credit_and_makes_a_key_when_none_given(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        agent_backends,
        "_codex_call",
        lambda _b, _t, _m, params: seen.update(params) or {"outcome": "noCredit"},
    )
    agent_backends.codex_consume_banked_reset("codex", 20, credit_id="c-9", idempotency_key="")
    assert seen["creditId"] == "c-9"
    assert seen["idempotencyKey"]


def test_consume_says_nothing_when_the_server_does_not_answer(monkeypatch):
    monkeypatch.setattr(agent_backends, "_codex_call", lambda *_a, **_k: None)
    assert agent_backends.codex_consume_banked_reset("codex", 20) == ""


def test_backend_limit_state_only_claude_and_codex(monkeypatch):
    monkeypatch.setattr(
        agent_backends,
        "_codex_usage_result",
        lambda *_a: _result(3, windows={"limitName": None, "primary": None, "secondary": None}),
    )
    state = agent_backends.backend_limit_state("codex", "codex")
    assert state["banked_count"] == 3
    assert agent_backends.backend_limit_state("opencode", "cli")["windows"] == []


def test_a_limit_failure_is_recognised_and_a_plain_error_is_not():
    assert limit_resume.is_usage_limit_failure("usageLimitExceeded")
    assert limit_resume.is_usage_limit_failure("usage_limit_exceeded")
    assert limit_resume.is_usage_limit_failure("You\u2019ve hit your limit")
    assert limit_resume.is_usage_limit_failure("You've hit your usage limit. Try again at 8 PM")
    assert limit_resume.is_usage_limit_failure("rate limit reached")
    assert limit_resume.is_usage_limit_failure("Rate limit reached. Upgrade to Pro")
    assert not limit_resume.is_usage_limit_failure("Request failed with status 500")
    assert not limit_resume.is_usage_limit_failure("the limit on retries is 3")


def test_wait_waits_for_the_reset_plus_grace_and_never_guesses():
    now = 1000.0
    assert limit_resume.wait_seconds(None, now) is None
    assert limit_resume.wait_seconds(now + 60, now) == pytest.approx(65.0)
    assert limit_resume.wait_seconds(now - 60, now) == pytest.approx(5.0)


def test_earliest_reset_is_the_next_one():
    now = time.time()
    windows = [
        agent_backends.UsageWindow("Five-hour", 100.0, now + 3600, 300.0),
        agent_backends.UsageWindow("Weekly", 100.0, now + 86400, 10080.0),
        agent_backends.UsageWindow("Past", 0.0, now - 10, 300.0),
    ]
    assert limit_resume.earliest_reset_at(windows, now) == pytest.approx(now + 3600)
    windows[0] = agent_backends.UsageWindow("Five-hour", 5.0, now + 3600)
    assert limit_resume.earliest_reset_at(windows, now) == pytest.approx(now + 86400)


def test_auto_spend_needs_a_credit_and_an_allowance_at_ten_percent():
    full = agent_backends.UsageWindow("Five-hour", 100.0, time.time() + 3600, 300.0)
    nearly = agent_backends.UsageWindow("Weekly", 91.0, time.time() + 3600, 10080.0)
    grazed = agent_backends.UsageWindow("Weekly", 20.0, time.time() + 3600, 10080.0)
    balance = agent_backends.UsageWindow("Credits", None, None, detail="left")
    assert limit_resume.auto_spend_allowed([full], 1)
    assert limit_resume.auto_spend_allowed([nearly], 1)
    assert not limit_resume.auto_spend_allowed([grazed], 1)
    assert not limit_resume.auto_spend_allowed([full], 0)
    assert not limit_resume.auto_spend_allowed([balance], 1)
    scoped = agent_backends.UsageWindow("Other model", 100.0, scoped=True)
    assert not limit_resume.auto_spend_allowed([grazed, scoped], 1)


def test_consume_outcomes_are_said_plainly():
    assert "open again" in limit_resume.consume_outcome_line("reset")
    assert "already spent" in limit_resume.consume_outcome_line("alreadyRedeemed")
    assert limit_resume.consume_succeeded("reset")
    assert limit_resume.consume_succeeded("alreadyRedeemed")
    assert not limit_resume.consume_succeeded("noCredit")
    assert not limit_resume.consume_succeeded("")


def test_the_settings_carry_the_two_choices():
    import blindpilot_app

    settings = blindpilot_app.SETTINGS
    assert isinstance(settings.auto_continue_at_limit, bool)
    assert isinstance(settings.spend_codex_resets, bool)


@pytest.mark.parametrize(
    "message",
    [
        "Command Code has insufficient credits for this request.",
        "Your credit balance is too low",
        "subscription_sharing_usage_limit_exceeded",
        "credits_required",
        "You've hit your usage limit",
        "HTTP 402 Payment Required",
    ],
)
def test_exhausted_credits(message):
    assert limit_resume.credit_exhausted(message)


@pytest.mark.parametrize(
    "message",
    [
        "429 rate limit reached",
        "context length exceeded",
        "Invalid API key",
        "Stopped at the $5 per-message limit for API credits.",
        "server unavailable",
    ],
)
def test_other_failures_do_not_share_messages(message):
    assert not limit_resume.credit_exhausted(message)


@pytest.fixture
def interrupted(monkeypatch, tmp_path):
    import blindpilot_app as app
    from test_window_activation_focus import _frame, _running_app
    from test_send_race import _DeadWorker

    with _running_app() as gui:
        frame = _frame(monkeypatch, tmp_path)
        try:
            gui.ProcessPendingEvents()
            tab = frame.notebook.GetCurrentPage()
            tab.set_backend(app.BACKEND_COMMANDCODE)
            tab._session_backend = app.BACKEND_COMMANDCODE
            tab._session_id = "old"
            tab._active_send_text = "finish it"
            tab._turns = [
                app.Turn("old", "z" * 100000),
                app.Turn("what changed?", "added tests"),
                app.Turn("finish it", attachments=("request.txt",)),
            ]
            tab._streamed_assistant = "already edited"
            tab._worker = _DeadWorker()
            tab.prompt.SetValue("draft")
            tab._attachments = ["draft.txt"]
            calls = []
            probes = []

            def launch(text, backend, extra):
                calls.append((backend, text, tab._session_id))
                tab._worker = _DeadWorker()

            monkeypatch.setattr(tab, "_launch_turn", launch)
            monkeypatch.setattr(tab, "_announce", lambda *args, **kwargs: None)
            monkeypatch.setattr(app.SETTINGS, "switch_on_credit", True)
            monkeypatch.setattr(app.SETTINGS, "auto_continue_at_limit", False)
            monkeypatch.setattr(
                app, "_fallback_signed_in", lambda backend, api: backend == app.BACKEND_CODEX
            )
            monkeypatch.setattr(
                app.TaskSlot, "start", lambda self, work, done: probes.append((work, done))
            )
            yield tab, probes, calls
        finally:
            frame.Destroy()


def test_switch_waits_for_done_and_preserves_the_draft(interrupted):
    tab, probes, calls = interrupted
    tab._on_failed("Out of credits")
    assert not probes
    tab._on_worker_finished()
    work, done = probes.pop()
    done(work(), "")
    ((backend, text, session),) = calls
    assert backend == "codex" and session is None
    assert "added tests" in text and "already edited" in text and len(text) < 10000
    assert "finish it" in text and "request.txt" in text and "draft" not in text
    assert tab.prompt.GetValue() == "draft" and tab._attachments == ["draft.txt"]
    tab._on_failed("Out of credits")
    tab._on_worker_finished()
    assert not probes and len(calls) == 1


@pytest.mark.parametrize("action", ["stop", "changed", "off", "none"])
def test_stale_or_unavailable_fallback_never_sends(interrupted, action, monkeypatch):
    import blindpilot_app as app

    tab, probes, calls = interrupted
    tab._on_failed("insufficient credits")
    tab._on_worker_finished()
    work, done = probes.pop()
    if action == "stop":
        tab._on_stop()
    elif action == "changed":
        tab._session_id = "changed"
    elif action == "off":
        monkeypatch.setattr(app.SETTINGS, "switch_on_credit", False)
    else:
        monkeypatch.setattr(app, "_fallback_signed_in", lambda backend, api: False)
    done(work(), "")
    assert not calls and tab._limit_hold is None
    assert tab.selected_backend() == app.BACKEND_COMMANDCODE


def test_switch_disabled_skips_probes(interrupted, monkeypatch):
    import blindpilot_app as app

    tab, probes, calls = interrupted
    monkeypatch.setattr(app.SETTINGS, "switch_on_credit", False)
    tab._on_failed("out of credits")
    tab._on_worker_finished()
    assert not probes and not calls


def test_partial_answer_is_kept_and_sent_once(interrupted):
    tab, probes, calls = interrupted
    tab._turns[-1].response = "finished the first part"
    tab._worker.partial_error = "credit balance is too low"
    tab._on_worker_finished()
    work, done = probes.pop()
    done(work(), "")
    assert calls[0][1].count("finished the first part") == 1
    assert tab._turns[-2].response == "finished the first part"


def test_switch_preference_defaults_on_and_saves_off(monkeypatch):
    import blindpilot_app as app

    saved = {}
    monkeypatch.setattr(app, "_load_config", lambda: saved.copy())
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    settings = app._Settings()
    assert settings.switch_on_credit
    settings.switch_on_credit = False
    assert settings.save()
    assert not app._Settings().switch_on_credit


def test_no_signed_in_alternative_keeps_the_reset_path(interrupted, monkeypatch):
    import blindpilot_app as app

    tab, probes, calls = interrupted
    tab.set_backend(app.BACKEND_CODEX)
    tab._session_backend = app.BACKEND_CODEX
    tab._worker._limit_reset_at = time.time()
    monkeypatch.setattr(app.SETTINGS, "auto_continue_at_limit", True)
    monkeypatch.setattr(app.SETTINGS, "spend_codex_resets", False)
    monkeypatch.setattr(app, "_fallback_signed_in", lambda backend, api: False)
    monkeypatch.setattr(limit_resume, "wait_seconds", lambda reset: 0)
    tab._on_failed("You've hit your usage limit")
    tab._on_worker_finished()
    work, done = probes.pop()
    done(work(), "")
    ((backend, text, session),) = calls
    assert backend == "codex" and session == "old"
    assert "finish it" in text and "draft" not in text


@pytest.mark.parametrize("setting", ["auto_continue_at_limit", "spend_codex_resets"])
def test_disabling_recovery_during_lookup_prevents_spending(interrupted, monkeypatch, setting):
    from unittest.mock import Mock, patch

    import blindpilot_app as app

    tab, probes, calls = interrupted
    tab.set_backend(app.BACKEND_CODEX)
    tab._session_backend = app.BACKEND_CODEX

    def lookup(*args):
        monkeypatch.setattr(app.SETTINGS, setting, False)
        return {"windows": [agent_backends.UsageWindow("Weekly", 100)], "banked_count": 1}

    monkeypatch.setattr(app.SETTINGS, "auto_continue_at_limit", True)
    monkeypatch.setattr(app.SETTINGS, "spend_codex_resets", True)
    monkeypatch.setattr(app.SETTINGS, "switch_on_credit", False)
    tab._on_failed("usageLimitExceeded")
    tab._on_worker_finished()
    work, done = probes.pop()
    state = Mock(side_effect=lookup)
    consume = Mock()
    with patch.multiple(
        app,
        find_backend_cli=Mock(return_value="codex"),
        backend_limit_state=state,
        codex_consume_banked_reset=consume,
    ):
        done(work(), "")
    state.assert_called_once_with(app.BACKEND_CODEX, "codex")
    consume.assert_not_called()
    assert not calls
