"""Claude Code and Codex tabs charged to an API key instead of the subscription.

From The Chat Place 0.6.2 (#658, #692). A Claude tab on API credits starts
Claude Code with ANTHROPIC_API_KEY set and every redirect removed, so the key
goes only to Anthropic. A Codex tab on API credits runs its own app-server on a
provider that sends an OpenAI key to api.openai.com, so the ChatGPT sign-in is
left alone. Claude and Codex each have their own key, their own limits and
their own total.

Claude Code's ``total_cost_usd`` is the session's running total, carried over
on resume, so a reply's cost is the difference from the last total seen for
that session, or, for a process that has just resumed one, from the total
Claude Code saved in its transcript: a conversation held on the subscription
brings its whole earlier cost with it, and none of that was charged to the key.
Codex reports tokens, not dollars, so its cost is an estimate
from OpenAI's prices; a model not in the table is "cost unknown", and each
such message counts the whole per-message limit against the overall one.

The per-message limit ($2 to start) stops a reply partway once the usage it
has reported reaches it; it can go over by one request to the model. The
overall limit ($20 to start) stops sending once it is spent.

Every figure is BlindPilot's own count for this computer; the Claude Console
and the OpenAI dashboard are the bill.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from localization import tr

from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.paths import app_data_dir

PROVIDERS = ("claude", "codex")
# The credential store is keyed by Chat account id; Chat's ids start at 1, so
# these reserved ones cannot collide with an account.
KEY_IDS = {"claude": -1, "codex": -2}
KEY_ID = KEY_IDS["claude"]
DEFAULT_OVERALL_LIMIT = 20.0
DEFAULT_MESSAGE_LIMIT = 2.0
# Environment that would send the Anthropic key elsewhere, or bill something else.
REDIRECTS = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
)
# The variable a Codex API-credits process reads its key from. Its own name,
# so an OPENAI_API_KEY the user set for something else is never what is charged.
CODEX_KEY_ENV = "BLINDPILOT_OPENAI_API_KEY"
CODEX_PROVIDER_ID = "blindpilot-api-credits"
OPENAI_BASE_URL = "https://api.openai.com/v1"

# Dollars per million tokens: input, output, cache read, cache write (5 min).
# From platform.claude.com and developers.openai.com pricing, 2026-11-24.
# A model is matched by its id, or an id it starts with followed by "-", the
# longest first: "claude-opus-5-5[1m]" is Opus 5.5, and "gpt-5.7" is unknown
# rather than priced as "gpt-5".
# ponytail: a fixed table; a model released later reads as cost unknown until added.
CLAUDE_PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-fable-5-2": (8, 40, 0.2, 10),
    "claude-mythos-5-2": (8, 40, 0.2, 10),
    "claude-fable-5-1": (10, 50, 0.25, 12.5),
    "claude-mythos-5-1": (10, 50, 0.25, 12.5),
    "claude-fable-5": (10, 50, 1, 12.5),
    "claude-mythos-5": (10, 50, 1, 12.5),
    "claude-opus-5-6": (4, 20, 0.2, 5),
    "claude-opus-5-5": (4, 20, 0.2, 5),
    "claude-opus-5": (5, 25, 0.5, 6.25),
    "claude-opus-4": (5, 25, 0.5, 6.25),
    "claude-opus-4-1": (15, 75, 1.5, 18.75),
    "claude-sonnet-5-6": (2, 10, 0.1, 2.5),
    "claude-sonnet-5-5": (2, 10, 0.1, 2.5),
    "claude-sonnet-5": (2, 10, 0.2, 2.5),
    "claude-sonnet-4": (3, 15, 0.3, 3.75),
    "claude-haiku-5-5": (0.1, 0.5, 0.01, 0.125),
    "claude-haiku-4-5": (1, 5, 0.1, 1.25),
}
# Input, cached input, output. Short-context Standard rates.
OPENAI_PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.3-astra": (8, 0.4, 40),
    "gpt-6.2-astra": (8, 0.4, 40),
    "gpt-6.2-sol": (2, 0.1, 10),
    "gpt-6.1-sol": (2, 0.1, 10),
    "gpt-6.1-terra": (1, 0.05, 5),
    "gpt-6-astra": (10, 1, 50),
    "gpt-6-sol": (2, 0.2, 10),
    "gpt-6-luna": (0.1, 0.01, 0.5),
    "gpt-5.6-sol": (4, 0.4, 20),
    "gpt-5.6-terra": (2, 0.2, 12),
    "gpt-5.6-luna": (0.2, 0.02, 1.2),
    "gpt-5.5": (5, 0.5, 30),
    "gpt-5.4": (2.5, 0.25, 15),
    "gpt-5.4-mini": (0.75, 0.075, 4.5),
    "gpt-5.4-nano": (0.2, 0.02, 1.25),
    "gpt-5.2": (1.75, 0.175, 14),
    "gpt-5.1": (1.25, 0.125, 10),
    "gpt-5": (1.25, 0.125, 10),
    "gpt-5-mini": (0.25, 0.025, 2),
    "gpt-5-nano": (0.05, 0.005, 0.4),
}

_LONG_CONTEXT_PRICES = {"gpt-6.3-astra": (16, 0.8, 60)}
_lock = threading.Lock()


def _price(table: Mapping[str, Any], model: str) -> Any:
    model = (model or "").strip().lower().split("[", 1)[0]
    for name in sorted(table, key=len, reverse=True):
        if model == name or model.startswith(name + "-"):
            return table[name]
    return None


def _dollars(amount: float) -> str:
    return f"${amount:g}"


def model_price_line(provider: str, model: str, label: str = "") -> str:
    """A model's API price in words, or "" when the table does not know it.

    `label` is the display name a picker resolved an alias to ("opus" ->
    "Opus 5.5"), turned back into table-id shape ("claude-opus-5-5") so an
    alias tab can still be priced.
    """
    import re

    tables: dict[str, Mapping[str, Any]] = {"claude": CLAUDE_PRICES, "codex": OPENAI_PRICES}
    table = tables.get(provider)
    if table is None:
        return ""
    price = _price(table, model)
    if price is None and label:
        words = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        candidates = [words, f"claude-{words}"] if provider == "claude" else [words]
        for candidate in candidates:
            price = _price(table, candidate)
            if price is not None:
                break
    if price is None:
        return ""
    if provider == "claude":
        fresh, out, _read, _write = price
    else:
        fresh, _cached, out = price
    return tr(
        "{input} input, {output} output per million tokens",
        input=_dollars(fresh),
        output=_dollars(out),
    )


def _count(usage: Mapping[str, Any], name: str) -> float:
    try:
        return max(0.0, float(usage.get(name) or 0))
    except (TypeError, ValueError):
        return 0.0


def claude_cost(model: str, usage: Mapping[str, Any]) -> float | None:
    """What one Claude API response's usage costs, or None for an unknown model."""
    price = _price(CLAUDE_PRICES, model)
    if price is None:
        return None
    fresh, out, read, write = price
    return (
        _count(usage, "input_tokens") * fresh
        + _count(usage, "output_tokens") * out
        + _count(usage, "cache_read_input_tokens") * read
        + _count(usage, "cache_creation_input_tokens") * write
    ) / 1e6


