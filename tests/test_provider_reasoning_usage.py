"""Thinking, effort, limits, usage and model details, per provider."""

from __future__ import annotations

import json
import sqlite3
from threading import Event

import httpx
import pytest

from accessible_ai.models import (
    PROVIDER_CLAUDE,
    PROVIDER_DEEPSEEK,
    PROVIDER_GEMINI,
    PROVIDER_GROQ,
    PROVIDER_MISTRAL,
    PROVIDER_OLLAMA,
    PROVIDER_OPENAI_COMPATIBLE,
    PROVIDER_OPENROUTER,
    PROVIDER_VENICE,
    PROVIDER_XAI,
    REASONING_EFFORTS,
    Account,
    Conversation,
    GenerationSettings,
    Message,
)
from accessible_ai.providers import base
from accessible_ai.providers.base import ProviderError
from accessible_ai.providers.effort import effort_levels
from accessible_ai.providers.factory import create_provider
from accessible_ai.providers.provider_reports import deepseek_report, format_report, usage_report
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database

REAL_CLIENT = httpx.Client
TOOL = {"type": "function", "function": {"name": "look_up", "parameters": {"type": "object"}}}


class Keys(CredentialStore):
    def get_api_key(self, account_id: int) -> str:
        return "k"


class Server:
    """Answers each request with the next reply and keeps what it was sent."""

    def __init__(self, monkeypatch, *replies):
        self.replies = list(replies)
        self.bodies: list[dict] = []
        self.urls: list[str] = []
        monkeypatch.setattr(
            base.httpx,
            "Client",
            lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(self.answer), **kwargs),
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if request.content:
            self.bodies.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, list):
            return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in reply))
        return httpx.Response(200, json=reply)


def _account(provider, **kwargs):
    return Account(id=1, name="A", provider=provider, **kwargs)


def _run(provider, settings, **kwargs):
    account = _account(provider, **kwargs)
    return list(GenerationService(Keys()).generate(account, settings, Event()))


def _settings(model, **kwargs):
    kwargs.setdefault("messages", [{"role": "user", "content": "hi"}])
    return GenerationSettings(model=model, **kwargs)


def _delta(**delta):
    return {"choices": [{"delta": delta}]}


def _usage(events):
    return next(event.metadata for event in events if event.kind == "usage")


def _text(events, kind):
    return "".join(event.text for event in events if event.kind == kind)


CALL = {"index": 0, "id": "c1", "function": {"name": "look_up", "arguments": "{}"}}


# ----- DeepSeek -----


def test_deepseek_thinking_is_shown_once_and_goes_back(monkeypatch):
    server = Server(
        monkeypatch,
        [
            _delta(reasoning_content="I must ", reasoning="I must "),
            _delta(reasoning_content="look."),
            _delta(tool_calls=[CALL]),
        ],
        [_delta(content="Found.")],
    )
    history = [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "1", "reasoning": "earlier"},
        {"role": "user", "content": "two"},
    ]
    events = _run(
        PROVIDER_DEEPSEEK,
        _settings(
            "deepseek-flash",
            messages=history,
            tools=[TOOL],
            tool_executor=lambda name, args: "result",
            reasoning={"effort": "max"},
        ),
    )
    assert _text(events, "reasoning") == "I must look."
    first, second = server.bodies
    assert first["reasoning_effort"] == "max" and "thinking" not in first
    assert "reasoning" not in first and "stream_options" not in first
    assert first["messages"][1]["reasoning_content"] == "earlier"
    assert second["messages"][3]["reasoning_content"] == "I must look."
    assert second["messages"][3]["tool_calls"][0]["id"] == "c1"


def test_deepseek_chat_without_saved_thinking_turns_it_off(monkeypatch):
    server = Server(monkeypatch, [_delta(content="ok")], [_delta(content="ok")])
    history = [
        {"role": "assistant", "content": "old answer"},
        {"role": "user", "content": "more"},
    ]
    asked = {"messages": history, "reasoning": {"effort": "high"}}
    events = _run(PROVIDER_DEEPSEEK, _settings("deepseek-flash", tools=[TOOL], **asked))
    assert server.bodies[0]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in server.bodies[0] and server.bodies[0]["tools"]
    assert "without thinking" in _text(events, "status")
    # Without tools nothing has to go back, so nothing changes.
    _run(PROVIDER_DEEPSEEK, _settings("deepseek-flash", **asked))
    assert server.bodies[1]["reasoning_effort"] == "high" and "thinking" not in server.bodies[1]


