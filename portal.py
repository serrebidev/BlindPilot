"""Linux desktop portals: global shortcuts and screenshots, through D-Bus.

On Wayland an app cannot grab keys or read the screen itself. The
xdg-desktop-portal service does both for it, with the desktop asking the user
first. Every portal call answers through a Request object's Response signal,
so each call here subscribes to that signal before it is made.

jeepney talks D-Bus in pure Python and is imported only when a portal is used,
so Windows and macOS never load it.
"""

from __future__ import annotations

import secrets
import threading
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from localization import tr

BUS_NAME = "org.freedesktop.portal.Desktop"
OBJECT = "/org/freedesktop/portal/desktop"


class PortalError(RuntimeError):
    """Raised with a speakable reason when the desktop refuses or has no portal."""


def _token() -> str:
    return "blindpilot" + secrets.token_hex(6)


class _Portal:
    """One session-bus connection, and the request and response dance."""

    def __init__(self) -> None:
        try:
            from jeepney.io.blocking import open_dbus_connection
        except ImportError:
            raise PortalError(
                tr("This build lacks the jeepney package for desktop portals.")
            ) from None
        try:
            self.conn = open_dbus_connection(bus="SESSION")
        except Exception:
            raise PortalError(tr("The desktop session bus is not running.")) from None
        self.sender = self.conn.unique_name.lstrip(":").replace(".", "_")

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def _match(self, **rule: str) -> Any:
        from jeepney import MatchRule
        from jeepney.bus_messages import message_bus

        match = MatchRule(type="signal", **rule)
        self.conn.send_and_get_reply(message_bus.AddMatch(match))
        return match

    def request(
        self, interface: str, method: str, signature: str, body: tuple, timeout: float = 120
    ) -> dict:
        """Call a portal method and wait for its Response. Returns the results."""
        from jeepney import DBusAddress, new_method_call

        token = _token()
        options = body[-1]
        options["handle_token"] = ("s", token)
        path = f"{OBJECT}/request/{self.sender}/{token}"
        rule = self._match(interface="org.freedesktop.portal.Request", member="Response", path=path)
        address = DBusAddress(OBJECT, bus_name=BUS_NAME, interface=interface)
        with self.conn.filter(rule) as queue:
            reply = self.conn.send_and_get_reply(new_method_call(address, method, signature, body))
            if reply.header.message_type.name == "error":
                raise PortalError(
                    tr("The desktop has no {name} portal.", name=interface.rsplit(".", 1)[-1])
                )
            try:
                response = self.conn.recv_until_filtered(queue, timeout=timeout)
            except TimeoutError:
                raise PortalError(tr("The desktop did not answer in time.")) from None
        code, results = response.body
        if code != 0:
            raise PortalError(tr("The request was cancelled or refused."))
        return {key: value[1] for key, value in results.items()}


def watch_shortcuts(
    cancel: threading.Event,
    shortcuts: dict[str, tuple[str, str]],
    notify: Callable[[str | None, str], None],
) -> None:
    """Bind global shortcuts and report each activation until cancelled.

    `shortcuts` maps an id to (description, preferred trigger such as
    "CTRL+ALT+v"). The desktop may show its own dialog to confirm or change
    them. A failure is reported once as notify(None, reason).
    """
    try:
        portal = _Portal()
    except PortalError as exc:
        notify(None, str(exc))
        return
    interface = "org.freedesktop.portal.GlobalShortcuts"
    session = ""
    try:
        created = portal.request(
            interface,
            "CreateSession",
            "a{sv}",
            ({"session_handle_token": ("s", _token())},),
        )
        session = str(created.get("session_handle", ""))
        if cancel.is_set() or not session:
            return
        wanted = [
            (key, {"description": ("s", text), "preferred_trigger": ("s", trigger)})
            for key, (text, trigger) in shortcuts.items()
        ]
        portal.request(interface, "BindShortcuts", "oa(sa{sv})sa{sv}", (session, wanted, "", {}))
        rule = portal._match(interface=interface, member="Activated")
        with portal.conn.filter(rule, bufsize=16) as queue:
            while not cancel.is_set():
                try:
                    message = portal.conn.recv_until_filtered(queue, timeout=0.5)
                except TimeoutError:
                    continue
                handle, key = message.body[0], message.body[1]
                if handle == session and key in shortcuts:
                    notify(key, "")
    except PortalError as exc:
        notify(None, str(exc))
    except Exception:
        notify(None, tr("The desktop's global shortcuts stopped working."))
    finally:
        if session:
            _close_session(portal, session)
        portal.close()


def _close_session(portal: _Portal, session: str) -> None:
    from jeepney import DBusAddress, new_method_call

    address = DBusAddress(session, bus_name=BUS_NAME, interface="org.freedesktop.portal.Session")
    try:
        portal.conn.send_and_get_reply(new_method_call(address, "Close"), timeout=2)
    except Exception:
        pass


def screenshot() -> str:
    """Take a picture of the whole screen. Returns the path of the PNG file."""
    portal = _Portal()
    try:
        results = portal.request(
            "org.freedesktop.portal.Screenshot",
            "Screenshot",
            "sa{sv}",
            ("", {"interactive": ("b", False)}),
        )
    finally:
        portal.close()
    uri = str(results.get("uri", ""))
    if not uri.startswith("file://"):
        raise PortalError(tr("The desktop returned no picture."))
    return unquote(urlparse(uri).path)
