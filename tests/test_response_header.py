# SPDX-License-Identifier: MIT
"""A response's header row announces the words the response begins with.

The header used to announce only "Response N", so arrowing to the bottom
of the list for the newest message landed on a number, and the message's
own words sat in the rows above it. The header now carries the opening
words: at once for a finished response, and in place -- the same row --
as a streamed response's first block lands.
"""

from __future__ import annotations

from types import MethodType

import blindpilot_app as app
from markdown_rows import parse_response, response_header_label


def test_parse_response_names_its_header_with_the_opening_words():
    rows = parse_response("The sync is repaired.\n\nDetails follow.", 7)
    assert rows[0].label == "Response 7: The sync is repaired."
    assert rows[0].payload.startswith("The sync is repaired.")


def test_an_empty_response_keeps_the_bare_header():
    rows = parse_response("", 7)
    assert rows[0].label == "Response 7"
    assert response_header_label(7) == "Response 7"


class _Panel:
    """The slice of SessionPanel the streamed-header path touches."""

    def __init__(self) -> None:
        self._rows: list = []
        self._stream_response = None
        self._response_count = 0
        self._live_answer = None
        self._session_backend = "museai"
        self._begin_stream_response = MethodType(app.SessionPanel._begin_stream_response, self)
        self._add_live_answer_rows = MethodType(app.SessionPanel._add_live_answer_rows, self)


def test_a_streamed_header_updates_in_place_as_its_text_lands():
    panel = _Panel()
    number = panel._begin_stream_response()
    header = panel._rows[0]
    assert header.label == "Response 1"

    panel._live_answer = [number, "muse.ai", "The sync is repaired.", 0, 0]
    panel._add_live_answer_rows(final=True)

    assert panel._rows[0] is header
    assert header.label == "Response 1: The sync is repaired."
