"""The Brynify account system client: sign-in, devices, and requests.

BlindPilot presents this service to users as BlindPilot remote.

Brynify (account.brynify.me) gives an account whose computers can ask each
other for things: a controller computer sends a named action to a device
and waits (long-polling) for its answer, and a device answering on its own
machine listens on its inbox for exactly those requests. FastChat's remote
sessions are built on the same account service; this client speaks the
same wire protocol, so the shapes and error words match theirs.

Every call blocks; call from a worker thread, never a GUI callback.

The app key names the app to the server (FastChat's comment on theirs says
it plainly: app keys ship inside apps, and what an account can reach still
needs its own sign-in). BlindPilot presents FastChat's published project
key by default so a Brynify account's devices line up across both apps;
BLINDPILOT_BRYNIFY_KEY overrides it for a BlindPilot-only registration.
BLINDPILOT_BRYNIFY_URL points the client at a local stand-in server.

No wx here: everything is testable on its own, with the HTTP transport
injectable.

Copyright (c) 2026 BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional
from localization import tr

_DEFAULT_SERVER = "https://account.brynify.me"
_DEFAULT_APP_KEY = "bfy_g_Q3wFOPQG3dRcrE8usCUIvvYqeoB_HKB8"

# transport(method, url, headers, body_bytes_or_none, timeout_seconds)
# -> (status, body_bytes); raises OSError when nothing answered.
Transport = Callable[[str, str, dict, Optional[bytes], float], "tuple[int, bytes]"]


def _urllib_transport(
    method: str, url: str, headers: dict, body: Optional[bytes], timeout: float
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def brynify_server() -> str:
    """The account server, BLINDPILOT_BRYNIFY_URL or the hosted one."""
    env = os.environ.get("BLINDPILOT_BRYNIFY_URL") or ""
    return (env or _DEFAULT_SERVER).rstrip("/")


def brynify_app_key() -> str:
    """The app key presented to the server (see the module note)."""
    return os.environ.get("BLINDPILOT_BRYNIFY_KEY") or _DEFAULT_APP_KEY


def brynify_register_url() -> str:
    """Where a person makes a Brynify account."""
    return brynify_server() + "/register"


def brynify_platform() -> str:
    """This platform as Brynify names it."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return "linux"


def _json_str(payload: Any, key: str, fallback: str = "") -> str:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    return fallback


def _json_bool(payload: Any, key: str, fallback: bool = False) -> bool:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, bool):
            return value
    return fallback


@dataclass
class BrynifyResult:
    ok: bool = False
    status: int = 0  # HTTP status (0: no answer)
    error: str = ""  # what went wrong, readable
    code: str = ""  # the server's error code ("player_session_invalid", ...)
    data: Any = None  # the answer, when ok

    @property
    def signed_out(self) -> bool:
        """The sign-in is no longer good: sign in again."""
        return self.status == 401


def _cancelled(cancel: Any) -> bool:
    if cancel is None:
        return False
    if callable(cancel):
        return bool(cancel())
    is_set = getattr(cancel, "is_set", None)
    return bool(is_set()) if callable(is_set) else bool(cancel)


def remote_error(message: str) -> str:
    """Translate BlindPilot's English wire messages on the receiving computer."""
    prefix = "This BlindPilot could not do that: "
    if message.startswith(prefix):
        return tr("This BlindPilot could not do that: {error}", error=message[len(prefix) :])
    prefix = "Send that file again from where it stopped ("
    suffix = " bytes received)."
    if message.startswith(prefix) and message.endswith(suffix):
        have = message[len(prefix) : -len(suffix)]
        if have.isdecimal():
            return tr(
                "Send that file again from where it stopped ({have} bytes received).", have=have
            )
    prefix = "That is not allowed from here. On "
    suffix = ", share this computer as Control to change things from another computer."
    if message.startswith(prefix) and message.endswith(suffix):
        device = message[len(prefix) : -len(suffix)]
        if device != "this computer":
            return tr(
                "That is not allowed from here. On {device}, share this computer as Control "
                "to change things from another computer.",
                device=device,
            )
    return tr(message) if message else tr("It could not do that.")