def test_other_services_are_never_sent_reasoning_content(monkeypatch):
    server = Server(monkeypatch, [_delta(content="ok")])
    history = [{"role": "assistant", "content": "a", "reasoning": "r"}]
    _run(PROVIDER_GROQ, _settings("llama-3.3-70b", messages=history))
    assert server.bodies[0]["messages"] == [{"role": "assistant", "content": "a"}]


# ----- OpenRouter -----


def test_openrouter_reasoning_details_go_back_in_one_piece(monkeypatch):
    def piece(**detail):
        return _delta(reasoning_details=[{"type": "reasoning.text", "index": 0, **detail}])

    sealed = {"type": "reasoning.encrypted", "index": 1, "data": "zz"}
    server = Server(
        monkeypatch,
        [
            piece(text="one "),
            piece(text="two"),
            piece(signature="sig"),
            _delta(reasoning_details=[sealed]),
            _delta(tool_calls=[CALL]),
            {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.25}},
        ],
        [
            _delta(content="done"),
            {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 7, "cost": 0.5}},
        ],
    )
    events = _run(
        PROVIDER_OPENROUTER,
        _settings("a/b", tools=[TOOL], tool_executor=lambda name, args: "r"),
    )
    assert server.bodies[1]["messages"][1]["reasoning_details"] == [
        {"type": "reasoning.text", "index": 0, "text": "one two", "signature": "sig"},
        sealed,
    ]
    used = _usage(events)
    assert (used["input_tokens"], used["output_tokens"], used["cost_usd"]) == (30, 12, 0.75)
    assert used["context_tokens"] == 27
    assert used["elapsed_seconds"] >= 0


# ----- Claude -----

CLAUDE_OK = [
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}
    for text in ("o", "k")
]


def _claude(monkeypatch, model="claude-opus-5-6", **settings):
    server = Server(monkeypatch, CLAUDE_OK)
    events = _run(PROVIDER_CLAUDE, _settings(model, **settings))
    return server.bodies[0], events


def test_claude_limit_comes_from_the_model_and_the_user_wins(monkeypatch):
    assert _claude(monkeypatch)[0]["max_tokens"] == 64000
    details = {"max_output_tokens": 128000}
    assert _claude(monkeypatch, model_details=details)[0]["max_tokens"] == 128000
    body, _ = _claude(monkeypatch, model_details=details, max_output_tokens=500)
    assert body["max_tokens"] == 500


def test_adaptive_claude_gets_effort_summaries_and_no_temperature(monkeypatch):
    body, _ = _claude(monkeypatch, reasoning={"effort": "xhigh"}, temperature=0.3)
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert body["output_config"] == {"effort": "xhigh"}
    assert "temperature" not in body
    assert body["cache_control"] == {"type": "ephemeral"}
    body, _ = _claude(monkeypatch, reasoning={"exclude": True})
    assert body["thinking"]["display"] == "omitted" and "output_config" not in body


def test_budget_claude_gets_a_budget_under_its_limit(monkeypatch):
    model = "claude-haiku-4-5-20251001"
    body, _ = _claude(monkeypatch, model, reasoning={"effort": "high"}, temperature=0.3)
    assert body["thinking"]["type"] == "enabled" and body["thinking"]["budget_tokens"] == 24000
    assert "output_config" not in body and "temperature" not in body
    body, _ = _claude(monkeypatch, model, reasoning={"effort": "high"}, max_output_tokens=3000)
    assert body["thinking"]["budget_tokens"] == 1976
    body, _ = _claude(monkeypatch, model, reasoning={"effort": "high"}, max_output_tokens=1500)
    assert "thinking" not in body
    # Nothing asked for: as before, temperature included.
    body, _ = _claude(monkeypatch, model, temperature=0.3)
    assert "thinking" not in body and body["temperature"] == 0.3


def test_claude_no_thinking_where_it_can_be_turned_off_and_low_where_not(monkeypatch):
    off = {"enabled": False}
    body, _ = _claude(monkeypatch, "claude-sonnet-5", reasoning=off)
    assert body["thinking"] == {"type": "disabled"}
    body, events = _claude(monkeypatch, "claude-opus-5-6", reasoning=off)
    assert body["output_config"] == {"effort": "low"}
    assert body["thinking"]["type"] == "adaptive"
    assert "always thinks" in _text(events, "status")


