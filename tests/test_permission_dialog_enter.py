"""Enter in a permission or plan dialog's request text means the safe answer.

`PermissionDialog` opens with its read-only request (or plan) text focused
and Deny -- Keep planning, for a plan -- as the default button. But the text
is a multi-line control, which takes Enter for itself, so the default button
never saw the key and Enter did nothing from the control a person is
actually reading. `_on_key` now gives unmodified Enter in that text the
default's meaning.

Driven on a stub, the way `test_conversation_dialog_keys.py` drives the
history dialogs: the handler reads the key, its modifiers and which control
has focus, and nothing else.
"""

from __future__ import annotations

import pytest

import blindpilot_app as app
from doubles import KeyEvent

DENY = app.PermissionDialog.DENY


def _stub(focus: str = "details"):
    stub = type("PermissionDialogStub", (), {})()
    stub.DENY = DENY
    stub._details = object()
    stub._reason = object()
    stub._button = object()
    stub.ended: list[int] = []
    stub.EndModal = stub.ended.append
    focused = {"details": stub._details, "reason": stub._reason, "button": stub._button}[focus]
    stub.FindFocus = lambda: focused
    return stub


def _press(stub, key: int, **modifiers: bool) -> KeyEvent:
    event = KeyEvent(key, **modifiers)
    app.PermissionDialog._on_key(stub, event)
    return event


def test_enter_in_the_request_text_denies():
    stub = _stub()

    event = _press(stub, app.wx.WXK_RETURN)

    assert stub.ended == [DENY]
    assert not event.skipped


def test_numpad_enter_in_the_plan_text_keeps_planning():
    """For ExitPlanMode the DENY result is Keep planning (see test_plan_hold)."""
    stub = _stub()

    _press(stub, app.wx.WXK_NUMPAD_ENTER)

    assert stub.ended == [DENY]


@pytest.mark.parametrize(
    "modifiers",
    [{"shift": True}, {"control": True}, {"alt": True}, {"cmd": True}],
)
def test_modified_enter_in_the_text_is_not_an_answer(modifiers):
    stub = _stub()

    event = _press(stub, app.wx.WXK_RETURN, **modifiers)

    assert stub.ended == []
    assert event.skipped


@pytest.mark.parametrize("focus", ["reason", "button"])
def test_enter_elsewhere_reaches_its_own_control(focus):
    """The reason field's Enter and a focused button's Enter are theirs:
    an explicit Allow or Approve button must still be what Enter presses."""
    stub = _stub(focus)

    event = _press(stub, app.wx.WXK_RETURN)

    assert stub.ended == []
    assert event.skipped


@pytest.mark.parametrize(
    "key", ["WXK_LEFT", "WXK_RIGHT", "WXK_UP", "WXK_DOWN", "WXK_HOME", "WXK_END"]
)
def test_text_navigation_keys_still_move_through_the_request(key):
    stub = _stub()

    event = _press(stub, getattr(app.wx, key))

    assert stub.ended == []
    assert event.skipped


def test_the_real_dialog_keeps_deny_as_its_default_and_escape():
    """The handler is an addition, not a change of defaults: Deny stays the
    default button and the Escape answer for both dialog shapes."""
    wx_app = app.wx.GetApp() or app.wx.App(False)
    for tool, payload in (
        ("Bash", {"command": "git push"}),
        ("ExitPlanMode", {"plan": "1. Fix it"}),
    ):
        dlg = app.PermissionDialog(None, app.BACKEND_CLAUDE, tool, payload, True)
        try:
            assert dlg.GetEscapeId() == DENY
            assert dlg.GetDefaultItem().GetId() == DENY
            assert not dlg._details.IsEditable()
        finally:
            dlg.Destroy()
    assert wx_app
