"""Drive other apps through their accessibility trees (Linux, AT-SPI).

The same contract as the Windows and macOS sessions: controls are addressed
by their position in the target window's accessibility tree; every action
finds the target again first and refuses BlindPilot's own process (by process
id, never by name); a target that has gone raises instead of guessing. The
one use of coordinates is an explicit, named click inside the target window.
Pictures come from grim (Wayland) or ImageMagick's import (X11).

libatspi is called through ctypes, like the GTK announcer in
``linux_accessibility``: loading PyGObject next to wxPython would make both
bindings configure GTK. Calls are blocking D-Bus requests, made from the
generation worker thread, never the GUI thread (BlindPilot's own GTK bridge
answers on the GUI thread, so asking it from there would deadlock).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

from computer_use import ComputerUseError, ControlRef, picture_size

# Controls listed per window; a huge document tree is cut off here.
CONTROL_LIMIT = 400
ATSPI_STATE_ACTIVE = 1


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("x", "y", "width", "height")]


class _GError(ctypes.Structure):
    _fields_ = [("domain", ctypes.c_uint32), ("code", ctypes.c_int), ("message", ctypes.c_char_p)]


_P = ctypes.c_void_p
_E = ctypes.POINTER(ctypes.POINTER(_GError))
_SIGNATURES: dict[str, tuple[list[Any], Any]] = {
    "atspi_init": ([], ctypes.c_int),
    "atspi_get_desktop": ([ctypes.c_int], _P),
    "atspi_accessible_get_child_count": ([_P, _E], ctypes.c_int),
    "atspi_accessible_get_child_at_index": ([_P, ctypes.c_int, _E], _P),
    "atspi_accessible_get_name": ([_P, _E], _P),
    "atspi_accessible_get_role_name": ([_P, _E], _P),
    "atspi_accessible_get_process_id": ([_P, _E], ctypes.c_uint),
    "atspi_accessible_get_state_set": ([_P], _P),
    "atspi_state_set_contains": ([_P, ctypes.c_int], ctypes.c_int),
    "atspi_accessible_get_action_iface": ([_P], _P),
    "atspi_action_get_n_actions": ([_P, _E], ctypes.c_int),
    "atspi_action_do_action": ([_P, ctypes.c_int, _E], ctypes.c_int),
    "atspi_accessible_get_editable_text_iface": ([_P], _P),
    "atspi_editable_text_set_text_contents": ([_P, ctypes.c_char_p, _E], ctypes.c_int),
    "atspi_accessible_get_component_iface": ([_P], _P),
    "atspi_component_grab_focus": ([_P, _E], ctypes.c_int),
    "atspi_component_get_extents": ([_P, ctypes.c_int, _E], ctypes.POINTER(_Rect)),
    "atspi_component_get_accessible_at_point": (
        [_P, ctypes.c_int, ctypes.c_int, ctypes.c_int, _E],
        _P,
    ),
    "atspi_generate_mouse_event": (
        [ctypes.c_long, ctypes.c_long, ctypes.c_char_p, _E],
        ctypes.c_int,
    ),
}
ATSPI_COORD_TYPE_SCREEN = 0
# AT-SPI's synthetic mouse event names: button number, then click or double click.
_MOUSE = {"left": "b1", "middle": "b2", "right": "b3"}
_libraries: tuple[Any, Any, Any] | None = None
_load_lock = threading.Lock()


def _load() -> tuple[Any, Any, Any]:
    """(libatspi, libgobject, libglib), typed and initialised once."""
    global _libraries
    with _load_lock:
        if _libraries is None:
            try:
                atspi = ctypes.CDLL(ctypes.util.find_library("atspi") or "libatspi.so.0")
                gobject = ctypes.CDLL(
                    ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0"
                )
                glib = ctypes.CDLL(ctypes.util.find_library("glib-2.0") or "libglib-2.0.so.0")
            except OSError:
                raise ComputerUseError(
                    "Computer use on Linux needs AT-SPI (the libatspi2.0-0 package)."
                ) from None
            for name, (args, result) in _SIGNATURES.items():
                function = getattr(atspi, name)
                function.argtypes = args
                function.restype = result
            gobject.g_object_unref.argtypes = [_P]
            glib.g_free.argtypes = [_P]
            glib.g_error_free.argtypes = [ctypes.POINTER(_GError)]
            # 1 means already initialised (GTK's own bridge did it): fine.
            atspi.atspi_init()
            _libraries = (atspi, gobject, glib)
        return _libraries


class _Tree:
    """One pass over the desktop tree. Every object it hands out is released
    together by ``release``, so no reference outlives the action."""

    def __init__(self) -> None:
        self.atspi, self._gobject, self._glib = _load()
        self._held: list[int] = []

    def _hold(self, handle: int | None) -> int | None:
        if handle:
            self._held.append(handle)
        return handle

    def release(self) -> None:
        for handle in reversed(self._held):
            self._gobject.g_object_unref(handle)
        self._held.clear()

    def _call(self, function, *args) -> Any:
        """Call with a trailing GError**; None when the call failed."""
        error = ctypes.POINTER(_GError)()
        result = function(*args, ctypes.byref(error))
        if error:
            self._glib.g_error_free(error)
            return None
        return result

    def _string(self, function, handle: int) -> str:
        pointer = self._call(function, handle)
        if not pointer:
            return ""
        try:
            return (ctypes.string_at(pointer) or b"").decode("utf-8", "replace")
        finally:
            self._glib.g_free(pointer)

    def desktop(self) -> int:
        handle = self._hold(self.atspi.atspi_get_desktop(0))
        if not handle:
            raise ComputerUseError("The accessibility bus is not running on this desktop.")
        return handle

    def children(self, handle: int) -> list[int]:
        count = self._call(self.atspi.atspi_accessible_get_child_count, handle) or 0
        found: list[int] = []
        for index in range(max(0, min(int(count), 10_000))):
            child = self._call(self.atspi.atspi_accessible_get_child_at_index, handle, index)
            if child:
                self._held.append(child)
                found.append(child)
        return found

    def name(self, handle: int) -> str:
        return self._string(self.atspi.atspi_accessible_get_name, handle)

    def role(self, handle: int) -> str:
        return self._string(self.atspi.atspi_accessible_get_role_name, handle)

    def pid(self, handle: int) -> int:
        return int(self._call(self.atspi.atspi_accessible_get_process_id, handle) or 0)

    def active(self, handle: int) -> bool:
        states = self._hold(self.atspi.atspi_accessible_get_state_set(handle))
        return bool(states and self.atspi.atspi_state_set_contains(states, ATSPI_STATE_ACTIVE))

    def iface(self, getter: str, handle: int) -> int | None:
        return self._hold(getattr(self.atspi, getter)(handle))

    def extents(self, handle: int) -> tuple[int, int, int, int]:
        """Left, top, width and height on screen."""
        component = self.iface("atspi_accessible_get_component_iface", handle)
        rect = component and self._call(
            self.atspi.atspi_component_get_extents, component, ATSPI_COORD_TYPE_SCREEN
        )
        if not rect:
            raise ComputerUseError("That element has no position on screen.")
        try:
            box = rect.contents
            return box.x, box.y, box.width, box.height
        finally:
            self._glib.g_free(ctypes.cast(rect, _P))

    def at_point(self, handle: int, x: int, y: int) -> list[int]:
        """The chain of objects under a screen point, from just below handle down."""
        chain: list[int] = []
        node = handle
        for _depth in range(30):
            component = self.iface("atspi_accessible_get_component_iface", node)
            child = component and self._hold(
                self._call(
                    self.atspi.atspi_component_get_accessible_at_point,
                    component,
                    x,
                    y,
                    ATSPI_COORD_TYPE_SCREEN,
                )
            )
            if not child or child in chain or child == node:
                break
            chain.append(child)
            node = child
        return chain

    def mouse(self, x: int, y: int, event: str) -> bool:
        return bool(self._call(self.atspi.atspi_generate_mouse_event, x, y, event.encode("ascii")))


def _window_of(tree: _Tree, app: int) -> int | None:
    """The app's active window, else its first one."""
    windows = tree.children(app)
    for window in windows:
        if tree.active(window):
            return window
    return windows[0] if windows else None