def test_a_level_claude_lacks_falls_back_and_says_so(monkeypatch):
    body, events = _claude(monkeypatch, "claude-opus-4-6", reasoning={"effort": "xhigh"})
    assert "output_config" not in body
    assert "does not offer" in _text(events, "status")


def test_the_models_list_outranks_the_built_in_table():
    details = {"thinking_types": ["adaptive"], "efforts": ["low", "max"]}
    assert effort_levels(PROVIDER_CLAUDE, "claude-nova-9", details) == ("low", "max")
    assert effort_levels(PROVIDER_CLAUDE, "claude-nova-9") == ()


@pytest.mark.parametrize("streaming", [True, False])
def test_claude_signed_thinking_goes_back_whole_and_in_order(monkeypatch, streaming):
    content = [
        {"type": "thinking", "thinking": "plan", "signature": "s1"},
        {"type": "redacted_thinking", "data": "sealed"},
        {"type": "text", "text": "Looking."},
        {"type": "tool_use", "id": "t1", "name": "look_up", "input": {"q": 1}},
    ]
    usage = {"input_tokens": 3, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 7}
    if streaming:

        def start(index, block):
            return {"type": "content_block_start", "index": index, "content_block": block}

        def part(index, **delta):
            return {"type": "content_block_delta", "index": index, "delta": delta}

        first: object = [
            {"type": "message_start", "message": {"usage": {**usage, "output_tokens": 1}}},
            start(0, {"type": "thinking", "thinking": "", "signature": ""}),
            part(0, type="thinking_delta", thinking="plan"),
            part(0, type="signature_delta", signature="s1"),
            start(1, content[1]),
            start(2, {"type": "text", "text": ""}),
            part(2, type="text_delta", text="Looking."),
            start(3, {"type": "tool_use", "id": "t1", "name": "look_up"}),
            part(3, type="input_json_delta", partial_json='{"q": 1}'),
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 50, "output_tokens_details": {"thinking_tokens": 20}},
            },
        ]
        second: object = [start(0, {"type": "text"}), part(0, type="text_delta", text="Done.")]
    else:
        first = {
            "content": content,
            "usage": {
                **usage,
                "output_tokens": 50,
                "output_tokens_details": {"thinking_tokens": 20},
            },
        }
        second = {"content": [{"type": "text", "text": "Done."}]}
    server = Server(monkeypatch, first, second)
    # Claude itself is always streamed; the whole-answer shape is for the others.
    account = {"base_url": "https://gateway.example/v1", "api_mode": "messages"}
    events = _run(
        PROVIDER_CLAUDE if streaming else PROVIDER_OPENAI_COMPATIBLE,
        _settings(
            "claude-opus-5-6",
            streaming=streaming,
            tools=[TOOL],
            tool_executor=lambda name, args: "r",
        ),
        **({} if streaming else account),
    )
    assert server.bodies[1]["messages"][1] == {"role": "assistant", "content": content}
    assert _text(events, "reasoning") == "plan"
    assert _text(events, "text") == "Looking.Done."
    used = _usage(events)
    assert used["input_tokens"] == 100 and used["cached_tokens"] == 90
    assert used["output_tokens"] == 50 and used["reasoning_tokens"] == 20
    assert "cost_usd" not in used


def test_claude_without_streaming_is_streamed_but_arrives_whole(monkeypatch):
    server = Server(monkeypatch, CLAUDE_OK)
    events = _run(PROVIDER_CLAUDE, _settings("claude-opus-5-6", streaming=False))
    assert server.bodies[0]["stream"] is True
    assert [event.text for event in events if event.kind == "text"] == ["ok"]
    assert events[-1].kind == "done"


def test_other_messages_services_are_sent_nothing_new(monkeypatch):
    server = Server(monkeypatch, {"content": [{"type": "text", "text": "ok"}]})
    _run(
        PROVIDER_OPENAI_COMPATIBLE,
        _settings("claude-opus-5-6", streaming=False, temperature=0.3),
        base_url="https://gateway.example/v1",
        api_mode="messages",
    )
    assert server.bodies[0] == {
        "model": "claude-opus-5-6",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": False,
        "max_tokens": 4096,
        "temperature": 0.3,
    }