def codex_cost(model: str, usage: Mapping[str, Any]) -> float | None:
    """What a Codex usage report costs, or None for an unknown model.

    Codex reports input with the cached part included, and output with the
    reasoning included, the way the Responses API bills them.
    """
    price = _price(OPENAI_PRICES, model)
    if price is None:
        return None
    fresh, cached_rate, out = price
    total_in = _count(usage, "inputTokens")
    # Above the threshold the long-context rates apply to the whole request.
    if total_in > 272_000 and (long_price := _price(_LONG_CONTEXT_PRICES, model)):
        fresh, cached_rate, out = long_price
    cached = min(_count(usage, "cachedInputTokens"), total_in)
    output = _count(usage, "outputTokens")
    return ((total_in - cached) * fresh + cached * cached_rate + output * out) / 1e6


def _state_path() -> Path:
    return app_data_dir() / "api_credits.json"


def _read(writing: bool = False) -> dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    except OSError:
        # Locked for a moment. Writing back from nothing would zero the total
        # and the limits, so a write fails instead.
        if writing:
            raise
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _section(data: dict[str, Any], provider: str) -> dict[str, Any]:
    """One provider's figures. BlindPilot 0.61 kept Claude's at the top level."""
    section = data.get(provider)
    if not isinstance(section, dict):
        section = {}
        if provider == "claude":
            for name in ("spent", "overall_limit", "session_totals"):
                if name in data:
                    section[name] = data.pop(name)
        data[provider] = section
    return section