def _walk(tree: _Tree, window: int) -> list[tuple[int, str, str]]:
    """(handle, role, name) for each control under the window, depth first.

    ``list_controls`` and the actions share this one walk, so control number
    N is the same control in both.
    """
    found: list[tuple[int, str, str]] = []

    def visit(handle: int) -> None:
        for child in tree.children(handle):
            if len(found) >= CONTROL_LIMIT:
                return
            found.append((child, tree.role(child), tree.name(child)))
            visit(child)

    visit(window)
    return found


class LinuxAtspiSession:
    """One target application for one computer-use conversation."""

    def __init__(self, title_contains: str = ""):
        self._title = title_contains
        self._pid = 0
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        """End a process this session launched. Apps it only found stay."""
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self._pid = 0

    def open(self, app_path: str = "", wait_seconds: float = 8.0) -> str:
        """Launch an app or find the matching one. Returns its name."""
        if app_path:
            if not os.path.exists(app_path):
                raise ComputerUseError("That app was not found: {app_path}", app_path=app_path)
            self._process = subprocess.Popen([app_path])
        deadline = time.monotonic() + wait_seconds
        last_name = ""
        while time.monotonic() < deadline:
            tree = _Tree()
            try:
                for app in tree.children(tree.desktop()):
                    pid = tree.pid(app)
                    if not pid or pid == os.getpid():
                        continue
                    name = tree.name(app)
                    last_name = name or last_name
                    window = _window_of(tree, app)
                    if window is None:
                        continue
                    if self._process is not None:
                        matched = pid == self._process.pid
                    elif self._title:
                        wanted = self._title.lower()
                        matched = wanted in name.lower() or wanted in tree.name(window).lower()
                    else:
                        matched = tree.active(window)
                    if matched:
                        self._pid = pid
                        return tree.name(window) or name
            finally:
                tree.release()
            time.sleep(0.25)
        if app_path:
            self.close()
            raise ComputerUseError("The app did not open a window: {app_path}", app_path=app_path)
        if last_name:
            raise ComputerUseError(
                "No matching window was found. Last one seen was {title!r}.", title=last_name
            )
        raise ComputerUseError("No matching window was found.")

    def _window(self, tree: _Tree) -> int:
        """The target's window, found again for this action."""
        with self._lock:
            pid = self._pid
        if not pid:
            raise ComputerUseError("No target window is open for this conversation.")
        if pid == os.getpid():
            raise ComputerUseError("BlindPilot itself cannot be operated.")
        for app in tree.children(tree.desktop()):
            if tree.pid(app) == pid:
                window = _window_of(tree, app)
                if window is None:
                    break
                return window
        raise ComputerUseError("The target window disappeared.")

    def _controls(self, tree: _Tree) -> list[tuple[int, str, str]]:
        """The target's controls, found again for this action."""
        return _walk(tree, self._window(tree))

    def list_controls(self) -> list[ControlRef]:
        tree = _Tree()
        try:
            refs = [
                ControlRef(number, role, name)
                for number, (_handle, role, name) in enumerate(self._controls(tree), 1)
            ]
        finally:
            tree.release()
        if not refs:
            raise ComputerUseError("The target window shows no accessible controls.")
        return refs

    def _act(self, number: int, action) -> Any:
        tree = _Tree()
        try:
            controls = self._controls(tree)
            if number < 1 or number > len(controls):
                raise ComputerUseError(
                    "There is no control number {number} in that window.", number=number
                )
            return action(tree, controls[number - 1][0])
        finally:
            tree.release()

    def press(self, number: int) -> str:
        """The control's first accessible action, else give it focus."""

        def press(tree: _Tree, control: int) -> str:
            action = tree.iface("atspi_accessible_get_action_iface", control)
            if action and (tree._call(tree.atspi.atspi_action_get_n_actions, action) or 0) > 0:
                if tree._call(tree.atspi.atspi_action_do_action, action, 0):
                    return f"Pressed control {number}."
            component = tree.iface("atspi_accessible_get_component_iface", control)
            if component and tree._call(tree.atspi.atspi_component_grab_focus, component):
                return f"Focused control {number}."
            raise ComputerUseError(
                "Control {number} cannot be pressed from its accessibility tree.", number=number
            )

        return self._act(number, press)

    def set_value(self, number: int, text: str) -> str:
        """Replace an editable control's text through its EditableText interface."""

        def set_text(tree: _Tree, control: int) -> str:
            editable = tree.iface("atspi_accessible_get_editable_text_iface", control)
            if editable and tree._call(
                tree.atspi.atspi_editable_text_set_text_contents, editable, text.encode("utf-8")
            ):
                return f"Set control {number}."
            raise ComputerUseError(
                "Control {number} takes no text from its accessibility tree.", number=number
            )

        return self._act(number, set_text)

    def window_box(self) -> tuple[int, int, int, int]:
        """Left, top, width and height of the target window on screen."""
        tree = _Tree()
        try:
            box = tree.extents(self._window(tree))
        finally:
            tree.release()
        if box[2] <= 0 or box[3] <= 0:
            raise ComputerUseError("The target window is minimized or has no size.")
        return box

    def control_point(self, number: int) -> tuple[int, int]:
        """The centre of a numbered control, on screen."""

        def centre(tree: _Tree, control: int) -> tuple[int, int]:
            left, top, width, height = tree.extents(control)
            if width <= 0 or height <= 0:
                raise ComputerUseError("Control {number} is not on screen.", number=number)
            return left + width // 2, top + height // 2

        return self._act(number, centre)

    def capture(self) -> bytes:
        """A PNG of the target window: grim, ImageMagick, else the Screenshot portal."""
        left, top, width, height = self.window_box()
        out_w, out_h = picture_size(width, height)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "window.png")
            commands = [
                ["grim", "-s", f"{out_w / width:.4f}", "-g", f"{left},{top} {width}x{height}"],
                ["import", "-window", "root", "-crop", f"{width}x{height}+{left}+{top}"],
            ]
            commands[1] += ["+repage", "-resize", f"{out_w}x{out_h}!"]
            if not os.environ.get("WAYLAND_DISPLAY"):
                commands.reverse()
            for command in commands:
                if not shutil.which(command[0]):
                    continue
                done = subprocess.run(
                    [*command, path], capture_output=True, timeout=20, check=False
                )
                if done.returncode == 0 and os.path.isfile(path):
                    with open(path, "rb") as handle:
                        return handle.read()
        # GNOME and KDE on Wayland let only the desktop read the screen.
        return _portal_picture((left, top, width, height), (out_w, out_h))

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> str:
        """Click a screen point inside the target window through AT-SPI."""
        if button not in _MOUSE or count not in (1, 2):
            raise ComputerUseError("Use the left, right or middle button, once or twice.")
        left, top, width, height = self.window_box()
        if not (left <= x < left + width and top <= y < top + height):
            raise ComputerUseError("That point is outside the target window.")
        tree = _Tree()
        try:
            window = self._window(tree)
            # AT-SPI cannot say which window is on top at a point, but the window
            # manager raises the active one. Live, BlindPilot's own window covered
            # gedit until gedit took focus; a click before that lands in BlindPilot.
            # Focusing the window itself did not raise it; GTK raises a window when
            # a control in it takes focus, so try the one under the point first.
            for handle in [*reversed(tree.at_point(window, x, y)), window]:
                if tree.active(window):
                    break
                component = tree.iface("atspi_accessible_get_component_iface", handle)
                if component:
                    tree._call(tree.atspi.atspi_component_grab_focus, component)
            deadline = time.monotonic() + 1.5
            while not tree.active(window):
                if time.monotonic() >= deadline:
                    raise ComputerUseError(
                        "The target window did not come to the front, so another window "
                        "may cover that point. Nothing was clicked."
                    )
                time.sleep(0.05)
            event = _MOUSE[button] + ("d" if count == 2 else "c")
            if not tree.mouse(x, y, event):
                raise ComputerUseError("This desktop refused the click.")
        finally:
            tree.release()
        return f"Clicked at {x}, {y}."


