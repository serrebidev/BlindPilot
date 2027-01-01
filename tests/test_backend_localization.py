"""Localized reports must preserve backend behavior and protocol values."""

import pytest

import agent_backends as ab
import commandcode_worker
import limit_resume
import localization
from backend_workers.codex_worker import CodexWorker


@pytest.fixture(params=["it", "pl"])
def translated(monkeypatch, request):
    monkeypatch.setattr(localization, "_catalog", localization.CATALOGS[request.param])
    return localization.tr


def test_credit_report_does_not_add_an_unreported_balance(translated):
    lines = ab._codex_balance_lines({"rateLimits": {"credits": {"balance": "2"}}})
    assert lines == [translated("Credit balance: {credits} credits left", credits="2")]
    assert ab._with_balance(ab.BACKEND_CODEX, lines) == lines


def test_translated_credit_failure_can_switch_accounts(translated):
    error = translated(commandcode_worker._EXIT_MESSAGES[10])
    assert limit_resume.credit_exhausted(error + " (HTTP 402)")
    assert not limit_resume.credit_exhausted(translated(commandcode_worker._EXIT_MESSAGES[5]))


def test_goal_announcements_translate_without_changing_state(translated):
    notices = []
    worker = CodexWorker.__new__(CodexWorker)
    worker._goal = "active"
    worker._turn_asked = True
    worker._on_activity = lambda kind, text: notices.append((kind, text))
    worker._goal_news("paused")
    worker._goal_news("paused")
    assert worker._goal == "paused"
    assert notices == [("notice", translated("Goal paused"))]
