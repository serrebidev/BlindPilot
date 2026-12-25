# SPDX-License-Identifier: MIT
"""A reopened muse.ai chat reads as it was said: decisions included.

The snapshot used to read the CLI's flattened history, whose text holds a
decision's placeholder token and nothing else -- the options live in the raw
payload's widgets, which the flattened text drops. Every decision in a
reopened chat therefore showed the raw [[hatch_widget:...]] token. These
fixtures are the real payload shape muse-cli returns for such a message
(the blind-designer Dependabot decision of 2026-12-22), trimmed of the
fields the snapshot does not read.
"""

import pytest

import museai_backend
import session_history
from test_menus_fit_what_you_are_doing import window  # noqa: F401


def _event(name, seq, **payload):
    body = {"seq": seq, "message_id": f"msg-{seq}", **payload}
    return {"event_name": name, "seq": seq, "payload": body}


def _decision_event(seq, *, picked=None, widget_id="widget-8be810b1-9102-4b79-8ebb-59f45cdfe335"):
    widget = {
        "widget_id": widget_id,
        "kind": "option",
        "data": {
            "button_style": "dotted_lines",
            "options": [
                "Push blind-designer's Dependabot config to GitHub now and check why the sync lagged",
                "Leave blind-designer's Dependabot config to the Forgejo mirror",
            ],
        },
        "display_text": "Push blind-designer's Dependabot config to GitHub now",
        "fallback_text": "- Push it\n- Leave it",
    }
    if picked is not None:
        widget["state"] = {"version": 1, "data": {"selectedText": picked}}
    return _event(
        "message.assistant",
        seq,
        role="assistant",
        status="completed",
        content=(
            "I can push the same config to GitHub directly and check why the "
            f"sync lagged, or leave it to the mirror.\n\n[[hatch_widget:{widget_id}]]"
        ),
        widgets=[widget],
    )


def _snapshot(monkeypatch, events):
    calls = []

    def fake_cli_json(args, *a, **k):
        calls.append(args)
        return {"chat_events": events}

    monkeypatch.setattr(museai_backend, "_cli_json", fake_cli_json)
    turns, sequence, _asked, _waiting = museai_backend.museai_chat_snapshot("chat-1", 40)
    assert calls and calls[0][-1] == "--raw"
    return turns, sequence


def test_snapshot_renders_an_answered_decision_instead_of_the_raw_token(monkeypatch):
    picked = "Push blind-designer's Dependabot config to GitHub now and check why the sync lagged"
    turns, sequence = _snapshot(
        monkeypatch,
        [
            _event(
                "message.user", 1, role="user", content="Make sure dependabot is on for all repos"
            ),
            _decision_event(2, picked=picked),
        ],
    )
    assert sequence == 2
    assert len(turns) == 1
    prompt, response = turns[0]
    assert prompt == "Make sure dependabot is on for all repos"
    assert "hatch_widget" not in response
    assert "or leave it to the mirror." in response
    assert "Muse asked you to choose:" in response
    assert f"Option: {picked} (answered)" in response
    assert "Option: Leave blind-designer's Dependabot config to the Forgejo mirror" in response


def test_snapshot_renders_an_unanswered_decision_with_its_options(monkeypatch):
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content="The sync lagged"),
            _decision_event(2, widget_id="widget-00000000-1111-2222-3333-444444444444"),
        ],
    )
    _prompt, response = turns[0]
    assert "hatch_widget" not in response
    assert "Muse asks you to choose:" in response
    assert "(answered)" not in response


def test_snapshot_strips_a_widget_token_even_without_a_decision(monkeypatch):
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content="Hi"),
            _event(
                "message.assistant",
                2,
                role="assistant",
                status="completed",
                content="Here is the chart.\n\n[[hatch_widget:widget-99999999-8888-7777-6666-555555555555]]",
            ),
        ],
    )
    _prompt, response = turns[0]
    assert response == "Here is the chart."
    assert "hatch_widget" not in response


def test_snapshot_keeps_a_token_the_user_quoted_and_skips_unfinished_messages(monkeypatch):
    quoted = "I'm still seeing [[hatch_widget:widget-8be810b1-9102-4b79-8ebb-59f45cdfe335]]"
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content=quoted),
            _event("message.assistant", 2, role="assistant", content="Half-written reply"),
            _event(
                "message.assistant",
                3,
                role="assistant",
                status="completed",
                content="Finished reply.",
            ),
        ],
    )
    assert turns == [(quoted, "Finished reply.")]


def _answer(seq, content):
    return _event("message.assistant", seq, role="assistant", status="completed", content=content)


def test_snapshot_moves_a_waiting_decision_after_the_latest_message(monkeypatch):
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content="Make sure dependabot is on"),
            _decision_event(2),
            _answer(3, "The sync is repaired."),
        ],
    )
    last = turns[-1][1]
    assert last.index("The sync is repaired.") < last.index("Muse asks you to choose:")
    assert last.count("Option:") == 2


@pytest.mark.parametrize(
    "picked", [None, "Leave blind-designer's Dependabot config to the Forgejo mirror"]
)
def test_snapshot_leaves_an_answered_decision_with_its_message(monkeypatch, picked):
    """Answered by a pick, or in the user's own words, which muse.ai does not mark."""
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content="Make sure dependabot is on"),
            _decision_event(2, picked=picked),
            _event("message.user", 3, role="user", content="No, I'll do it later"),
            _answer(4, "Understood."),
        ],
    )
    assert "Muse asked you to choose:" in turns[0][1]
    assert ("own words" in turns[0][1]) is (picked is None)
    assert turns[1][1] == "Understood."


