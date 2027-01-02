"""Computer-use tool definitions and the bounded executor for one turn.

The model chooses actions from the target window's numbered accessibility
tree. Each action validates the window first (inside `ComputerUseSession`),
and the executor enforces the per-turn bound and optional per-action approval.

`click` is the route for controls the tree cannot press. It needs a spoken
name for what it clicks, because a blind user cannot approve or follow
"click at 540, 400". A point comes from the last `see_window` picture and is
kept relative to the window, so a window that moved is still clicked right.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Callable

from computer_use import BUTTONS, ComputerUseError, ControlRef, png_size
from localization import tr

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
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": (
                "Click a control the tree cannot press. Give a numbered control from "
                "the last list, or x and y from the last see_window picture, never "
                "both. Always name what you click in control, such as 'the Save "
                "button, bottom right': the user cannot see the screen, and a click "
                "with no name is refused."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "control": {
                        "type": "string",
                        "description": "What is clicked, in words the user understands.",
                    },
                    "number": {"type": "integer"},
                    "x": {"type": "integer", "description": "Picture x, 0 at the left."},
                    "y": {"type": "integer", "description": "Picture y, 0 at the top."},
                    "button": {"type": "string", "enum": list(BUTTONS)},
                    "count": {"type": "integer", "enum": [1, 2]},
                },
                "required": ["control"],
            },
        },
    },
]

# Pictures reach the model only through Claude Code, whose tool results can
# carry images. Chat's tool results are text, so Chat is not offered this.
SEE_WINDOW: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "see_window",
        "description": (
            "Take a picture of the target window. Use it when list_controls does "
            "not show what you need. Coordinates in the picture start at its top left."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}
_TOOLS = ("list_controls", "press_control", "set_control_text", "click", "see_window")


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
    # Picture width and height, and the window size it was taken at.
    picture: tuple[int, int, int, int] | None = None
    # The last picture's PNG, collected once by the Claude reply.
    image: bytes | None = None

    def bound_hit(self) -> bool:
        return self.actions_taken >= MAX_ACTIONS_PER_TURN

    def _stopped(self) -> bool:
        return self.cancel() if callable(self.cancel) else self.cancel.is_set()

    def _click_refusal(self, args: dict[str, Any]) -> str:
        control = args.get("control")
        if not isinstance(control, str) or not control.strip():
            return (
                "Refused: the click names no control. The user cannot see the screen. "
                "Say what you are clicking, or look again until you can name it."
            )
        number, x, y = args.get("number"), args.get("x"), args.get("y")
        point = type(x) is int and type(y) is int
        if (number is None) == (not point) or (x is None) != (y is None):
            return "Nothing was done. Give a number, or x and y, not both and not neither."
        if (args.get("button") or "left") not in BUTTONS or (args.get("count") or 1) not in (1, 2):
            return "Use the left, right or middle button, once or twice."
        if number is not None and (type(number) is not int or number not in self.controls):
            return "List controls first and choose a number from that list."
        if isinstance(x, int) and isinstance(y, int):
            if self.picture is None:
                return "Take a picture with see_window first, then click a point in it."
            if not (0 <= x < self.picture[0] and 0 <= y < self.picture[1]):
                return "That point is outside the last picture."
        return ""

    def _click(self, args: dict[str, Any]) -> str:
        """Find the screen point now, after approval: the window may have moved."""
        number = args.get("number")
        if number is not None:
            current = {ref.number: ref for ref in self.session.list_controls()}
            if current.get(number) != self.controls[number]:
                self.controls.clear()
                return "That control changed. List controls again."
            x, y = self.session.control_point(number)
        else:
            assert self.picture is not None
            picture_w, picture_h, width, height = self.picture
            left, top, now_w, now_h = self.session.window_box()
            if (now_w, now_h) != (width, height):
                self.picture = None
                return "The window changed size. Take a new picture first."
            x = left + args["x"] * width // picture_w
            y = top + args["y"] * height // picture_h
        if self._stopped():
            return "Stopped."
        self.session.click(x, y, args.get("button") or "left", args.get("count") or 1)
        return f"Clicked {args['control'].strip()}."

    def _rehearsed(self, action: str, fields: dict[str, str]) -> str:
        """Say what would happen in the person's language; tell the model in English."""
        if self.speak:
            self.speak(tr("Rehearsal. Would {action}", action=tr(action, **fields)))
        return f"Rehearsal. Would {action.format(**fields)}. No action taken."

    def run(self, name: str, args: dict[str, Any]) -> str:
        """Run one tool call; the result becomes the tool's reply text."""
        if self.bound_hit():
            return f"This turn used its {MAX_ACTIONS_PER_TURN} actions. Continue next turn."
        if self._stopped():
            return "Stopped. No more actions will run."
        if name not in _TOOLS:
            return f"Unknown computer-use tool {name!r}."
        if name == "set_control_text" and not isinstance(args.get("text"), str):
            return "Provide the text to set."
        if name == "click":
            refused = self._click_refusal(args)
            if refused:
                return refused
        self.actions_taken += 1
        number = 0
        try:
            title = self.prepare() if self.prepare else ""
            if self._stopped():
                return "Stopped."
            if name == "list_controls":
                shown = tr("Read the accessible controls and send their names to the model")
            elif name == "see_window":
                shown = tr("Take a picture of the window and send it to the model")
            elif name == "click":
                action = _click_action(args)
                fields = {"control": args["control"].strip()}
                if self.rehearse:
                    return self._rehearsed(action, fields)
                shown = tr(action, **fields)
            else:
                number = args.get("number", 0)
                if type(number) is not int or number not in self.controls:
                    return "List controls first and choose a number from that list."
                fields = {"control": self.controls[number].describe()}
                action = "Press {control}"
                if name == "set_control_text":
                    action = "Set text on {control} to {text}"
                    fields["text"] = repr(args["text"])
                if self.rehearse:
                    return self._rehearsed(action, fields)
                shown = tr(action, **fields)
            if title:
                shown = f"{title}. {shown}"
            if self.ask is not None:
                if not self.ask(shown):
                    return "Skipped. The user did not approve."
            elif self.speak:
                self.speak(shown)
            if self._stopped():
                return "Stopped."
            if name == "list_controls":
                self.controls = {ref.number: ref for ref in self.session.list_controls()}
                return "\n".join(ref.describe() for ref in self.controls.values())
            if name == "see_window":
                data = self.session.capture()
                _left, _top, width, height = self.session.window_box()
                picture_w, picture_h = png_size(data)
                self.picture = (picture_w, picture_h, width, height)
                self.image = data
                return (
                    f"A picture of the window, {picture_w} by {picture_h}. "
                    "Use its coordinates with click."
                )
            if name == "click":
                return self._click(args)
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
            if self.speak and not self._stopped():
                reason = exc.spoken if isinstance(exc, ComputerUseError) else str(exc)
                self.speak(tr("Could not act: {reason}", reason=reason))
            return f"Could not act: {exc}"


def _click_action(args: dict[str, Any]) -> str:
    """The English text for this click, which is also what looks up its translation."""
    twice = args.get("count") == 2
    if args.get("button") == "right":
        return "Right click twice {control}" if twice else "Right click {control}"
    if args.get("button") == "middle":
        return "Middle click twice {control}" if twice else "Middle click {control}"
    return "Double click {control}" if twice else "Click {control}"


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
                for tool in (item["function"] for item in [*TOOL_DEFINITIONS, SEE_WINDOW])
            ]
        }
    elif method == "tools/call":
        if executor is None:
            return None
        params = message.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("arguments", {}), dict):
            return None
        executor.image = None
        try:
            text = executor.run(str(params.get("name")), params.get("arguments", {}))
        except Exception:
            text = "Computer Use could not reach the target window. Check the app and try again."
        content: list[dict[str, str]] = [{"type": "text", "text": text}]
        if executor.image:
            data = base64.b64encode(executor.image).decode("ascii")
            content.append({"type": "image", "data": data, "mimeType": "image/png"})
            executor.image = None
        result = {"content": content}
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
