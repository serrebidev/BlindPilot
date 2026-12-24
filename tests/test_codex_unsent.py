"""A message Codex refused before its turn began goes back to the prompt."""

from __future__ import annotations

import pytest

from backend_workers.codex_worker import CodexWorker


@pytest.mark.parametrize(
    "detail, request_, compact, unsent",
    [
        ("Codex could not resume this conversation", None, False, True),
        # Held and sent again when the limit resets.
        ("You've hit your usage limit.", None, False, False),
        # Not a typed message: a review or goal, and a compaction.
        ("Codex could not start the turn", ("review/start", {}), False, False),
        ("Codex could not resume this conversation", None, True, False),
    ],
)
def test_only_a_refused_message_goes_back(detail, request_, compact, unsent):
    worker = object.__new__(CodexWorker)
    worker._request, worker._compact = request_, compact
    worker._note_unsent(detail)
    assert worker.prompt_unsent is unsent
