# SPDX-License-Identifier: MIT
"""BrynifyClient: wire shapes, headers, ask/reply polling, error words.

The transport is scripted: each test queues the server's answers and then
asserts on the exact requests the client sent, so a change in either the
protocol or the client's reading of it fails here.
"""

from __future__ import annotations

import json

import pytest

from brynify import BrynifyClient, brynify_platform


class ScriptedTransport:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": json.loads(body) if body else None,
                "timeout": timeout,
            }
        )
        return self.answers.pop(0)


def _client(transport, token="", device_id=""):
    return BrynifyClient(
        token=token,
        device_id=device_id,
        server="https://example.test",
        app_key="key-1",
        transport=transport,
    )


def _json(payload, status=200):
    return status, json.dumps(payload).encode()


def test_call_sends_app_key_token_and_device_headers():
    transport = ScriptedTransport([_json({"ok": True})])
    client = _client(transport, token="tok", device_id="dev-1")
    result = client.me()
    assert result.ok
    call = transport.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://example.test/api/v1/game/auth/me"
    assert call["headers"]["X-Game-Key"] == "key-1"
    assert call["headers"]["X-Player-Token"] == "tok"
    assert call["headers"]["X-Device-Id"] == "dev-1"


def test_signed_out_client_sends_no_token_header():
    transport = ScriptedTransport([_json({})])
    _client(transport).me()
    assert "X-Player-Token" not in transport.calls[0]["headers"]
    assert "X-Device-Id" not in transport.calls[0]["headers"]


def test_login_stores_the_token():
    transport = ScriptedTransport([_json({"player_token": "abc"})])
    client = _client(transport)
    result = client.login("someone", "secret")
    assert result.ok and client.token == "abc"
    assert transport.calls[0]["body"] == {"username": "someone", "password": "secret"}


def test_login_without_token_is_reported():
    transport = ScriptedTransport([_json({})])
    result = _client(transport).login("someone", "secret")
    assert not result.ok
    assert "did not sign you in" in result.error


def test_expired_sign_in_gets_the_readable_words():
    transport = ScriptedTransport(
        [_json({"error": "player_session_invalid", "message": "nope"}, status=401)]
    )
    result = _client(transport, token="old").me()
    assert result.signed_out
    assert result.error == "Your BlindPilot remote sign-in has expired. Sign in again."


def test_transport_failure_names_the_server():
    def broken(*_args):
        raise OSError("connection refused")

    result = _client(broken).me()
    assert not result.ok
    assert "Could not reach https://example.test" in result.error


def test_register_device_sends_platform_and_version():
    transport = ScriptedTransport([_json({"device_id": "d1"})])
    result = _client(transport, token="tok").register_device("My PC", "0.78.0")
    assert result.ok
    body = transport.calls[0]["body"]
    assert body["name"] == "My PC"
    assert body["platform"] == brynify_platform()
    assert body["app_version"] == "0.78.0"


def test_register_device_makes_up_an_id_and_reads_the_nested_answer():
    # The real server rejects registration without an X-Device-Id header
    # and answers {"device": {"device_id": ...}}, not a top-level id.
    transport = ScriptedTransport(
        [
            _json({"device": {"device_id": "srv-1"}}, status=201),
            _json({"device": {"device_id": "srv-1"}}, status=201),
        ]
    )
    client = _client(transport, token="tok")
    result = client.register_device("My PC", "0.78.0")
    assert result.ok
    sent_id = transport.calls[0]["headers"].get("X-Device-Id", "")
    assert sent_id
    assert result.data["device_id"] == "srv-1"
    assert client.device_id == "srv-1"
    again = client.register_device("My PC", "0.78.0")
    assert again.ok
    assert transport.calls[1]["headers"]["X-Device-Id"] == "srv-1"


def test_forget_own_device_drops_its_id_before_the_call():
    # Presenting a forgotten device's own id afterwards makes the server
    # resurrect it as an empty stub, so forgetting this device must stop
    # sending the header (and clear it) first.
    transport = ScriptedTransport([_json({})])
    client = _client(transport, token="tok", device_id="dev-1")
    result = client.forget_device("dev-1")
    assert result.ok
    assert "X-Device-Id" not in transport.calls[0]["headers"]
    assert client.device_id == ""


def test_ask_polls_until_replied_and_returns_the_reply():
    transport = ScriptedTransport(
        [
            _json({"requests": [{"id": "r1", "status": "pending"}]}),
            _json({"id": "r1", "status": "replied", "ok": True, "reply": {"pong": 1}}),
        ]
    )
    result = _client(transport, token="tok").ask("dev-2", "blindpilot.list", {}, timeout_sec=30)
    assert result.ok and result.data == {"pong": 1}
    first = transport.calls[0]
    assert first["method"] == "POST"
    assert first["body"]["to"] == "dev-2"
    assert first["body"]["action"] == "blindpilot.list"
    assert first["body"]["want_reply"] is True
    assert transport.calls[1]["url"].endswith("/requests/r1?wait=25")


