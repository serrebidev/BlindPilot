"""Desktop control needs both an explicit opt-in and live consent."""

from threading import Event
from unittest.mock import Mock

from computer_tools import ComputerUseExecutor, desktop_reply
from computer_use import ControlRef


def _request(method, **params):
    return {
        "type": "control_request",
        "request_id": "request",
        "request": {
            "subtype": "mcp_message",
            "server_name": "blindpilot",
            "message": {"id": 3, "method": method, "params": params},
        },
    }


def test_claude_gets_metadata_before_a_turn_but_actions_need_a_turn():
    reply = desktop_reply(_request("tools/list"))
    body = reply["response"]["response"]["mcp_response"]
    assert body["id"] == 3
    assert "press_control" in [tool["name"] for tool in body["result"]["tools"]]
    action = _request("tools/call", name="list_controls")
    assert desktop_reply(action) is None
    session = Mock()
    session.list_controls.return_value = [ControlRef(1, "Button", "Save")]
    reply = desktop_reply(action, ComputerUseExecutor(session, Event(), ask=lambda label: True))
    assert "Button: Save" in str(reply)
    action["request"]["server_name"] = "other"
    assert desktop_reply(action, ComputerUseExecutor(session, Event())) is None


def test_the_control_must_still_be_the_one_the_user_approved():
    session = Mock()
    session.list_controls.side_effect = [
        [ControlRef(1, "Button", "Save")],
        [ControlRef(1, "Button", "Delete")],
    ]
    ask = Mock(return_value=True)
    executor = ComputerUseExecutor(session, Event(), ask=ask)
    assert "List controls" in executor.run("press_control", {"number": 1})
    executor.run("list_controls", {})
    assert "changed" in executor.run("press_control", {"number": 1})
    assert "Save" in ask.call_args.args[0]
    session.press.assert_not_called()


def test_stopping_during_approval_prevents_the_action():
    session = Mock()
    session.list_controls.return_value = [ControlRef(1, "Button", "Save")]
    stop = Event()
    executor = ComputerUseExecutor(session, stop)
    executor.run("list_controls", {})

    def stop_during_approval(label):
        stop.set()
        return True

    executor.ask = stop_during_approval
    assert "Stopped" in executor.run("press_control", {"number": 1})
    session.press.assert_not_called()


def test_rehearsal_announces_the_requested_change_without_acting():
    session = Mock()
    session.list_controls.return_value = [ControlRef(1, "Edit", "Name")]
    spoken = []
    executor = ComputerUseExecutor(session, Event(), rehearse=True, speak=spoken.append)
    executor.run("list_controls", {})
    executor.run("set_control_text", {"number": 1, "text": "Sample"})
    assert "Rehearsal" in spoken[-1] and "Sample" in spoken[-1]
    session.set_value.assert_not_called()
