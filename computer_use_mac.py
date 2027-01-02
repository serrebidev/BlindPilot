"""Drive other apps through their accessibility trees (macOS).

Actions address controls by their accessibility tree position. The one use
of coordinates is an explicit, named click, which must land on the target
app's own element. Every action validates the target window first: BlindPilot
itself is refused (by process id, never by title text), and a disappeared
target raises instead of guessing.

Requires Accessibility permission for the running process. Without it,
every entry point raises with the System Settings path to grant it. Pictures
also need Screen Recording permission.

Every ctypes function is given its argument and result types: an untyped
call passes a 64-bit pointer as a 32-bit int and crashes on Apple silicon.
"""

from __future__ import annotations

import ctypes
import functools
import os
import subprocess
import tempfile
import threading
import time

from computer_use import ComputerUseError, ControlRef, png_size

# AXError codes worth naming in words.
_AX_ERRORS: dict[int, str] = {
    0: "",
    -25200: "That element cannot be used.",
    -25201: "That message is not allowed.",
    -25202: "Not enough privileges; Accessibility permission is missing.",
    -25204: "That element has no such attribute.",
    -25205: "That action is not supported on that element.",
    -25206: "That action failed.",
    -25209: "That element has no focused state.",
    -25211: "That element did not reply in time.",
    -25212: "That application is not trusted.",
    -25213: "That element is not a valid reference.",
    -25214: "That attribute value cannot be set.",
    -25215: "That attribute value cannot be read.",
}
# Controls listed per window; a huge document tree is cut off here.
CONTROL_LIMIT = 400
PICTURE_EDGE = 1280
_P = ctypes.c_void_p
_FRAMEWORKS = "/System/Library/Frameworks/"
# kAXValueCGPointType and kAXValueCGSizeType.
_AX_POINT, _AX_SIZE = 1, 2
# CGEvent mouse event types (down, up) and button numbers.
_MOUSE = {"left": (1, 2, 0), "right": (3, 4, 1), "middle": (25, 26, 2)}
_CLICK_STATE = 1  # kCGMouseEventClickState


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


def _typed(library, signatures: dict) -> ctypes.CDLL:
    for name, (args, result) in signatures.items():
        function = getattr(library, name)
        function.argtypes = args
        function.restype = result
    return library


@functools.cache
def _foundation() -> ctypes.CDLL:
    return _typed(
        ctypes.CDLL(_FRAMEWORKS + "CoreFoundation.framework/CoreFoundation"),
        {
            "CFStringCreateWithCString": ([_P, ctypes.c_char_p, ctypes.c_uint32], _P),
            "CFRelease": ([_P], None),
            "CFDictionaryCreate": ([_P, _P, _P, ctypes.c_long, _P, _P], _P),
            "CFRetain": ([_P], _P),
            "CFArrayGetCount": ([_P], ctypes.c_long),
            "CFArrayGetValueAtIndex": ([_P, ctypes.c_long], _P),
            "CFGetTypeID": ([_P], ctypes.c_ulong),
            "CFStringGetTypeID": ([], ctypes.c_ulong),
            "CFBooleanGetValue": ([_P], ctypes.c_bool),
            "CFStringGetLength": ([_P], ctypes.c_long),
            "CFStringGetCString": (
                [_P, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32],
                ctypes.c_bool,
            ),
        },
    )


@functools.cache
def _services() -> ctypes.CDLL:
    int_p = ctypes.POINTER(ctypes.c_int)
    return _typed(
        ctypes.CDLL(_FRAMEWORKS + "ApplicationServices.framework/ApplicationServices"),
        {
            "AXIsProcessTrusted": ([], ctypes.c_bool),
            "AXIsProcessTrustedWithOptions": ([_P], ctypes.c_bool),
            "AXUIElementCreateApplication": ([ctypes.c_int], _P),
            "AXUIElementCreateSystemWide": ([], _P),
            "AXUIElementCopyAttributeValue": ([_P, _P, ctypes.POINTER(_P)], ctypes.c_int32),
            "AXUIElementSetAttributeValue": ([_P, _P, _P], ctypes.c_int32),
            "AXUIElementPerformAction": ([_P, _P], ctypes.c_int32),
            "AXUIElementGetPid": ([_P, int_p], ctypes.c_int32),
            "AXUIElementCopyElementAtPosition": (
                [_P, ctypes.c_float, ctypes.c_float, ctypes.POINTER(_P)],
                ctypes.c_int32,
            ),
            "AXValueGetValue": ([_P, ctypes.c_int, _P], ctypes.c_bool),
        },
    )