def test_snapshot_keeps_older_decisions_with_their_messages(monkeypatch):
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, role="user", content="First question"),
            _decision_event(2, widget_id="widget-old"),
            _event("message.user", 3, role="user", content="Second question"),
            _decision_event(4, widget_id="widget-new"),
            _event(
                "message.assistant",
                5,
                role="assistant",
                status="completed",
                content="All done.",
            ),
        ],
    )
    assert "Muse asked you to choose:" in turns[0][1]
    assert turns[0][1].count("Option:") == 2
    second = turns[1][1]
    assert "to choose" not in second.split("All done.")[0]
    assert second.index("All done.") < second.index("Muse asks you to choose:")
    assert second.count("Option:") == 2


def test_a_chat_that_cannot_be_read_is_an_error_not_an_empty_chat(monkeypatch):
    monkeypatch.setattr(museai_backend, "_cli_json", lambda *_a, **_k: None)
    with pytest.raises(ValueError, match="could not be read"):
        museai_backend.museai_chat_snapshot("chat-1")


def test_an_unanswered_message_does_not_look_answered_by_an_older_question(monkeypatch):
    turns, _sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, content="First"),
            _decision_event(2),
            _event("message.user", 3, content="Something else"),
        ],
    )
    assert turns[-1] == ("Something else", "")


def test_snapshot_names_sent_files_and_connection_notices(monkeypatch):
    turns, sequence = _snapshot(
        monkeypatch,
        [
            _event("message.user", 1, content="Draw a cat"),
            _event("delta.presentation", 2, kind="image", display_text="cat.webp"),
            _event("delta.presentation", 3, kind="browser_task", display_text="Browsing"),
            _event(
                "message.assistant",
                4,
                content="WhatsApp is connected.",
                metadata={"message_kind": "connection_link_followup"},
            ),
        ],
    )
    assert turns == [("Draw a cat", "muse.ai sent an image: cat.webp\n\nWhatsApp is connected.")]
    assert sequence == 4


def test_the_idle_check_survives_events_it_does_not_know(monkeypatch):
    events = [
        "junk",
        {"event_name": "message.assistant", "seq": 7, "payload": ["odd"]},
        _event("delta.presentation", 8, kind="file", display_text="notes.md"),
        _event("delta.presentation", 9, kind="navigation"),
    ]
    monkeypatch.setattr(museai_backend, "_cli_json", lambda *_a, **_k: {"chat_events": events})
    assert museai_backend.museai_latest_seq("chat-1") == 8


def test_snapshot_leaves_out_a_web_search_status_line(monkeypatch):
    """The live list speaks "muse.ai: Found 19 web results for Source Canada
    phone number" as a notice (2026-12-23); a reopened chat must not show
    it either: the snapshot reads messages only, and a backend status
    event is not one."""
    events = [
        _event(
            "message.user",
            1,
            role="user",
            content="What is the phone number for the source",
        ),
        _event(
            "agent.status",
            2,
            activity_code="working",
            activity_text="Found 19 web results for Source Canada phone number",
        ),
        _event(
            "message.assistant",
            3,
            role="assistant",
            status="completed",
            content="The number is 1-866-515-5855.",
        ),
    ]
    turns, _sequence = _snapshot(monkeypatch, events)
    assert turns == [("What is the phone number for the source", "The number is 1-866-515-5855.")]


OPTIONS = [
    "Option: Push blind-designer's Dependabot config to GitHub now and check why the sync lagged",
    "Option: Leave blind-designer's Dependabot config to the Forgejo mirror",
]


def _reopened(window, monkeypatch, events):  # noqa: F811
    monkeypatch.setattr(museai_backend, "_cli_json", lambda *_a, **_k: {"chat_events": events})
    page = window.notebook.GetCurrentPage()
    monkeypatch.setattr(page, "_watch_museai_later", lambda *_a: None)
    entry = session_history.HistoryEntry("museai", "chat-1", "Chat", "", 0.0)
    page.restore_history(entry, session_history._museai_turns(entry))
    return page


def test_a_waiting_question_reopens_as_options_to_press_enter_on(window, monkeypatch):  # noqa: F811
    page = _reopened(
        window, monkeypatch, [_event("message.user", 1, content="Sync it"), _decision_event(2)]
    )
    assert [row.label for row in page._rows[-2:]] == OPTIONS
    assert [row.kind for row in page._rows[-3:]] == ["decision", "option", "option"]
    assert sum("Option:" in row.label for row in page._rows) == 2

    sent = []
    monkeypatch.setattr(page, "send_now", lambda: sent.append(page.prompt.GetValue()))
    page._open_row(page._displayed.index(page._rows[-1]))
    assert sent == [OPTIONS[1].removeprefix("Option: ")]


def test_a_settled_question_reopens_with_a_row_for_each_option(window, monkeypatch):  # noqa: F811
    page = _reopened(
        window,
        monkeypatch,
        [
            _event("message.user", 1, content="Sync it"),
            _decision_event(2),
            _event("message.user", 3, content="Later"),
            _answer(4, "Understood."),
        ],
    )
    labels = [row.label for row in page._rows]
    assert set(OPTIONS) <= set(labels)
    assert "Muse asked you to choose:" in labels and "You answered in your own words." in labels
    assert not page._pending_decision
