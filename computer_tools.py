"""Computer-use tool definitions and the bounded executor for one turn.

The model chooses actions from the target window's numbered accessibility
tree. Each action validates the window first (inside `ComputerUseSession`),
and the executor enforces the per-turn bound and optional per-action approval.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from computer_use import ComputerUseError, ControlRef

MAX_ACTIONS_PER_TURN = 25

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_controls",
            "description": "List the target window's controls as a numbered tree.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_control",
            "description": "Press the numbered control from the last list.",
            "parameters": {
                "type": "object",
                "properties": {"number": {"type": "integer"}},
                "required": ["number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_control_text",
            "description": "Set text on the numbered control.",
            "parameters": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["number", "text"],
            },
        },
    },
]


@dataclass
class ComputerUseExecutor:
    """Runs client-side computer-use calls for one turn, with a bound."""

    session: Any
    cancel: Any
    ask: Callable[[str], bool] | None = None
    actions_taken: int = 0
    prepare: Callable[[], str] | None = None
    speak: Callable[[str], None] | None = None
    rehearse: bool = False
    controls: dict[int, ControlRef] = field(default_factory=dict)

    def bound_hit(self) -> bool:
        return self.actions_taken >= MAX_ACTIONS_PER_TURN

    def _stopped(self) -> bool:
        return self.cancel() if callable(self.cancel) else self.cancel.is_set()

    def run(self, name: str, args: dict[str, Any]) -> str:
        """Run one tool call; the result becomes the tool's reply text."""
        if self.bound_hit():
            return f"This turn used its {MAX_ACTIONS_PER_TURN} actions. Continue next turn."
        if self._stopped():
            return "Stopped. No more actions will run."
        if name not in ("list_controls", "press_control", "set_control_text"):
            return f"Unknown computer-use tool {name!r}."
        if name == "set_control_text" and not isinstance(args.get("text"), str):
            return "Provide the text to set."
        self.actions_taken += 1
        number = 0
        try:
            title = self.prepare() if self.prepare else ""
            if self._stopped():
                return "Stopped."
            if name == "list_controls":
                label = "Read the accessible controls and send their names to the model"
            else:
                number = args.get("number", 0)
                if type(number) is not int or number not in self.controls:
                    return "List controls first and choose a number from that list."
                label = ("Press " if name == "press_control" else "Set text on ") + self.controls[
                    number
                ].describe()
                if name == "set_control_text":
                    label += f" to {args['text']!r}"
                if self.rehearse:
                    label = f"Rehearsal. Would {label}"
                    if self.speak:
                        self.speak(label)
                    return label + ". No action taken."
            if title:
                label = f"{title}. {label}"
            if self.ask is not None:
                if not self.ask(label):
                    return "Skipped. The user did not approve."
            elif self.speak:
                self.speak(label)
            if self._stopped():
                return "Stopped."
            if name == "list_controls":
                self.controls = {ref.number: ref for ref in self.session.list_controls()}
                return "\n".join(ref.describe() for ref in self.controls.values())
            current = {ref.number: ref for ref in self.session.list_controls()}
            if current.get(number) != self.controls[number]:
                self.controls.clear()
                return "That control changed. List controls again."
            if self._stopped():
                return "Stopped."
            if name == "press_control":
                return self.session.press(number)
            return self.session.set_value(number, args["text"])
        except (ComputerUseError, OSError) as exc:
            return f"Could not act: {exc}"


def desktop_reply(event: dict, executor: ComputerUseExecutor | None = None) -> dict | None:
    """Answer Claude Code's in-process SDK MCP requests, without a listening socket."""
    request = event.get("request")
    if (
        not isinstance(request, dict)
        or request.get("subtype") != "mcp_message"
        or request.get("server_name") != "blindpilot"
    ):
        return None
    message = request.get("message")
    if not isinstance(message, dict):
        return None
    method = message.get("method")
    result: dict = {}
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "serverInfo": {"name": "blindpilot", "version": "1"},
            "capabilities": {"tools": {}},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": tool["name"],
                    "description": tool["description"],
                    "inputSchema": tool["parameters"],
                }
                for tool in (item["function"] for item in TOOL_DEFINITIONS)
            ]
        }
    elif method == "tools/call":
        if executor is None:
            return None
        params = message.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("arguments", {}), dict):
            return None
        try:
            text = executor.run(str(params.get("name")), params.get("arguments", {}))
        except Exception:
            text = "Computer Use could not reach the target window. Check the app and try again."
        result = {"content": [{"type": "text", "text": text}]}
    elif method not in ("notifications/initialized", "ping", "notifications/cancelled"):
        return None
    body = {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
    return {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": event.get("request_id"),
            "response": {"mcp_response": body},
        },
    }