@functools.cache
def _graphics() -> ctypes.CDLL:
    return _typed(
        ctypes.CDLL(_FRAMEWORKS + "CoreGraphics.framework/CoreGraphics"),
        {
            "CGEventCreateMouseEvent": ([_P, ctypes.c_uint32, _CGPoint, ctypes.c_uint32], _P),
            "CGEventSetIntegerValueField": ([_P, ctypes.c_uint32, ctypes.c_int64], None),
            "CGEventPost": ([ctypes.c_uint32, _P], None),
        },
    )


def _trusted() -> bool:
    return bool(_services().AXIsProcessTrusted())


def request_trust() -> bool:
    """Show the macOS Accessibility prompt when needed; return whether trusted now."""
    services, foundation = _services(), _foundation()
    keys = (_P * 1)(_P.in_dll(services, "kAXTrustedCheckOptionPrompt").value)
    values = (_P * 1)(_P.in_dll(foundation, "kCFBooleanTrue").value)
    options = foundation.CFDictionaryCreate(
        None,
        ctypes.addressof(keys),
        ctypes.addressof(values),
        1,
        ctypes.addressof(ctypes.c_char.in_dll(foundation, "kCFTypeDictionaryKeyCallBacks")),
        ctypes.addressof(ctypes.c_char.in_dll(foundation, "kCFTypeDictionaryValueCallBacks")),
    )
    try:
        return bool(services.AXIsProcessTrustedWithOptions(options))
    finally:
        foundation.CFRelease(options)


def _require_trusted() -> None:
    if not _trusted():
        raise ComputerUseError(
            "This Mac has not granted Accessibility permission to BlindPilot. "
            "Open System Settings, Privacy and Security, Accessibility, and enable BlindPilot."
        )


@functools.cache
def _cf_string(text: str) -> int:
    """A CFString kept for the process: the attribute names are a short fixed set."""
    return _foundation().CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100)


def _cf_release(value: int | None) -> None:
    if value:
        _foundation().CFRelease(value)


def _to_text(value: int) -> str:
    foundation = _foundation()
    if not value or foundation.CFGetTypeID(value) != foundation.CFStringGetTypeID():
        return ""
    size = foundation.CFStringGetLength(value) * 4 + 1
    buffer = ctypes.create_string_buffer(size)
    if not foundation.CFStringGetCString(value, buffer, size, 0x08000100):
        return ""
    return buffer.value.decode("utf-8", "replace")


class _Element:
    """One retained AXUIElement plus the accessors the session needs."""

    def __init__(self, handle: int):
        # shortcut: handles are never released; a session holds a few hundred.
        self.handle = handle

    def _copy(self, name: str) -> int | None:
        value = _P(0)
        error = _services().AXUIElementCopyAttributeValue(
            self.handle, _cf_string(name), ctypes.byref(value)
        )
        return value.value if error == 0 and value.value else None

    def attribute(self, name: str) -> str:
        """One attribute value as text, or "" when absent."""
        value = self._copy(name)
        try:
            return _to_text(value) if value else ""
        finally:
            _cf_release(value)

    def flag(self, name: str) -> bool:
        value = self._copy(name)
        try:
            return bool(value) and _foundation().CFBooleanGetValue(value)
        finally:
            _cf_release(value)

    def elements(self, name: str) -> list[_Element]:
        """An attribute holding an array of elements, each retained."""
        array = self._copy(name)
        if not array:
            return []
        foundation = _foundation()
        try:
            count = foundation.CFArrayGetCount(array)
            return [
                _Element(foundation.CFRetain(foundation.CFArrayGetValueAtIndex(array, index)))
                for index in range(count)
            ]
        finally:
            _cf_release(array)

    def element(self, name: str) -> _Element | None:
        value = self._copy(name)
        return _Element(value) if value else None

    def children(self) -> list[_Element]:
        return self.elements("AXChildren")

    def pid(self) -> int:
        pid = ctypes.c_int(0)
        _services().AXUIElementGetPid(self.handle, ctypes.byref(pid))
        return int(pid.value)

    def box(self) -> tuple[float, float, float, float]:
        """Left, top, width and height in screen points."""
        point, size = _CGPoint(), _CGSize()
        for name, kind, target in (
            ("AXPosition", _AX_POINT, point),
            ("AXSize", _AX_SIZE, size),
        ):
            value = self._copy(name)
            try:
                if not value or not _services().AXValueGetValue(value, kind, ctypes.byref(target)):
                    raise ComputerUseError("That element has no position on screen.")
            finally:
                _cf_release(value)
        return point.x, point.y, size.width, size.height

    def perform(self, action: str) -> int:
        return int(_services().AXUIElementPerformAction(self.handle, _cf_string(action)))

    def set_attribute(self, name: str, text: str) -> int:
        value = _foundation().CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100)
        try:
            return int(
                _services().AXUIElementSetAttributeValue(self.handle, _cf_string(name), value)
            )
        finally:
            _cf_release(value)


