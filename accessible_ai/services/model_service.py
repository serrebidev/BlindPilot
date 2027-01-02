from __future__ import annotations

from typing import Any

from localization import tr

from accessible_ai.models import Account
from accessible_ai.providers.factory import create_provider
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database


class ModelService:
    def __init__(self, db: Database, credentials: CredentialStore):
        self.db = db
        self.credentials = credentials

    def cached_models(self, account: Account, order: str = "name_ascending") -> list[str]:
        if account.id is None:
            return []
        return self.db.get_cached_models(int(account.id), order)

    def model_details(self, account: Account, model: str) -> dict[str, Any]:
        """What the provider's list said about one model, {} when nothing is known.

        ``context_window`` and ``max_output_tokens`` in tokens, ``efforts`` the
        thinking levels, and for Claude ``thinking_types``. Each is optional.
        """
        if account.id is None:
            return {}
        return self.db.get_model_details(int(account.id), model)

    def refresh_models(self, account: Account) -> list[str]:
        if account.id is None:
            raise ValueError(tr("Account must be saved before refreshing models"))
        provider = create_provider(account, self.credentials)
        models = provider.list_models()
        self.db.replace_model_cache(
            int(account.id), models, provider.model_published_at(), provider.model_details()
        )
        return models
