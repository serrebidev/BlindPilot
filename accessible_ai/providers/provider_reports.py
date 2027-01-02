"""Usage, cost and balance reports for Chat accounts.

A report answers what one account holds: credits used, what is left, and what
the balance is, when the provider says so. Unknown values stay unknown --
nothing here estimates a bill. Adapters are small and per-provider; a failure
becomes a report with an error note, never zeros.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpx

from localization import tr

from accessible_ai.models import Account, PROVIDER_LABELS
from accessible_ai.storage.credentials import CredentialStore


@dataclass
class UsageReport:
    """One account's usage state, as far as its provider reports it."""

    provider: str = ""
    account_name: str = ""
    checked_at: str = ""
    usage: float | None = None  # Spent/requests count as the provider names it.
    limit_remaining: float | None = None
    balance: float | None = None
    is_free_tier: bool | None = None
    usage_today: float | None = None  # Since midnight UTC.
    free_requests_used: int | None = None  # Requests to free models, same day.
    free_requests_limit: int | None = None
    note: str = ""
    error: str = ""


def _get_json(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        response = client.get(url, headers=headers)
        response.raise_for_status()
        data = response.json()
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def openrouter_report(account: Account, credentials: CredentialStore) -> UsageReport:
    """OpenRouter's key and credit endpoints, verified against its docs."""
    report = UsageReport(
        provider="openrouter",
        account_name=account.name,
        checked_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    key = credentials.get_api_key(int(account.id)).strip() if account.id is not None else ""
    if not key:
        report.error = tr(
            "No API key is saved for this account. Add one with Edit in Chat, Accounts."
        )
        return report
    headers = {"Authorization": f"Bearer {key}"}
    base = account.base_url.rstrip("/") + "/"
    try:
        current = _get_json(urljoin(base, "key"), headers, float(account.timeout_seconds))
    except httpx.HTTPStatusError as exc:
        # str(exc) ends with a link to MDN's page on the status, read out in full.
        status = exc.response.status_code
        report.error = (
            tr("OpenRouter did not accept the API key (401).")
            if status == 401
            else tr(
                "Could not check OpenRouter usage: OpenRouter answered {status}.", status=status
            )
        )
        return report
    except (httpx.HTTPError, ValueError) as exc:
        report.error = tr("Could not check OpenRouter usage: {exc}", exc=exc)
        return report
    data = current.get("data") if isinstance(current.get("data"), dict) else {}
    report.usage = _number(data.get("usage"))
    report.limit_remaining = _number(data.get("limit_remaining"))
    if "is_free_tier" in data:
        report.is_free_tier = bool(data["is_free_tier"])
    report.usage_today = _number(data.get("usage_daily"))
    free = data.get("free_model_daily_requests")
    if isinstance(free, dict):
        used, limit = _number(free.get("used")), _number(free.get("limit"))
        if used is not None and limit is not None:
            report.free_requests_used, report.free_requests_limit = int(used), int(limit)
    try:
        credit_payload = _get_json(
            urljoin(base, "credits"), headers, float(account.timeout_seconds)
        )
        funds = credit_payload.get("data")
        if isinstance(funds, dict):
            bought = _number(funds.get("total_credits"))
            spent = _number(funds.get("total_usage"))
            if bought is not None and spent is not None:
                report.balance = bought - spent
        else:
            report.balance = _number(funds)
    except (httpx.HTTPError, ValueError):
        report.note = tr("Balance endpoint unavailable; usage above still applies.")
    return report


def deepseek_report(account: Account, credentials: CredentialStore) -> UsageReport:
    """DeepSeek's balance, one line for each currency the account holds."""
    report = UsageReport(
        provider="deepseek",
        account_name=account.name,
        checked_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    key = credentials.get_api_key(int(account.id)).strip() if account.id is not None else ""
    if not key:
        report.error = tr(
            "No API key is saved for this account. Add one with Edit in Chat, Accounts."
        )
        return report
    try:
        # Not under the /v1 the chat address carries.
        payload = _get_json(
            urljoin(account.base_url, "/user/balance"),
            {"Authorization": f"Bearer {key}"},
            float(account.timeout_seconds),
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        report.error = (
            tr("DeepSeek did not accept the API key (401).")
            if status == 401
            else tr("Could not check the DeepSeek balance: it answered {status}.", status=status)
        )
        return report
    except (httpx.HTTPError, ValueError) as exc:
        report.error = tr("Could not check the DeepSeek balance: {error}", error=exc)
        return report
    balances = payload.get("balance_infos")
    lines = [
        tr(
            "Balance: {total} {currency}, of which {granted} granted and {paid} paid in.",
            total=item.get("total_balance"),
            currency=item.get("currency"),
            granted=item.get("granted_balance"),
            paid=item.get("topped_up_balance"),
        )
        for item in (balances if isinstance(balances, list) else [])
        if isinstance(item, dict) and item.get("total_balance") is not None
    ]
    if payload.get("is_available") is False:
        lines.append(tr("DeepSeek says this is not enough to make requests."))
    report.note = "\n".join(lines)
    return report


def ollama_report(account: Account, credentials: CredentialStore) -> UsageReport:
    """Ollama keeps models locally and reports no usage or balance."""
    return UsageReport(
        provider="ollama",
        account_name=account.name,
        checked_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        note=tr("Ollama runs locally, so there is no usage or balance to report."),
    )


_ADAPTERS = {
    "openrouter": openrouter_report,
    "deepseek": deepseek_report,
    "ollama": ollama_report,
}


def usage_report(account: Account, credentials: CredentialStore) -> UsageReport:
    """The report for one account, or an honest 'not reported' note."""
    adapter = _ADAPTERS.get(account.provider)
    if adapter is None:
        return UsageReport(
            provider=account.provider,
            account_name=account.name,
            checked_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            note=tr("This provider does not publish usage for {name}.", name=account.name),
        )
    return adapter(account, credentials)


def format_report(report: UsageReport) -> str:
    """One readable block for a dialog or an announcement."""
    lines = [
        tr("Account: {name}", name=report.account_name),
        tr(
            "Provider: {provider}",
            provider=tr(PROVIDER_LABELS.get(report.provider, report.provider)),
        ),
        tr("Checked: {time}", time=report.checked_at),
    ]
    if report.error:
        lines.append(tr("Error: {error}", error=report.error))
        return "\n".join(lines)
    if report.usage is not None:
        lines.append(tr("Usage: {amount}", amount=f"{report.usage:.6g}"))
    if report.usage_today is not None:
        lines.append(tr("Usage today: {amount}", amount=f"{report.usage_today:.6g}"))
    if report.limit_remaining is not None:
        lines.append(tr("Limit remaining: {amount}", amount=f"{report.limit_remaining:.6g}"))
    if report.balance is not None:
        lines.append(tr("Balance: {amount}", amount=f"{report.balance:.6g}"))
    if report.is_free_tier is not None:
        lines.append(tr("Free tier: yes") if report.is_free_tier else tr("Free tier: no"))
    if report.free_requests_limit is not None:
        lines.append(
            tr(
                "Free model requests today: {used} of {limit}",
                used=report.free_requests_used,
                limit=report.free_requests_limit,
            )
        )
    if report.note:
        lines.append(report.note)
    if report.usage is None and report.balance is None and not report.note:
        lines.append(tr("This provider does not publish usage or balance."))
    return "\n".join(lines)