# ----- Effort elsewhere -----


def test_levels_are_only_those_known_for_the_model():
    assert effort_levels(PROVIDER_GEMINI, "gemini-3-pro-preview") == ("low", "high")
    assert effort_levels(PROVIDER_GEMINI, "gemini-9-ultra") == ()
    assert "none" in effort_levels(PROVIDER_XAI, "grok-4.3")
    assert effort_levels(PROVIDER_XAI, "grok-4.7")[-1] == "xhigh"
    assert effort_levels(PROVIDER_XAI, "grok-4.7-heavy") == ()
    assert effort_levels(PROVIDER_GROQ, "openai/gpt-oss-120b") == ("low", "medium", "high")
    assert effort_levels(PROVIDER_OLLAMA, "gpt-oss") == ()
    assert effort_levels(PROVIDER_OLLAMA, "gpt-oss", {"efforts": ["low"]}) == ("low",)
    assert effort_levels(PROVIDER_OPENROUTER, "a/b") == REASONING_EFFORTS


def test_effort_goes_out_only_where_it_is_known(monkeypatch):
    server = Server(monkeypatch, *([_delta(content="ok")] for _ in range(3)))
    effort = {"reasoning": {"effort": "medium"}}
    _run(PROVIDER_XAI, _settings("grok-4.7", **effort))
    _run(PROVIDER_XAI, _settings("grok-2", **effort))
    events = _run(PROVIDER_GEMINI, _settings("gemini-3-pro-preview", **effort))
    assert server.bodies[0]["reasoning_effort"] == "medium"
    assert not {"reasoning", "reasoning_effort"} & server.bodies[1].keys()
    assert "reasoning_effort" not in server.bodies[2]
    assert "does not offer" in _text(events, "status")


@pytest.mark.parametrize("streaming", [True, False])
def test_gemini_gets_each_calls_thought_signature_back(monkeypatch, streaming):
    signature = {"google": {"thought_signature": "sig-a"}}
    signed = {**CALL, "extra_content": signature}
    second = {"index": 1, "id": "c2", "function": {"name": "look_up", "arguments": "{}"}}
    first: object = {"choices": [{"message": {"tool_calls": [signed, second]}}]}
    last: object = {"choices": [{"message": {"content": "ok"}}]}
    if streaming:
        first = [_delta(tool_calls=[signed]), _delta(tool_calls=[second])]
        last = [_delta(content="ok")]
    server = Server(monkeypatch, first, last)
    _run(
        PROVIDER_GEMINI,
        _settings(
            "gemini-4-neon",
            streaming=streaming,
            tools=[TOOL],
            tool_executor=lambda name, args: "r",
        ),
    )
    _user, asked, *results = server.bodies[1]["messages"]
    assert asked["tool_calls"][0]["extra_content"] == signature
    assert "extra_content" not in asked["tool_calls"][1]
    assert [result["tool_call_id"] for result in results] == ["c1", "c2"]


# ----- Usage -----


def test_usage_as_each_provider_writes_it(monkeypatch):
    replies = {
        # Thinking is in xAI's total but not in its completion count.
        PROVIDER_XAI: {
            "usage": {
                "prompt_tokens": 40,
                "completion_tokens": 10,
                "total_tokens": 80,
                "completion_tokens_details": {"reasoning_tokens": 30},
                "cost_in_usd_ticks": 37756000,
            }
        },
        PROVIDER_GROQ: {"x_groq": {"usage": {"prompt_tokens": 4, "completion_tokens": 2}}},
        PROVIDER_DEEPSEEK: {
            "usage": {"prompt_tokens": 9, "completion_tokens": 1, "prompt_cache_hit_tokens": 8}
        },
        PROVIDER_VENICE: {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "cost": {"diem": 0, "usd": 0.5},
        },
    }
    got = {}
    for provider, last in replies.items():
        server = Server(monkeypatch, [_delta(content="ok"), {"choices": [], **last}])
        got[provider] = _usage(_run(provider, _settings("m")))
        asked = "stream_options" in server.bodies[0]
        assert asked is (provider in {PROVIDER_XAI, PROVIDER_VENICE})
    assert got[PROVIDER_XAI]["output_tokens"] == 40
    assert got[PROVIDER_XAI]["cost_usd"] == pytest.approx(0.0037756)
    assert got[PROVIDER_GROQ]["input_tokens"] == 4 and "cost_usd" not in got[PROVIDER_GROQ]
    assert got[PROVIDER_DEEPSEEK]["cached_tokens"] == 8
    assert got[PROVIDER_VENICE]["cost_usd"] == 0.5