class BrynifyClient:
    """One account sign-in and, optionally, this computer as a device.

    ``token`` empty means signed out. ``device_id`` empty means this
    computer can still send requests but is not one of the account's
    devices, so nothing can be sent to it.
    """

    def __init__(
        self,
        token: str = "",
        device_id: str = "",
        server: Optional[str] = None,
        app_key: Optional[str] = None,
        transport: Optional[Transport] = None,
    ) -> None:
        self._token = token
        self._device_id = device_id
        self._server = (server or brynify_server()).rstrip("/")
        self._app_key = app_key if app_key is not None else brynify_app_key()
        self._transport = transport if transport is not None else _urllib_transport

    @property
    def token(self) -> str:
        return self._token

    @property
    def device_id(self) -> str:
        return self._device_id

    @property
    def server(self) -> str:
        return self._server

    def set_device_id(self, device_id: str) -> None:
        self._device_id = device_id

    # -- the one call everything rides on ------------------------------------

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        wait: int = 0,
        cancel: Any = None,
    ) -> BrynifyResult:
        """One request to the account server; ``wait`` is long-poll seconds."""
        if _cancelled(cancel):
            return BrynifyResult(error=tr("Cancelled"))
        url = self._server + "/api/v1/game" + path
        headers = {
            "X-Game-Key": self._app_key,
            "Accept": "application/json",
        }
        if self._token:
            headers["X-Player-Token"] = self._token
        if self._device_id:
            headers["X-Device-Id"] = self._device_id
        payload: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        timeout = max(0, wait) + 25
        try:
            status, raw = self._transport(method, url, headers, payload, timeout)
        except (OSError, http.client.HTTPException) as exc:
            return BrynifyResult(
                error=tr("Could not reach {server}: {exc}", server=self._server, exc=exc)
            )
        result = BrynifyResult(status=status)
        parsed: Any = None
        if raw:
            try:
                parsed = json.loads(raw.decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
        if 200 <= status < 300:
            result.ok = True
            result.data = parsed if parsed is not None else {}
            return result
        result.code = _json_str(parsed, "error")
        result.error = _json_str(parsed, "message")
        if not result.error:
            result.error = tr("The account server answered {status}", status=status)
        if status == 401 and result.code == "player_session_invalid":
            result.error = tr("Your BlindPilot remote sign-in has expired. Sign in again.")
        if status == 429:
            result.error = tr(
                "The account server is getting too many requests from here. Wait a minute, then try again."
            )
        return result

    # -- sign-in -----------------------------------------------------------------

    def login(self, user: str, password: str) -> BrynifyResult:
        """Sign in; on success the client holds the account's token."""
        result = self.call("POST", "/auth/login", {"username": user, "password": password})
        if result.ok:
            token = _json_str(result.data, "player_token")
            if token:
                self._token = token
            else:
                result.ok = False
                result.error = tr("The account server did not sign you in.")
        elif result.status in (401, 403) and not result.error:
            result.error = tr("That username or password is not right.")
        return result

    def me(self) -> BrynifyResult:
        return self.call("GET", "/auth/me")

    def logout(self) -> BrynifyResult:
        result = self.call("POST", "/auth/logout", {})
        if result.ok:
            self._token = ""
            self._device_id = ""
        return result

    # -- this computer as a device -------------------------------------------------

    def register_device(self, name: str, app_version: str, cancel: Any = None) -> BrynifyResult:
        """Register this computer; data carries device_id on success.

        The server wants this device's own id in the X-Device-Id header
        even on the first registration, so when none is known yet one is
        made up here and kept for every later call. The answer nests the
        device ({"device": {"device_id": ...}}); the id is lifted to the
        top level and adopted as this client's device id.
        """
        if not self._device_id:
            self._device_id = uuid.uuid4().hex
        result = self.call(
            "POST",
            "/devices",
            {"name": name, "platform": brynify_platform(), "app_version": app_version},
            cancel=cancel,
        )
        if result.ok and isinstance(result.data, dict):
            device_id = _json_str(result.data.get("device"), "device_id") or _json_str(
                result.data, "device_id"
            )
            if device_id:
                result.data["device_id"] = device_id
                self._device_id = device_id
        return result

    def forget_device(self, device_id: str) -> BrynifyResult:
        # Forgetting this device while still presenting its id makes the
        # server resurrect it as an empty stub, so drop the id first.
        if device_id == self._device_id:
            self._device_id = ""
        return self.call("DELETE", "/devices/" + urllib.parse.quote(device_id, safe=""))

    def remove_other_device(self, device_id: str) -> BrynifyResult:
        if not device_id or device_id == self._device_id:
            return BrynifyResult(error=tr("Select another computer."))
        path = "/devices/" + urllib.parse.quote(device_id, safe="") + "?sign_out=true"
        result = self.call("DELETE", path)
        return BrynifyResult(ok=True) if result.code == "not_found" else result

    def devices(self) -> BrynifyResult:
        """data.devices: device_id, name, platform, online, last_seen_at,
        this_device; shared-in devices also carry shared, owner and access."""
        return self.call("GET", "/devices")

    # -- sharing this device ---------------------------------------------------------

    def shares(self, device_id: str) -> BrynifyResult:
        """data.shares: username, display_name, access, created_at."""
        return self.call("GET", "/devices/" + urllib.parse.quote(device_id, safe="") + "/shares")

    def share(self, device_id: str, user: str, access: str) -> BrynifyResult:
        """``access`` is "view" (watch only) or "control"."""
        return self.call(
            "POST",
            "/devices/" + urllib.parse.quote(device_id, safe="") + "/shares",
            {"username": user, "access": access},
        )

    def set_share_access(self, device_id: str, user: str, access: str) -> BrynifyResult:
        return self.call(
            "PATCH",
            "/devices/"
            + urllib.parse.quote(device_id, safe="")
            + "/shares/"
            + urllib.parse.quote(user, safe=""),
            {"access": access},
        )

    def unshare(self, device_id: str, user: str) -> BrynifyResult:
        return self.call(
            "DELETE",
            "/devices/"
            + urllib.parse.quote(device_id, safe="")
            + "/shares/"
            + urllib.parse.quote(user, safe=""),
        )

    # -- requests between devices ------------------------------------------------------

    def inbox(self, wait: int, cancel: Any = None) -> BrynifyResult:
        """What this device is being asked: data.requests (id, action, data,
        from_device, and the sender's access as ``access``). ``wait`` is how
        long the server may hold the request before answering empty."""
        return self.call("GET", f"/inbox?wait={max(0, int(wait))}", wait=wait, cancel=cancel)

    def reply(
        self,
        request_id: str,
        data: Any,
        ok: bool = True,
        error: str = "",
        cancel: Any = None,
    ) -> BrynifyResult:
        body: dict[str, Any] = {"data": data, "ok": ok}
        if not ok:
            body["error"] = error
        return self.call(
            "POST",
            "/requests/" + urllib.parse.quote(request_id, safe="") + "/reply",
            body,
            cancel=cancel,
        )

    def ask(
        self,
        to_device: str,
        action: str,
        data: Any,
        timeout_sec: int = 30,
        cancel: Any = None,
        owner: str = "",
    ) -> BrynifyResult:
        """Send ``action`` to one device and wait for its answer.

        ``owner`` names the account a device shared with this one belongs
        to; empty asks one of this account's own devices. A device that
        answers with an error comes back ok=False with its error, the same
        as a transport failure, with code "refused" to tell them apart."""
        timeout_sec = max(1, int(timeout_sec))
        deadline = time.monotonic() + timeout_sec
        hold = max(1, min(timeout_sec, 25))
        body: dict[str, Any] = {
            "to": to_device,
            "action": action,
            "data": data,
            "want_reply": True,
            "ttl": max(30, timeout_sec + 10),
            "wait": hold,
        }
        if owner:
            body["owner"] = owner
        result = self.call("POST", "/requests", body, wait=hold, cancel=cancel)
        if not result.ok:
            if result.code == "not_found":
                result.error = tr("That computer is not one of your devices any more.")
            return result
        request: Any = {}
        requests = result.data.get("requests") if isinstance(result.data, dict) else None
        if isinstance(requests, list) and requests:
            request = requests[0]
        request_id = _json_str(request, "id")
        while _json_str(request, "status") not in ("replied", "expired"):
            wait = min(int(deadline - time.monotonic()), 25)
            if wait <= 0 or not request_id or _cancelled(cancel):
                break
            again = self.call(
                "GET",
                "/requests/" + urllib.parse.quote(request_id, safe="") + f"?wait={wait}",
                wait=wait,
                cancel=cancel,
            )
            if not again.ok:
                return again
            request = again.data
        out = BrynifyResult(status=200)
        if _json_str(request, "status") != "replied":
            out.code = "no_answer"
            out.error = tr("It did not answer. Is BlindPilot running there, and signed in?")
            return out
        if not _json_bool(request, "ok", True):
            out.code = "refused"
            # The other computer answers in English; this one shows it in its own language.
            out.error = remote_error(_json_str(request, "error"))
            return out
        out.ok = True
        out.data = request.get("reply") if isinstance(request, dict) else None
        return out