def get_key(provider: str = "claude") -> str:
    try:
        return CredentialStore().get_api_key(KEY_IDS[provider]).strip()
    except Exception:
        return ""


def set_key(key: str, provider: str = "claude") -> None:
    store = CredentialStore()
    if key.strip():
        store.set_api_key(KEY_IDS[provider], key.strip())
    else:
        store.delete_api_key(KEY_IDS[provider])


def spent(provider: str = "claude") -> float:
    with _lock:
        return float(_section(_read(), provider).get("spent") or 0.0)


def _limit(provider: str, name: str, default: float) -> float:
    with _lock:
        value = _section(_read(), provider).get(name)
    try:
        return _amount(float(value)) if value is not None else default
    except (TypeError, ValueError):
        return default


def _amount(value: float) -> float:
    """A sum of money. "nan" and "inf" are floats too, and as a limit stop nothing."""
    if not (math.isfinite(value) and value >= 0):
        raise ValueError("not an amount")
    return float(value)


def _store(provider: str, name: str, value: float) -> None:
    with _lock:
        data = _read(writing=True)
        _section(data, provider)[name] = value
        _write(data)


def overall_limit(provider: str = "claude") -> float:
    return _limit(provider, "overall_limit", DEFAULT_OVERALL_LIMIT)


def set_overall_limit(limit: float, provider: str = "claude") -> None:
    _store(provider, "overall_limit", _amount(limit))


def message_limit(provider: str = "claude") -> float:
    return _limit(provider, "message_limit", DEFAULT_MESSAGE_LIMIT)


def set_message_limit(limit: float, provider: str = "claude") -> None:
    _store(provider, "message_limit", _amount(limit))


def reset_total(provider: str = "claude") -> None:
    _store(provider, "spent", 0.0)


def limit_reached(provider: str = "claude") -> bool:
    return spent(provider) >= overall_limit(provider)


def set_balance(amount: float | None, provider: str = "claude") -> None:
    """The credit there is now, which every cost counted from here comes off."""
    if amount is not None:
        _amount(amount)
    with _lock:
        data = _read(writing=True)
        section = _section(data, provider)
        section.pop("balance", None)
        if amount is not None:
            section["balance"] = {"start": amount, "left": amount, "set": time.time()}
        _write(data)


def balance_line(provider: str = "claude") -> str:
    """About how much of the starting balance is left, or "" without one."""
    with _lock:
        balance = _section(_read(), provider).get("balance") or {}
    try:
        start, left, when = (float(balance[name]) for name in ("start", "left", "set"))
        day = time.strftime(tr("%B %d, %Y"), time.localtime(when))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return ""
    if left > 0:
        return tr(
            "about {left} left of the {start} set on {day}, by BlindPilot's own count",
            left=money(left),
            start=money(start),
            day=day,
        )
    return tr(
        "nothing left of the {start} set on {day}, by BlindPilot's own count",
        start=money(start),
        day=day,
    )


def _count_cost(section: dict[str, Any], cost: float) -> None:
    section["spent"] = float(section.get("spent") or 0.0) + cost
    balance = section.get("balance")
    if isinstance(balance, dict):
        balance["left"] = float(balance.get("left") or 0.0) - cost


def saved_cost(session_id: str) -> float | None:
    """What Claude Code last saved this conversation as having cost.

    It writes a ``cost-state`` line to the transcript when its process ends,
    and a resumed or copied conversation starts its running total from there.
    Read before that process starts. None when nothing was saved.
    """
    if not session_id or not re.fullmatch(r"[\w-]+", session_id):
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    found = None
    # The folder's name comes from the directory the conversation began in,
    # which a tab may have left, so the id is looked for in all of them.
    for path in Path(config, "projects").glob(f"*/{session_id}.jsonl"):
        try:
            with path.open("rb") as handle:
                for line in handle:
                    if b'"cost-state"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                        if record.get("type") == "cost-state":
                            found = float(record["totalCostUSD"])
                    except (AttributeError, KeyError, TypeError, ValueError):
                        continue
        except OSError:
            continue
    return found


def add(amount: float, provider: str = "codex") -> None:
    """Count a cost that is not a running total, such as a Codex estimate."""
    with _lock:
        data = _read(writing=True)
        section = _section(data, provider)
        _count_cost(section, max(0.0, float(amount)))
        _write(data)