def test_unreported_usage_leaves_only_the_time(monkeypatch):
    Server(monkeypatch, [_delta(content="ok")])
    assert _usage(_run(PROVIDER_MISTRAL, _settings("m"))).keys() == {"elapsed_seconds"}


# ----- Storage -----


def test_an_older_database_gains_the_columns_and_keeps_its_messages(tmp_path):
    path = tmp_path / "chat.sqlite3"
    db = Database(path)
    conversation = db.create_conversation(Conversation(title="t"))
    with sqlite3.connect(path) as conn:
        for column in Database.ADDED_COLUMNS["messages"]:
            conn.execute(f"ALTER TABLE messages DROP COLUMN {column}")
        conn.execute("ALTER TABLE model_cache DROP COLUMN details_json")
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (?, 'assistant', 'old')",
            (conversation,),
        )
    conn.close()
    db = Database(path)
    usage = {"input_tokens": 5, "cost_usd": 0.1, "elapsed_seconds": 1.5}
    new = db.add_message(
        Message(
            conversation_id=conversation,
            role="assistant",
            content="new",
            reasoning="why",
            usage=usage,
        )
    )
    old, saved = db.list_messages(conversation)
    assert (old.content, old.reasoning, old.usage) == ("old", "", {})
    assert (saved.reasoning, saved.usage) == ("why", usage)

    branch = db.list_messages(db.branch_conversation(conversation, new, "b"))[1]
    assert (branch.reasoning, branch.usage) == ("why", usage)
    compacted = db.list_messages(db.compact_conversation(conversation, 1, "s", "c"))[0]
    assert (compacted.reasoning, compacted.usage) == ("why", {})

    db.replace_answer(new, "again", "", {"input_tokens": 6})
    replaced = db.list_messages(conversation)[1]
    assert (replaced.content, replaced.reasoning) == ("again", "")
    assert replaced.usage == {"input_tokens": 6}


def test_the_panel_sends_saved_thinking_and_the_profiles_effort(tmp_path):
    from types import SimpleNamespace

    from accessible_ai.models import OpenRouterFeatures, Profile
    from accessible_ai.ui.chat_panel import ChatPanel

    db = Database(tmp_path / "chat.sqlite3")
    conversation = db.create_conversation(Conversation(title="t"))
    db.add_message(
        Message(conversation_id=conversation, role="assistant", content="a", reasoning="why")
    )
    profile = Profile(openrouter=OpenRouterFeatures(reasoning_effort="high", show_reasoning=False))
    panel = SimpleNamespace(
        current_conversation_id=conversation,
        current_system_prompt="",
        current_profile=profile,
        db=db,
        model_service=ModelService(db, Keys()),
    )
    settings = ChatPanel._generation_settings(panel, _account(PROVIDER_CLAUDE), "claude-opus-5-6")
    assert settings.reasoning == {"effort": "high", "exclude": True}
    assert settings.messages[0]["reasoning"] == "why"
    # A service whose levels are not known here is still sent nothing.
    settings = ChatPanel._generation_settings(panel, _account(PROVIDER_MISTRAL), "m")
    assert settings.reasoning is None


# ----- Model details -----


