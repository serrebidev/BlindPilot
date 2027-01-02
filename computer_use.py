"""Drive other apps through their accessibility trees (Windows only).

Actions address controls by their accessibility tree position. The one
exception is an explicit, named click: the model may click a numbered
control's centre, or a point in a picture of the window, and the point must
land on the target's own window. Every action validates the target window
first, and BlindPilot itself is refused. A disappeared target raises instead
of guessing.
"""

from __future__ import annotations

import os
import struct
import subprocess
import threading
import time
import zlib
from dataclasses import dataclass
from typing import Any
from localization import tr


class ComputerUseError(RuntimeError):
    """Keep the tool reply in English and give the person a localized reason."""

    def __init__(self, message: str, **fields: object):
        super().__init__(message.format(**fields) if fields else message)
        if "reason" in fields:
            fields["reason"] = tr(str(fields["reason"]))
        self.spoken = tr(message, **fields)


@dataclass
class ControlRef:
    """One numbered control in a window's accessibility tree."""

    number: int
    control_type: str
    name: str

    def describe(self) -> str:
        label = f"{self.number}. {self.control_type}"
        return f"{label}: {self.name}" if self.name else label


def _desktop():
    try:
        from pywinauto import Desktop
    except ImportError:
        raise ComputerUseError(
            "Computer use needs the pywinauto package, which is not installed."
        ) from None
    return Desktop(backend="uia")


def _is_blindpilot(window: Any) -> bool:
    """True only for our own process, never for any app that merely says so.

    Title text is not identity: a document typed with our name in it keeps
    its title and must stay operable. The process id is the check: computer
    use never operates the process it runs in.
    """
    try:
        return int(window.element_info.process_id) == os.getpid()
    except Exception:
        return False


class ComputerUseSession:
    """One target window for one computer-use conversation."""

    def __init__(self, title_contains: str = ""):
        self._title = title_contains
        self._window = None
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def close(self) -> None:
        """End a process this session launched. Windows it only focused stay."""
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self._window = None

    def open(self, app_path: str = "", wait_seconds: float = 8.0) -> str:
        """Launch an app or focus the matching window. Returns its title."""
        desktop = _desktop()
        if app_path:
            if not os.path.isfile(app_path):
                raise ComputerUseError(
                    "That app was not found: {app_path}", app_path=app_path
                ) from None
            self._process = subprocess.Popen([app_path])
        deadline = time.monotonic() + wait_seconds
        last_title = ""
        while time.monotonic() < deadline:
            windows = desktop.windows()
            for window in windows:
                title = str(window.window_text() or "")
                if _is_blindpilot(window):
                    continue
                if self._process and window.element_info.process_id != self._process.pid:
                    continue
                if self._title:
                    if self._title.lower() in title.lower():
                        self._window = window
                        window.set_focus()
                        return title
                elif self._process or window.is_active():
                    self._window = window
                    return title
                if window.element_info.process_id:
                    last_title = title
            time.sleep(0.25)
        if app_path:
            # Do not leave the app we launched running with no window to use.
            self.close()
            raise ComputerUseError(
                "The app did not open a window: {app_path}", app_path=app_path
            ) from None
        if last_title:
            raise ComputerUseError(
                "No matching window was found. Last one seen was {title!r}.", title=last_title
            )
        raise ComputerUseError("No matching window was found.")

    def _live_window(self) -> Any:
        """The target window, re-validated before every action."""
        with self._lock:
            window = self._window
            if window is None:
                raise ComputerUseError("No target window is open for this conversation.") from None
            if _is_blindpilot(window):
                raise ComputerUseError("BlindPilot itself cannot be operated.") from None
            try:
                enabled = window.is_enabled()
            except Exception:
                raise ComputerUseError("The target window disappeared.") from None
            if not enabled:
                raise ComputerUseError("The target window is not responding.")
            return window

    def list_controls(self) -> list[ControlRef]:
        """Numbered controls of the target window, in tree order."""
        window = self._live_window()
        try:
            descendants = window.descendants()
        except Exception:
            raise ComputerUseError("The target window disappeared.") from None
        refs = []
        for index, control in enumerate(descendants, 1):
            info = control.element_info
            refs.append(ControlRef(index, str(info.control_type), str(info.name or "")))
        if not refs:
            raise ComputerUseError("The target window shows no accessible controls.") from None
        return refs

    def _control(self, number: int) -> Any:
        window = self._live_window()
        try:
            descendants = window.descendants()
        except Exception:
            raise ComputerUseError("The target window disappeared.") from None
        if number < 1 or number > len(descendants):
            raise ComputerUseError(
                "There is no control number {number} in that window.", number=number
            ) from None
        return descendants[number - 1]

    def press(self, number: int) -> str:
        """Press a control (invoke, or select/expand/legacy fallbacks)."""
        control = self._control(number)
        try:
            iface = control.iface_invoke
            iface.Invoke()
            return f"Pressed control {number}."
        except Exception:
            pass
        try:
            control.legacy_interface.DoDefaultAction()
            return f"Activated control {number}."
        except Exception:
            pass
        try:
            control.select()
            return f"Selected control {number}."
        except Exception:
            raise ComputerUseError(
                "Control {number} cannot be pressed from its accessibility tree.", number=number
            ) from None

    def set_value(self, number: int, text: str) -> str:
        """Set a control's text/value through its pattern, not the keyboard."""
        control = self._control(number)
        try:
            value = control.iface_value
            value.SetValue(text)
            return f"Set control {number}."
        except Exception:
            pass
        # type_keys interprets text as shortcuts and can type in a different window.
        raise ComputerUseError("Control {number} takes no text from its tree.", number=number)

    def window_box(self) -> tuple[int, int, int, int]:
        """Left, top, width and height of the target window on screen."""
        rect = self._live_window().rectangle()
        if rect.width() <= 0 or rect.height() <= 0:
            raise ComputerUseError("The target window is minimized or has no size.")
        return rect.left, rect.top, rect.width(), rect.height()

    def control_point(self, number: int) -> tuple[int, int]:
        """The centre of a numbered control, on screen."""
        rect = self._control(number).rectangle()
        if rect.width() <= 0 or rect.height() <= 0:
            raise ComputerUseError("Control {number} is not on screen.", number=number)
        return (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2

    def capture(self) -> bytes:
        """A PNG of the target window, brought to the front first."""
        window = self._live_window()
        try:
            window.set_focus()
        except Exception:
            raise ComputerUseError("The target window could not be brought forward.") from None
        return _capture_windows(self.window_box())

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> str:
        """Click a screen point, only when it lands on the target's own window."""
        import ctypes
        from ctypes import wintypes

        if button not in BUTTONS or count not in (1, 2):
            raise ComputerUseError("Use the left, right or middle button, once or twice.")
        window = self._live_window()
        left, top, width, height = self.window_box()
        if not (left <= x < left + width and top <= y < top + height):
            raise ComputerUseError("That point is outside the target window.")
        try:
            window.set_focus()
        except Exception:
            raise ComputerUseError("The target window could not be brought forward.") from None
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        hit = user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(x, y)), 2)  # GA_ROOT
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hit, ctypes.byref(pid))
        if not hit or pid.value == os.getpid() or pid.value != window.element_info.process_id:
            raise ComputerUseError("Another window covers that point. Nothing was clicked.")
        from pywinauto import mouse

        (mouse.double_click if count == 2 else mouse.click)(button=button, coords=(x, y))
        return f"Clicked at {x}, {y}."


