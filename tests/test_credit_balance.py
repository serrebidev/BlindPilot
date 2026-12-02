"""The credit balance Session Status reports, backend by backend."""

from __future__ import annotations

import io
import json

import pytest

import agent_backends
import commandcode_backend
import copilot_backend
import google_backend

_REAL_COMMANDCODE_CREDITS = commandcode_backend.commandcode_credits


@pytest.mark.parametrize(
    "snapshot,expected",
    [
        (
            {"hasCredits": False, "unlimited": False, "balance": "0"},
            "Credit balance: 0 credits left",
        ),
        (
            {"hasCredits": True, "unlimited": False, "balance": "12.5"},
            "Credit balance: 12.5 credits left",
        ),
        ({"hasCredits": True, "unlimited": True, "balance": None}, "Credit balance: unlimited"),
        ({"hasCredits": False, "unlimited": False, "balance": None}, "Credit balance: no credits"),
    ],
)
def test_codex_balance(monkeypatch, snapshot, expected):
    monkeypatch.setattr(
        agent_backends,
        "_codex_usage_result",
        lambda _binary, _timeout: {"rateLimits": {"credits": snapshot}},
    )
    assert agent_backends.backend_usage_lines("codex", "codex") == [expected]


def test_codex_balance_falls_back_to_the_per_limit_map():
    result = {
        "rateLimits": {"credits": None},
        "rateLimitsByLimitId": {"codex": {"credits": {"hasCredits": True, "balance": "1"}}},
    }
    assert agent_backends._codex_balance_lines(result) == ["Credit balance: 1 credit left"]
    assert agent_backends._codex_balance_lines({"rateLimits": {"credits": None}}) == []


def test_claude_balance_and_what_was_spent():
    payload = {
        "rate_limits": {
            "spend": {"balance": {"amount_minor": 1250, "currency": "CAD", "exponent": 2}},
            "extra_usage": {
                "is_enabled": True,
                "used_credits": 300,
                "monthly_limit": 2000,
                "currency": "CAD",
                "decimal_places": 2,
            },
        }
    }
    assert agent_backends._claude_balance_lines(payload) == [
        "Credit balance: 12.50 CAD left, 3.00 CAD used this month of a 20.00 CAD limit"
    ]


def test_claude_says_when_credits_ran_out_and_nothing_without_a_plan():
    payload = {
        "rate_limits": {
            "spend": {"balance": None},
            "extra_usage": {"is_enabled": False, "disabled_reason": "out_of_credits"},
        }
    }
    assert agent_backends._claude_balance_lines(payload) == ["Credit balance: out of usage credits"]
    assert agent_backends._claude_balance_lines({"rate_limits": None}) == []
    assert agent_backends._claude_balance_lines(None) == []


def test_commandcode_adds_up_its_credits(monkeypatch):
    monkeypatch.setattr(
        commandcode_backend,
        "commandcode_credits",
        lambda _timeout=10: {"monthlyCredits": 3, "purchasedCredits": 2.5, "freeCredits": 0},
    )
    assert agent_backends.backend_usage_lines("commandcode", "cmd") == [
        "Credit balance: $5.50 left ($3.00 monthly, $2.50 purchased)"
    ]


def test_commandcode_asks_for_the_organisations_credits(monkeypatch):
    asked = []

    def get(path, key, _timeout):
        asked.append((path, key))
        return {"org": {"id": "o 1"}} if "whoami" in path else {"credits": {"freeCredits": 1}}

    monkeypatch.setenv("COMMAND_CODE_API_KEY", "k")
    monkeypatch.setattr(commandcode_backend, "_api_get", get)
    assert _REAL_COMMANDCODE_CREDITS() == {"freeCredits": 1}
    assert asked == [("/alpha/whoami", "k"), ("/alpha/billing/credits?orgId=o+1", "k")]


def test_commandcode_reports_nothing_when_the_account_cannot_be_read(monkeypatch):
    monkeypatch.setenv("COMMAND_CODE_API_KEY", "k")
    monkeypatch.setattr(commandcode_backend, "_api_get", lambda *_args: None)
    assert _REAL_COMMANDCODE_CREDITS() is None


@pytest.mark.parametrize(
    "answer,expected",
    [
        (
            {
                "status": "ERROR",
                "error": "/credits failed: retrieving credits: no credits info found",
            },
            ["Credit balance: Antigravity CLI has no credits information for this account"],
        ),
        (
            {"status": "SUCCESS", "response": "Credits\t250\nBuy\thttps://example.test\n"},
            ["Credit balance: Credits 250"],
        ),
        ({"status": "ERROR", "error": "network"}, []),
    ],
)
def test_antigravity_balance(monkeypatch, answer, expected):
    monkeypatch.setattr(
        agent_backends, "_probe_backend", lambda *_args, **_kwargs: (0, json.dumps(answer))
    )
    assert google_backend.antigravity_balance_lines("agy") == expected


def test_hermes_reports_only_the_money_lines():
    payload = {
        "provider": "openrouter",
        "details": ["Credits balance: $4.51", "API key usage: $149.58 total"],
    }
    assert agent_backends._hermes_balance_lines(payload) == ["Credit balance (openrouter): $4.51"]
    banked = {"details": ["You have 1 reset banked - use /usage reset to activate"]}
    assert agent_backends._hermes_balance_lines(banked) == []


@pytest.mark.parametrize(
    "quota,expected",
    [
        (
            {"entitlementRequests": 300, "usedRequests": 20, "overage": 0},
            ["Credit balance: 280 of 300 premium requests left"],
        ),
        (
            {"entitlementRequests": 0, "usedRequests": 0, "tokenBasedBilling": True},
            ["Credit balance: this plan includes no AI credits"],
        ),
        (
            {"entitlementRequests": -1, "usedRequests": 4},
            ["Credit balance: unlimited premium requests"],
        ),
        ({}, []),
    ],
)
def test_copilot_balance(monkeypatch, quota, expected):
    monkeypatch.setattr(
        copilot_backend,
        "copilot_quota",
        lambda _binary, _timeout=20: {"premium_interactions": quota},
    )
    assert agent_backends.backend_usage_lines("copilot", "copilot") == expected


def test_copilot_quota_reply_skips_notifications():
    def frame(message):
        body = json.dumps(message).encode()
        return b"Content-Length: %d\r\n\r\n%s" % (len(body), body)

    answer = io.BytesIO(frame({"method": "note"}) + frame({"id": 1, "result": {"a": 1}}))
    assert copilot_backend._quota_reply(answer, 1) == {"a": 1}
    assert copilot_backend._quota_reply(answer, 1) is None


def test_every_signed_in_backend_says_something_about_its_balance():
    for backend in agent_backends.BACKEND_IDS:
        lines = agent_backends._with_balance(backend, [])
        assert lines[0].startswith(
            f"Credit balance: not reported by {agent_backends.backend_label(backend)}"
        )
    read = ["Credit balance (openrouter): $1.00"]
    assert agent_backends._with_balance("hermes", read) == read