@pytest.mark.parametrize(
    "provider, item, expected",
    [
        (
            PROVIDER_OPENROUTER,
            {
                "context_length": 1000,
                "top_provider": {"max_completion_tokens": 50},
                "reasoning": {"mandatory": True, "supported_efforts": ["high", "none"]},
            },
            {"context_window": 1000, "max_output_tokens": 50, "efforts": ["high"]},
        ),
        (
            PROVIDER_OPENROUTER,
            {
                "pricing": {"prompt": "0.000002", "completion": "-1"},
                "architecture": {"input_modalities": ["text", "image"]},
                "supported_parameters": ["tools"],
            },
            {"prompt_per_million": 2.0, "vision": True, "tools": True, "efforts": []},
        ),
        (
            PROVIDER_GROQ,
            {"context_window": 1000, "max_completion_tokens": 50},
            {"context_window": 1000, "max_output_tokens": 50},
        ),
        (PROVIDER_MISTRAL, {"max_context_length": 1000}, {"context_window": 1000}),
        (
            PROVIDER_VENICE,
            {"model_spec": {"availableContextTokens": 1000, "maxCompletionTokens": 50}},
            {"context_window": 1000, "max_output_tokens": 50},
        ),
        (
            PROVIDER_CLAUDE,
            {
                "max_input_tokens": 1000,
                "max_tokens": 50,
                "capabilities": {
                    "effort": {"supported": True, "low": {"supported": True}, "xhigh": None},
                    "thinking": {
                        "types": {"adaptive": {"supported": True}, "enabled": {"supported": False}}
                    },
                },
            },
            {
                "context_window": 1000,
                "max_output_tokens": 50,
                "efforts": ["low"],
                "thinking_types": ["adaptive"],
            },
        ),
        (PROVIDER_CLAUDE, {"max_input_tokens": None, "max_tokens": None}, {}),
    ],
)
def test_model_details_are_kept_with_the_list(tmp_path, monkeypatch, provider, item, expected):
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="A", provider=provider)
    db.save_account(account)
    Server(monkeypatch, {"data": [{"id": "m", **item}]})
    service = ModelService(db, Keys())
    assert service.refresh_models(account) == ["m"]
    assert service.model_details(account, "m") == expected
    assert service.model_details(account, "unknown") == {}


def test_ollama_details_come_from_show(tmp_path, monkeypatch):
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="A", provider=PROVIDER_OLLAMA)
    db.save_account(account)
    server = Server(
        monkeypatch,
        {"models": [{"name": "a"}, {"name": "b"}]},
        {
            "capabilities": ["completion", "vision"],
            "model_info": {"general.architecture": "gemma4", "gemma4.context_length": 131072},
            "thinking": {"values": [False, "low", "high"], "default": "low"},
        },
        {"thinking": {"values": [True, False], "default": True}},
    )
    service = ModelService(db, Keys())
    service.refresh_models(account)
    assert server.bodies == [{"model": "a"}, {"model": "b"}]
    assert service.model_details(account, "a") == {
        "context_window": 131072,
        "vision": True,
        "tools": False,
        "efforts": ["none", "low", "high"],
    }
    assert service.model_details(account, "b") == {"efforts": ["none", "high"]}


def test_ollama_not_running_says_so_and_keeps_the_saved_list(tmp_path, monkeypatch):
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(name="A", provider=PROVIDER_OLLAMA)
    db.save_account(account)
    db.replace_model_cache(int(account.id or 0), ["llama"])
    Server(monkeypatch, httpx.ConnectError("refused"))
    service = ModelService(db, Keys())
    with pytest.raises(ProviderError, match="Ollama is not answering at http://localhost:11434"):
        service.refresh_models(account)
    assert service.cached_models(account) == ["llama"]


# ----- Reports -----


def test_deepseek_balance_lists_each_currency(monkeypatch):
    balance = {
        "total_balance": "110.00",
        "granted_balance": "10.00",
        "topped_up_balance": "100.00",
    }
    server = Server(
        monkeypatch,
        {
            "is_available": False,
            "balance_infos": [{"currency": "CNY", **balance}, {"currency": "USD", **balance}],
        },
    )
    account = create_provider(_account(PROVIDER_DEEPSEEK), Keys()).account
    text = format_report(deepseek_report(account, Keys()))
    assert server.urls == ["https://api.deepseek.com/user/balance"]
    assert "110.00 CNY" in text and "110.00 USD" in text and "not enough" in text


def test_openrouter_report_gives_today_and_the_free_limit(monkeypatch):
    Server(
        monkeypatch,
        {
            "data": {
                "usage": 2,
                "usage_daily": 0.5,
                "free_model_daily_requests": {"used": 12, "limit": 50, "remaining": 38},
            }
        },
        {"data": {"total_credits": 10, "total_usage": 2}},
    )
    account = create_provider(_account(PROVIDER_OPENROUTER), Keys()).account
    text = format_report(usage_report(account, Keys()))
    assert "Usage today: 0.5" in text and "Free model requests today: 12 of 50" in text