def record(
    session_id: str, total_cost: Any, provider: str = "claude", base: float | None = None
) -> float | None:
    """Count one reply. Returns its cost, or None when none was reported.

    ``base`` is what the conversation had cost before this process started,
    when that is known; otherwise the last total counted here is used.
    """
    try:
        total = float(total_cost)
    except (TypeError, ValueError):
        return None
    if total < 0:
        return None
    with _lock:
        data = _read(writing=True)
        section = _section(data, provider)
        totals = section.get("session_totals")
        totals = totals if isinstance(totals, dict) else {}
        before = float(totals.get(session_id) or 0.0) if session_id else 0.0
        before = before if base is None else base
        # A smaller total is a new run of the CLI that did not carry the old one.
        cost = total - before if total >= before else total
        if session_id:
            totals[session_id] = total
            # Kept bounded: only recent sessions are resumed.
            section["session_totals"] = dict(list(totals.items())[-200:])
        _count_cost(section, cost)
        _write(data)
    return cost


def money(amount: float) -> str:
    """Said the way a person says it: "6 cents", "$1.42"."""
    if amount < 1:
        cents = amount * 100
        if cents < 1:
            return tr("less than a cent")
        count = round(cents)
        return tr("1 cent") if count == 1 else tr("{count} cents", count=count)
    return f"${amount:,.2f}"


def summary(provider: str = "claude") -> str:
    return tr(
        "API credits: {spent} spent of {limit}, at most {message} a message",
        spent=money(spent(provider)),
        limit=money(overall_limit(provider)),
        message=money(message_limit(provider)),
    )


def claude_env(env: dict[str, str], key: str) -> dict[str, str]:
    """A Claude process's environment charged to ``key`` and to nothing else."""
    charged = {name: value for name, value in env.items() if name not in REDIRECTS}
    charged["ANTHROPIC_API_KEY"] = key
    return charged


def codex_args() -> tuple[str, ...]:
    """Codex config that sends requests, and the key, only to api.openai.com.

    A provider of BlindPilot's own rather than Codex's built-in "openai", which
    would use the ChatGPT sign-in and honour OPENAI_BASE_URL. ``-c`` parses
    each value as TOML, so strings are quoted.
    """
    provider = f"model_providers.{CODEX_PROVIDER_ID}"
    overrides = (
        ("model_provider", json.dumps(CODEX_PROVIDER_ID)),
        (f"{provider}.name", json.dumps("OpenAI API credits")),
        (f"{provider}.base_url", json.dumps(OPENAI_BASE_URL)),
        (f"{provider}.env_key", json.dumps(CODEX_KEY_ENV)),
        (f"{provider}.wire_api", json.dumps("responses")),
    )
    args: list[str] = []
    for name, value in overrides:
        args += ["-c", f"{name}={value}"]
    return tuple(args)


def codex_env(env: dict[str, str], key: str) -> dict[str, str]:
    """A Codex process's environment with ``key`` where ``codex_args`` reads it."""
    charged = dict(env)
    charged[CODEX_KEY_ENV] = key
    return charged


def subscription_charged_elsewhere(env: Mapping[str, str] | None = None, cwd: str = "") -> str:
    """Where an API key would bill a subscription tab, or "" when nothing does.

    An ANTHROPIC_API_KEY or auth token in the environment, or an apiKeyHelper
    or key in a Claude Code settings file, makes ``claude -p`` use it instead
    of the subscription. A ``claude setup-token`` sign-in
    (CLAUDE_CODE_OAUTH_TOKEN) belongs to the subscription and does not count.
    """
    source: Mapping[str, str] = os.environ if env is None else env
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        if source.get(name):
            return tr("the {name} environment variable", name=name)
    config = source.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    files = [Path(config) / "settings.json"]
    if cwd:
        files += [
            Path(cwd) / ".claude" / "settings.json",
            Path(cwd) / ".claude" / "settings.local.json",
        ]
    for path in files:
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(settings, dict):
            continue
        if settings.get("apiKeyHelper"):
            return tr("the apiKeyHelper in {path}", path=path)
        configured = settings.get("env")
        if isinstance(configured, dict) and (
            configured.get("ANTHROPIC_API_KEY") or configured.get("ANTHROPIC_AUTH_TOKEN")
        ):
            return tr("the key in {path}", path=path)
    return ""
