"""Pictures and named clicks: what the model may click, and where it lands.

The Windows path was driven live against a button in another process: the
picture matched the window, and clicks by number and by picture point both
reached the button. These tests pin the rules a stand-in session can check.
"""

import struct
import zlib
from itertools import count
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock

import pytest

from computer_tools import TOOL_DEFINITIONS, ComputerUseExecutor, desktop_reply
from computer_use import ControlRef, png, png_size, picture_size


def _png(width: int, height: int) -> bytes:
    return png(width, height, bytes(width * height * 3))


def _session(box=(100, 50, 800, 600)):
    session = Mock()
    session.list_controls.return_value = [ControlRef(1, "Button", "Save")]
    session.window_box.return_value = box
    session.control_point.return_value = (500, 300)
    session.capture.return_value = _png(400, 300)
    return session


def _call(name, **arguments):
    return {
        "type": "control_request",
        "request_id": "r",
        "request": {
            "subtype": "mcp_message",
            "server_name": "blindpilot",
            "message": {
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        },
    }


def test_png_round_trips_through_zlib_with_its_size():
    data = png(2, 1, b"\xff\x00\x00\x00\x00\xff")
    assert png_size(data) == (2, 1)
    length = struct.unpack(">I", data[33:37])[0]
    assert zlib.decompress(data[41 : 41 + length]) == b"\x00\xff\x00\x00\x00\x00\xff"


def test_pictures_keep_their_shape_and_shrink_only_when_large():
    assert picture_size(800, 600) == (800, 600)
    assert picture_size(2560, 1440) == (1280, 720)


@pytest.mark.parametrize(
    "arguments, refusal",
    [
        ({"number": 1}, "names no control"),
        ({"control": "  ", "number": 1}, "names no control"),
        ({"control": "Save"}, "not both and not neither"),
        ({"control": "Save", "number": 1, "x": 1, "y": 1}, "not both and not neither"),
        ({"control": "Save", "x": 1}, "not both and not neither"),
        ({"control": "Save", "number": 1, "button": "side"}, "left, right or middle"),
        ({"control": "Save", "number": 1, "count": 3}, "left, right or middle"),
        ({"control": "Save", "number": 9}, "List controls first"),
        ({"control": "Save", "x": 5, "y": 5}, "see_window first"),
    ],
)
def test_a_click_that_cannot_be_named_or_placed_is_refused_before_asking(arguments, refusal):
    session = _session()
    ask = Mock(return_value=True)
    executor = ComputerUseExecutor(session, Event(), ask=ask)
    executor.run("list_controls", {})
    ask.reset_mock()
    assert refusal in executor.run("click", arguments)
    ask.assert_not_called()
    session.click.assert_not_called()


def test_the_user_hears_what_is_clicked_and_a_number_clicks_its_centre():
    session = _session()
    ask = Mock(return_value=True)
    executor = ComputerUseExecutor(session, Event(), ask=ask)
    executor.run("list_controls", {})
    reply = executor.run(
        "click", {"control": "the Save button", "number": 1, "button": "right", "count": 2}
    )
    assert reply == "Clicked the Save button."
    assert ask.call_args.args[0] == "Right click twice the Save button"
    session.click.assert_called_once_with(500, 300, "right", 2)


def test_a_declined_or_rehearsed_click_does_nothing():
    session = _session()
    executor = ComputerUseExecutor(session, Event(), ask=Mock(side_effect=[True, False]))
    executor.run("list_controls", {})
    assert "did not approve" in executor.run("click", {"control": "Save", "number": 1})
    spoken = []
    rehearsal = ComputerUseExecutor(session, Event(), speak=spoken.append, rehearse=True)
    rehearsal.run("list_controls", {})
    assert "No action taken" in rehearsal.run("click", {"control": "Save", "number": 1})
    assert spoken[-1] == "Rehearsal. Would Click Save"
    session.click.assert_not_called()


def test_a_picture_point_follows_the_window_and_refuses_a_resized_one():
    session = _session(box=(100, 50, 800, 600))
    executor = ComputerUseExecutor(session, Event())
    assert "400 by 300" in executor.run("see_window", {})
    session.window_box.return_value = (300, 60, 800, 600)  # moved after the picture
    executor.run("click", {"control": "the OK button", "x": 200, "y": 150})
    session.click.assert_called_once_with(300 + 400, 60 + 300, "left", 1)
    assert "outside the last picture" in executor.run("click", {"control": "OK", "x": 400, "y": 1})
    session.window_box.return_value = (300, 60, 640, 480)
    assert "changed size" in executor.run("click", {"control": "OK", "x": 1, "y": 1})
    assert session.click.call_count == 1


def test_claude_receives_the_picture_once_and_chat_is_not_offered_it():
    session = _session()
    executor = ComputerUseExecutor(session, Event())
    reply = desktop_reply(_call("see_window"), executor)
    content = reply["response"]["response"]["mcp_response"]["result"]["content"]
    assert [part["type"] for part in content] == ["text", "image"]
    assert content[1]["mimeType"] == "image/png"
    again = desktop_reply(_call("list_controls"), executor)
    assert "image" not in str(again["response"]["response"]["mcp_response"]["result"]["content"])
    listed = desktop_reply(
        {
            **_call("x"),
            "request": {**_call("x")["request"], "message": {"id": 2, "method": "tools/list"}},
        }
    )
    names = [
        tool["name"] for tool in listed["response"]["response"]["mcp_response"]["result"]["tools"]
    ]
    assert {"see_window", "click"} <= set(names)
    assert "see_window" not in [tool["function"]["name"] for tool in TOOL_DEFINITIONS]


def test_a_changed_control_is_not_clicked():
    session = _session()
    executor = ComputerUseExecutor(session, Event())
    executor.run("list_controls", {})
    session.list_controls.return_value = [ControlRef(1, "Button", "Delete")]
    assert "changed" in executor.run("click", {"control": "Save", "number": 1})
    session.click.assert_not_called()


class FakeElement:
    def __init__(self, role, title="", children=()):
        self.role, self.title, self.kids = role, title, list(children)

    def attribute(self, name):
        return {"AXRole": self.role, "AXTitle": self.title}.get(name, "")

    def children(self):
        return self.kids


def test_mac_clicks_and_presses_the_control_list_controls_numbered():
    """The old Mac walk numbered unnamed groups that the list skipped."""
    import computer_use_mac as mac

    save = FakeElement("AXButton", "Save")
    window = FakeElement("AXWindow", "", [FakeElement("", "", [save])])
    session = mac.MacAXSession()
    session._window = lambda: window
    assert [ref.describe() for ref in session.list_controls()] == ["1. AXButton: Save"]
    assert session._control(1) is save


def test_linux_refuses_a_point_outside_the_target_window(monkeypatch):
    import computer_use_linux as linux
    from computer_use import ComputerUseError

    session = linux.LinuxAtspiSession()
    monkeypatch.setattr(session, "window_box", lambda: (10, 20, 100, 50))
    with pytest.raises(ComputerUseError, match="outside"):
        session.click(5, 30)
    with pytest.raises(ComputerUseError, match="left, right or middle"):
        session.click(20, 30, "side")


@pytest.mark.parametrize("comes_forward, clicked", [(True, True), (False, False)])
def test_linux_clicks_only_once_the_target_window_is_in_front(monkeypatch, comes_forward, clicked):
    """Live under Orca, BlindPilot's window covered gedit until gedit took focus."""
    import computer_use_linux as linux
    from computer_use import ComputerUseError

    mice = []

    class Tree:
        atspi = SimpleNamespace(atspi_component_grab_focus=lambda component: True)

        def at_point(self, window, x, y):
            return [11, 12]

        def iface(self, getter, handle):
            return 7

        def _call(self, function, *args):
            return function(*args)

        def active(self, window):
            return comes_forward

        def mouse(self, x, y, event):
            mice.append((x, y, event))
            return True

        def release(self):
            pass

    monkeypatch.setattr(linux, "_Tree", Tree)
    monotonic = count()
    monkeypatch.setattr(linux.time, "monotonic", lambda: next(monotonic))
    monkeypatch.setattr(linux.time, "sleep", lambda _seconds: None)
    session = linux.LinuxAtspiSession()
    monkeypatch.setattr(session, "window_box", lambda: (10, 20, 100, 50))
    monkeypatch.setattr(session, "_window", lambda tree: 3)
    if clicked:
        assert session.click(20, 30) == "Clicked at 20, 30."
        assert mice == [(20, 30, "b1c")]
    else:
        with pytest.raises(ComputerUseError, match="did not come to the front"):
            session.click(20, 30)
        assert mice == []


@pytest.mark.parametrize("comes_forward", [True, False])
def test_mac_brings_the_app_forward_before_a_picture(monkeypatch, comes_forward):
    """AXRaise left the app behind Finder, so the picture showed Finder."""
    import computer_use_mac as mac
    from computer_use import ComputerUseError

    asked = []
    clock = count()
    monkeypatch.setattr(mac.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(mac.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(mac, "_cf_string", lambda name: name)
    monkeypatch.setattr(mac, "_foundation", lambda: None)
    monkeypatch.setattr(mac, "_P", SimpleNamespace(in_dll=lambda *_a: SimpleNamespace(value=1)))
    services = SimpleNamespace(AXUIElementSetAttributeValue=lambda *call: asked.append(call))
    monkeypatch.setattr(mac, "_services", lambda: services)
    session = mac.MacAXSession()
    session._app = SimpleNamespace(handle=5, flag=lambda _name: comes_forward)
    monkeypatch.setattr(session, "window_box", lambda: (0, 0, 10, 10))
    run = Mock(side_effect=RuntimeError("picture taken"))
    monkeypatch.setattr(mac.subprocess, "run", run)
    error = RuntimeError if comes_forward else ComputerUseError
    with pytest.raises(error, match="picture taken" if comes_forward else "brought forward"):
        session.capture()
    assert asked == [(5, "AXFrontmost", 1)]
    assert run.called is comes_forward


def test_action_failure_is_localized_only_for_the_person(monkeypatch):
    import localization
    from computer_use import ComputerUseError

    monkeypatch.setattr(
        localization,
        "_catalog",
        {
            "Control {number} is not on screen.": "Nie widać kontrolki {number}.",
            "Could not act: {reason}": "Błąd. {reason}",
            "Press {control}": "Naciśnij {control}",
        },
    )
    session = _session()
    session.press.side_effect = ComputerUseError("Control {number} is not on screen.", number=1)
    spoken = []
    executor = ComputerUseExecutor(session, Event(), speak=spoken.append)
    assert executor.run("list_controls", {}) == "1. Button: Save"
    assert (
        executor.run("press_control", {"number": 1}) == "Could not act: Control 1 is not on screen."
    )
    assert spoken[-2:] == ["Naciśnij 1. Button: Save", "Błąd. Nie widać kontrolki 1."]


@pytest.mark.parametrize("language", ["it", "pl"])
def test_rehearsal_confirmation_and_tool_reply_keep_the_control_name(monkeypatch, language):
    import localization

    catalog = localization.CATALOGS[language]
    monkeypatch.setattr(localization, "_catalog", catalog)
    spoken = []
    executor = ComputerUseExecutor(_session(), Event(), speak=spoken.append, rehearse=True)
    executor.run("list_controls", {})
    result = executor.run("click", {"number": 1, "control": "Save {file}", "button": "right"})
    assert result == "Rehearsal. Would Right click Save {file}. No action taken."
    action = catalog["Right click {control}"].format(control="Save {file}")
    assert spoken[-1] == catalog["Rehearsal. Would {action}"].format(action=action)
