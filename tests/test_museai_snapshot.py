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

import museai_backend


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
    turns, sequence = museai_backend.museai_chat_snapshot("chat-1", 40)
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