# Pictures are scaled so the long edge is at most this, to keep them small.
PICTURE_EDGE = 1280
BUTTONS = ("left", "right", "middle")


def png(width: int, height: int, rgb: bytes) -> bytes:
    """Encode tightly packed RGB rows as a PNG, with no image library."""
    stride = width * 3
    raw = b"".join(b"\0" + rgb[row * stride : (row + 1) * stride] for row in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def png_size(data: bytes) -> tuple[int, int]:
    """Width and height from a PNG's header."""
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ComputerUseError("The picture could not be read.")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def picture_size(width: int, height: int) -> tuple[int, int]:
    """The picture size for a window, its long edge at most PICTURE_EDGE."""
    scale = min(1.0, PICTURE_EDGE / max(width, height, 1))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _capture_windows(box: tuple[int, int, int, int]) -> bytes:
    """A scaled PNG of a screen rectangle, read through GDI."""
    import ctypes
    from ctypes import wintypes

    left, top, width, height = box
    out_w, out_h = picture_size(width, height)
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    for function in (
        gdi32.CreateCompatibleDC,
        gdi32.CreateCompatibleBitmap,
        gdi32.SelectObject,
        user32.GetDC,
    ):
        function.restype = wintypes.HANDLE
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    four: list = [ctypes.c_int] * 4
    gdi32.StretchBlt.argtypes = [wintypes.HDC, *four, wintypes.HDC, *four, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]

    class Header(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, out_w, out_h)
    try:
        if not memory or not bitmap:
            raise ComputerUseError("Windows could not take a picture of the window.")
        previous = gdi32.SelectObject(memory, bitmap)
        gdi32.SetStretchBltMode(memory, 4)  # HALFTONE: smooth when shrinking
        copied = gdi32.StretchBlt(
            memory, 0, 0, out_w, out_h, screen, left, top, width, height, 0x00CC0020
        )
        gdi32.SelectObject(memory, previous)
        if not copied:
            raise ComputerUseError("Windows could not take a picture of the window.")
        header = Header(ctypes.sizeof(Header), out_w, -out_h, 1, 24, 0, 0, 0, 0, 0, 0)
        stride = (out_w * 3 + 3) & ~3
        buffer = ctypes.create_string_buffer(stride * out_h)
        if not gdi32.GetDIBits(memory, bitmap, 0, out_h, buffer, ctypes.byref(header), 0):
            raise ComputerUseError("Windows could not read the picture of the window.")
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)
    bgr = b"".join(buffer.raw[row * stride : row * stride + out_w * 3] for row in range(out_h))
    rgb = bytearray(bgr)
    rgb[0::3], rgb[2::3] = bgr[2::3], bgr[0::3]
    return png(out_w, out_h, bytes(rgb))