def _bring_forward(app: _Element) -> None:
    """Make the app the front one. AXRaise only orders windows within their own app."""
    services, name = _services(), _cf_string("AXFrontmost")
    services.AXUIElementSetAttributeValue(
        app.handle, name, _P.in_dll(_foundation(), "kCFBooleanTrue").value
    )
    deadline = time.monotonic() + 2
    while not app.flag("AXFrontmost"):
        if time.monotonic() > deadline:
            raise ComputerUseError("The target window could not be brought forward.")
        time.sleep(0.05)
    time.sleep(0.2)  # The window is drawn in front a moment after the app is.


def _flat(window: _Element) -> list[tuple[_Element, str, str]]:
    """(element, role, title) under the window, depth first.

    ``list_controls`` and the actions share this one walk, so control number
    N is the same control in both.
    """
    found: list[tuple[_Element, str, str]] = []

    def walk(element: _Element) -> None:
        role = element.attribute("AXRole")
        title = element.attribute("AXTitle") or element.attribute("AXDescription")
        if role or title:
            found.append((element, role, title))
        for child in element.children():
            if len(found) >= CONTROL_LIMIT:
                return
            walk(child)

    for child in window.children():
        if len(found) >= CONTROL_LIMIT:
            break
        walk(child)
    return found


class MacAXSession:
    """One target application for one computer-use conversation."""

    def __init__(self, title_contains: str = ""):
        self._title = title_contains
        self._app: _Element | None = None
        self._pid = 0
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        """End a process this session launched. Apps it only focused stay."""
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self._app = None
        self._pid = 0

    def open(self, app_path: str = "", wait_seconds: float = 8.0) -> str:
        """Launch an app or focus the matching one. Returns its name."""
        _require_trusted()
        if app_path:
            if not os.path.exists(app_path):
                raise ComputerUseError(
                    "That app was not found: {app_path}", app_path=app_path
                ) from None
            self._process = subprocess.Popen(["open", "-a", app_path])
        from AppKit import NSWorkspace

        deadline = time.monotonic() + wait_seconds
        last_name = ""
        while time.monotonic() < deadline:
            apps = NSWorkspace.sharedWorkspace().runningApplications()
            for app in apps:
                pid = int(app.processIdentifier())
                name = str(app.localizedName() or "")
                if pid == os.getpid() or "blindpilot" in name.lower():
                    continue
                last_name = name
                if self._title and self._title.lower() not in name.lower():
                    continue
                if not self._title and not app.isActive():
                    continue
                handle = _services().AXUIElementCreateApplication(pid)
                if not handle:
                    continue
                with self._lock:
                    self._app = _Element(handle)
                    self._pid = pid
                return name
            time.sleep(0.25)
        if app_path:
            raise ComputerUseError(
                "The app did not open a window: {app_path}", app_path=app_path
            ) from None
        if last_name:
            raise ComputerUseError(
                "No matching window was found. Last one seen was {title!r}.", title=last_name
            )
        raise ComputerUseError("No matching window was found.")

    def _window(self) -> _Element:
        """The target app's front window, found again and raised for this action."""
        _require_trusted()
        with self._lock:
            app, pid = self._app, self._pid
        if app is None:
            raise ComputerUseError("No target window is open for this conversation.")
        if pid == os.getpid():
            raise ComputerUseError("BlindPilot itself cannot be operated.")
        window = app.element("AXFocusedWindow") or next(iter(app.elements("AXWindows")), None)
        if window is None:
            raise ComputerUseError("The target window disappeared.")
        window.perform("AXRaise")
        return window

    def list_controls(self) -> list[ControlRef]:
        """Numbered controls of the front window, depth-first."""
        refs = [
            ControlRef(number, role, title)
            for number, (_element, role, title) in enumerate(_flat(self._window()), 1)
        ]
        if not refs:
            raise ComputerUseError("The target window shows no accessible controls.")
        return refs

    def _control(self, number: int) -> _Element:
        flat = _flat(self._window())
        if number < 1 or number > len(flat):
            raise ComputerUseError(
                "There is no control number {number} in that window.", number=number
            )
        return flat[number - 1][0]

    def press(self, number: int) -> str:
        """Press a control via its accessible actions, never coordinates."""
        control = self._control(number)
        for action in ("AXPress", "AXShowMenu"):
            error = control.perform(action)
            if error == 0:
                return f"Pressed control {number}."
        raise ComputerUseError(
            "Control {number} cannot be pressed from its accessibility tree.", number=number
        ) from None

    def set_value(self, number: int, text: str) -> str:
        """Set a control's value through AXValue (text fields, check boxes)."""
        error = self._control(number).set_attribute("AXValue", text)
        if error == 0:
            return f"Set control {number}."
        if error in _AX_ERRORS:
            raise ComputerUseError(
                "That control takes no text from its accessibility tree: {reason}",
                reason=_AX_ERRORS[error],
            ) from None
        raise ComputerUseError(
            "That control takes no text from its accessibility tree: Accessibility error {error}.",
            error=error,
        ) from None

    def window_box(self) -> tuple[int, int, int, int]:
        """Left, top, width and height of the target window, in screen points."""
        left, top, width, height = self._window().box()
        if width <= 0 or height <= 0:
            raise ComputerUseError("The target window is minimized or has no size.")
        return round(left), round(top), round(width), round(height)

    def _box_in_front(self) -> tuple[int, int, int, int]:
        self.window_box()  # Refuses a missing or minimized window before taking focus.
        with self._lock:
            app = self._app
        if app is None:
            raise ComputerUseError("No target window is open for this conversation.")
        _bring_forward(app)
        return self.window_box()

    def control_point(self, number: int) -> tuple[int, int]:
        """The centre of a numbered control, in screen points."""
        left, top, width, height = self._control(number).box()
        if width <= 0 or height <= 0:
            raise ComputerUseError("Control {number} is not on screen.", number=number)
        return round(left + width / 2), round(top + height / 2)

    def capture(self) -> bytes:
        """A PNG of the target window, brought to the front first, scaled down by sips."""
        left, top, width, height = self._box_in_front()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "window.png")
            done = subprocess.run(
                ["screencapture", "-x", "-t", "png", f"-R{left},{top},{width},{height}", path],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if done.returncode != 0 or not os.path.isfile(path):
                raise ComputerUseError(
                    "No picture could be taken. Open System Settings, Privacy and Security, "
                    "Screen Recording, and enable BlindPilot."
                )
            with open(path, "rb") as handle:
                data = handle.read()
            # Retina pictures come back at two pixels a point; keep them small.
            if max(png_size(data)) > PICTURE_EDGE:
                subprocess.run(
                    ["sips", "-Z", str(PICTURE_EDGE), path],
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                with open(path, "rb") as handle:
                    data = handle.read()
        return data

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> str:
        """Click a screen point, only when it lands on the target app's element."""
        if button not in _MOUSE or count not in (1, 2):
            raise ComputerUseError("Use the left, right or middle button, once or twice.")
        left, top, width, height = self.window_box()
        if not (left <= x < left + width and top <= y < top + height):
            raise ComputerUseError("That point is outside the target window.")
        self._box_in_front()
        services = _services()
        system = services.AXUIElementCreateSystemWide()
        hit = _P(0)
        try:
            error = services.AXUIElementCopyElementAtPosition(system, x, y, ctypes.byref(hit))
            owner = _Element(hit.value).pid() if error == 0 and hit.value else 0
        finally:
            _cf_release(hit.value)
            _cf_release(system)
        if not owner or owner == os.getpid() or owner != self._pid:
            raise ComputerUseError("Another window covers that point. Nothing was clicked.")
        graphics = _graphics()
        down, up, number = _MOUSE[button]
        for click in range(1, count + 1):
            for kind in (down, up):
                event = graphics.CGEventCreateMouseEvent(None, kind, _CGPoint(x, y), number)
                if not event:
                    raise ComputerUseError("macOS refused the click.")
                graphics.CGEventSetIntegerValueField(event, _CLICK_STATE, click)
                graphics.CGEventPost(0, event)  # kCGHIDEventTap
                _cf_release(event)
        return f"Clicked at {x}, {y}."