def _portal_picture(box: tuple[int, int, int, int], size: tuple[int, int]) -> bytes:
    """The window's part of a whole-screen picture from the Screenshot portal."""
    import wx

    import portal

    try:
        path = portal.screenshot()
    except portal.PortalError as exc:
        raise ComputerUseError(
            "No picture could be taken. {exc} Install grim or ImageMagick, or allow "
            "screenshots for BlindPilot in the desktop's privacy settings.",
            exc=exc,
        ) from None
    try:
        image = wx.Image(path, wx.BITMAP_TYPE_PNG)
    finally:
        # The portal saves into the user's Pictures folder; this copy is ours.
        try:
            os.remove(path)
        except OSError:
            pass
    if not image.IsOk():
        raise ComputerUseError("The desktop's picture could not be read.")
    left, top, width, height = box
    area = wx.Rect(left, top, width, height).Intersect(
        wx.Rect(0, 0, image.GetWidth(), image.GetHeight())
    )
    if area.IsEmpty():
        raise ComputerUseError("The target window is not on the screen in the picture.")
    picture = image.GetSubImage(area).Scale(*size, wx.IMAGE_QUALITY_HIGH)
    with tempfile.TemporaryDirectory() as folder:
        saved = os.path.join(folder, "window.png")
        if not picture.SaveFile(saved, wx.BITMAP_TYPE_PNG):
            raise ComputerUseError("The picture could not be saved.")
        with open(saved, "rb") as handle:
            return handle.read()