def test_ask_refused_carries_the_devices_error():
    transport = ScriptedTransport(
        [
            _json(
                {
                    "requests": [
                        {
                            "id": "r1",
                            "status": "replied",
                            "ok": False,
                            "error": "Nothing is open here.",
                        }
                    ]
                }
            )
        ]
    )
    result = _client(transport, token="tok").ask("dev-2", "blindpilot.list", {})
    assert not result.ok
    assert result.code == "refused"
    assert result.error == "Nothing is open here."


def test_ask_not_found_says_the_device_is_gone():
    transport = ScriptedTransport([_json({"error": "not_found"}, status=404)])
    result = _client(transport, token="tok").ask("gone", "blindpilot.list", {})
    assert not result.ok
    assert "not one of your devices any more" in result.error


def test_ask_expired_is_the_no_answer_words():
    transport = ScriptedTransport([_json({"requests": [{"id": "r1", "status": "expired"}]})])
    result = _client(transport, token="tok").ask("dev-2", "blindpilot.list", {}, timeout_sec=5)
    assert result.code == "no_answer"
    assert "did not answer" in result.error


def test_reply_posts_data_and_ok_flag():
    transport = ScriptedTransport([_json({})])
    _client(transport, token="tok", device_id="me").reply("r9", {"rev": "x"})
    call = transport.calls[0]
    assert call["url"].endswith("/api/v1/game/requests/r9/reply")
    assert call["body"] == {"data": {"rev": "x"}, "ok": True}


def test_inbox_uses_long_poll_wait():
    transport = ScriptedTransport([_json({"requests": []})])
    _client(transport, token="tok", device_id="me").inbox(20)
    call = transport.calls[0]
    assert call["url"].endswith("/inbox?wait=20")
    assert call["timeout"] == 45


def test_share_calls_quote_ids():
    transport = ScriptedTransport([_json({}), _json({})])
    client = _client(transport, token="tok")
    client.share("dev 1", "user@example.com", "view")
    client.unshare("dev 1", "user@example.com")
    assert "/devices/dev%201/shares" in transport.calls[0]["url"]
    assert "/shares/user%40example.com" in transport.calls[1]["url"]


def test_cancelled_ask_never_sends():
    transport = ScriptedTransport([])
    result = _client(transport, token="tok").ask(
        "dev-2", "blindpilot.list", {}, cancel=lambda: True
    )
    assert not result.ok
    assert transport.calls == []


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("win32", "windows"), ("darwin", "mac"), ("linux", "linux")],
)
def test_platform_names(monkeypatch, platform, expected):
    monkeypatch.setattr("brynify.sys.platform", platform)
    assert brynify_platform() == expected


def test_a_connection_cut_mid_answer_is_an_error_not_a_crash():
    import http.client

    def cut(*_args):
        raise http.client.IncompleteRead(b"")

    result = BrynifyClient(token="t", transport=cut).inbox(1)
    assert not result.ok and "Could not reach" in result.error


def test_remove_another_device_signs_it_out_and_handles_already_removed():
    transport = ScriptedTransport([_json({"error": "not_found"}, status=404)])
    client = _client(transport, device_id="here")
    assert not client.remove_other_device("here").ok
    assert not client.remove_other_device("").ok
    assert client.remove_other_device("other/pc").ok
    assert transport.calls[0]["method"] == "DELETE"
    assert transport.calls[0]["url"].endswith("/devices/other%2Fpc?sign_out=true")


@pytest.mark.parametrize(
    ("wire", "expected"),
    [
        ("This BlindPilot could not do that: {path}", "Błąd: {path}"),
        ("Send that file again from where it stopped (12 bytes received).", "Odebrano: 12"),
        (
            "That is not allowed from here. On Ada {1}, share this computer as Control to change things from another computer.",
            "Urządzenie: Ada {1}",
        ),
        (
            "Send that file again from where it stopped (x bytes received).",
            "Send that file again from where it stopped (x bytes received).",
        ),
    ],
)
def test_remote_refusal_is_localized_without_changing_details(monkeypatch, wire, expected):
    import localization

    monkeypatch.setattr(
        localization,
        "_catalog",
        {
            "This BlindPilot could not do that: {error}": "Błąd: {error}",
            "Send that file again from where it stopped ({have} bytes received).": "Odebrano: {have}",
            "That is not allowed from here. On {device}, share this computer as Control to change things from another computer.": "Urządzenie: {device}",
        },
    )
    request = {"status": "replied", "ok": False, "error": wire}
    transport = ScriptedTransport([_json({"requests": [request]})])
    result = _client(transport, token="tok").ask("dev-2", "blindpilot.send", {})
    assert result.code == "refused"
    assert result.error == expected
