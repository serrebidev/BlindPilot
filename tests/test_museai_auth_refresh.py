"""Tests for automatic muse.ai cookie refresh (Firefox + Chromium CDP)."""

from __future__ import annotations

import json
import subprocess
import sys
import types

import museai_backend
import museai_worker


def test_is_museai_auth_error_detects_expired_and_missing_cookies():
    assert museai_backend.is_museai_auth_error(
        1, "auth error: api/session -> 401 (cookies expired? re-export)"
    )
    assert museai_backend.is_museai_auth_error(1, "no cookies at /home/u/.config/muse-cli")
    assert museai_backend.is_museai_auth_error(1, "cookies file is empty")
    assert not museai_backend.is_museai_auth_error(0, "auth error: 401")
    assert not museai_backend.is_museai_auth_error(None, "401")
    assert not museai_backend.is_museai_auth_error(1, "network timeout")


def test_format_and_write_netscape_cookies(monkeypatch, tmp_path):
    dest = tmp_path / ".config" / "muse-cli" / "cookies.txt"
    monkeypatch.setattr(museai_backend, "museai_cookies_path", lambda: dest)

    cookies = [
        {
            "name": "hatch_sess",
            "value": "abc123",
            "domain": ".muse.ai",
            "path": "/",
            "secure": True,
            "expires": 1800000000.9,
        },
        {
            "name": "other",
            "value": "val",
            "domain": "muse.ai",
            "path": "/app",
            "secure": False,
            "expires": -1,
        },
    ]

    written = museai_backend._write_museai_cookies(cookies)
    assert written == dest
    lines = dest.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# Netscape HTTP Cookie File"
    assert lines[1] == ".muse.ai\tTRUE\t/\tTRUE\t1800000000\thatch_sess\tabc123"
    assert lines[2] == "muse.ai\tFALSE\t/app\tFALSE\t0\tother\tval"


def test_read_museai_cookies_cdp_filters_domain_and_ignores_events(monkeypatch, tmp_path):
    portfile = tmp_path / "DevToolsActivePort"
    portfile.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")

    state: dict = {"url": "", "sent": [], "closed": False}
    responses = iter(
        [
            json.dumps({"method": "Target.attachedToTarget"}),
            json.dumps(
                {
                    "id": 1,
                    "result": {
                        "cookies": [
                            {"name": "hatch_sess", "value": "tok", "domain": ".muse.ai"},
                            {"name": "x", "value": "y", "domain": "muse.ai"},
                            {"name": "other", "value": "z", "domain": "example.com"},
                        ]
                    },
                }
            ),
        ]
    )

    class _FakeWS:
        def send(self, payload: str) -> None:
            state["sent"].append(json.loads(payload))

        def recv(self) -> str:
            return next(responses)

        def close(self) -> None:
            state["closed"] = True

    def _fake_create(url: str, timeout: float = 0.0) -> _FakeWS:
        state["url"] = url
        state["timeout"] = timeout
        return _FakeWS()

    monkeypatch.setitem(
        sys.modules, "websocket", types.SimpleNamespace(create_connection=_fake_create)
    )

    found = museai_backend._read_museai_cookies_cdp(portfile, timeout=12.0)

    assert state["url"] == "ws://127.0.0.1:9222/devtools/browser/abc"
    assert state["timeout"] == 12.0
    assert state["sent"] == [{"id": 1, "method": "Storage.getCookies"}]
    assert state["closed"] is True
    assert [c["name"] for c in found] == ["hatch_sess", "x"]


def test_refresh_museai_cookies_prefers_firefox_without_cdp(monkeypatch):
    calls: list[list[str]] = []

    def _fake_probe(_binary, args, _timeout):
        calls.append(args)
        return 0, "saved"

    monkeypatch.setattr(museai_backend.agent_backends, "_probe_backend", _fake_probe)
    monkeypatch.setattr(museai_backend, "museai_status", lambda _timeout=20: {"vm_id": "vm-1"})
    monkeypatch.setattr(
        museai_backend,
        "_chromium_devtools_port_files",
        lambda: (_ for _ in ()).throw(AssertionError("CDP should not be called")),
    )

    ok, msg = museai_backend.refresh_museai_cookies(binary="muse-cli")
    assert ok is True
    assert "Firefox" in msg
    assert calls == [["auth", "export", "--browser", "firefox"]]


def test_refresh_museai_cookies_falls_back_when_firefox_cookie_is_expired(monkeypatch, tmp_path):
    portfile = tmp_path / "DevToolsActivePort"
    portfile.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")
    dest = tmp_path / "cookies.txt"
    auth_results = iter([None, {"vm_id": "vm-1"}])

    monkeypatch.setattr(
        museai_backend.agent_backends, "_probe_backend", lambda *_args: (0, "saved")
    )
    monkeypatch.setattr(museai_backend, "museai_status", lambda _timeout=20: next(auth_results))
    monkeypatch.setattr(
        museai_backend, "_chromium_devtools_port_files", lambda: [("Brave", portfile)]
    )
    monkeypatch.setattr(
        museai_backend,
        "_read_museai_cookies_cdp",
        lambda _p, timeout=15.0: [
            {"name": "hatch_sess", "value": "secret", "domain": ".muse.ai", "secure": True}
        ],
    )
    monkeypatch.setattr(museai_backend, "museai_cookies_path", lambda: dest)

    ok, msg = museai_backend.refresh_museai_cookies(binary="muse-cli")
    assert ok is True
    assert "Brave" in msg
    assert "hatch_sess\tsecret" in dest.read_text(encoding="utf-8")


def test_refresh_museai_cookies_falls_back_to_cdp(monkeypatch, tmp_path):
    portfile = tmp_path / "DevToolsActivePort"
    portfile.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")
    dest = tmp_path / "cookies.txt"

    monkeypatch.setattr(
        museai_backend.agent_backends, "_probe_backend", lambda *_args: (1, "no firefox")
    )
    monkeypatch.setattr(museai_backend, "museai_status", lambda _timeout=20: {"vm_id": "vm-1"})
    monkeypatch.setattr(
        museai_backend, "_chromium_devtools_port_files", lambda: [("Brave", portfile)]
    )
    monkeypatch.setattr(
        museai_backend,
        "_read_museai_cookies_cdp",
        lambda _p, timeout=15.0: [
            {"name": "hatch_sess", "value": "secret", "domain": ".muse.ai", "secure": True}
        ],
    )
    monkeypatch.setattr(museai_backend, "museai_cookies_path", lambda: dest)

    ok, msg = museai_backend.refresh_museai_cookies(binary="muse-cli")
    assert ok is True
    assert "Brave" in msg
    assert "hatch_sess\tsecret" in dest.read_text(encoding="utf-8")


def test_refresh_museai_cookies_restores_previous_when_all_fail(monkeypatch, tmp_path):
    portfile = tmp_path / "DevToolsActivePort"
    portfile.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")
    dest = tmp_path / "cookies.txt"
    dest.write_text("original-cookies", encoding="utf-8")

    monkeypatch.setattr(
        museai_backend.agent_backends, "_probe_backend", lambda *_args: (1, "no firefox")
    )
    monkeypatch.setattr(museai_backend, "museai_status", lambda _timeout=20: None)
    monkeypatch.setattr(
        museai_backend, "_chromium_devtools_port_files", lambda: [("Chrome", portfile)]
    )
    monkeypatch.setattr(
        museai_backend,
        "_read_museai_cookies_cdp",
        lambda _p, timeout=15.0: [
            {"name": "hatch_sess", "value": "stale", "domain": ".muse.ai", "secure": True}
        ],
    )
    monkeypatch.setattr(museai_backend, "museai_cookies_path", lambda: dest)

    ok, msg = museai_backend.refresh_museai_cookies(binary="muse-cli")
    assert ok is False
    assert "Chrome" in msg
    assert dest.read_text(encoding="utf-8") == "original-cookies"


def test_refresh_museai_cookies_reports_missing_hatch_sess(monkeypatch, tmp_path):
    portfile = tmp_path / "DevToolsActivePort"
    portfile.write_text("9222\n/devtools/browser/abc\n", encoding="utf-8")

    monkeypatch.setattr(
        museai_backend.agent_backends, "_probe_backend", lambda *_args: (1, "no firefox")
    )
    monkeypatch.setattr(
        museai_backend, "_chromium_devtools_port_files", lambda: [("Chrome", portfile)]
    )
    monkeypatch.setattr(
        museai_backend,
        "_read_museai_cookies_cdp",
        lambda _p, timeout=15.0: [{"name": "theme", "value": "dark", "domain": "muse.ai"}],
    )

    ok, msg = museai_backend.refresh_museai_cookies(binary="muse-cli")
    assert ok is False
    assert "Chrome" in msg


def test_maybe_refresh_respects_cooldown(monkeypatch):
    calls = 0

    def _fake_refresh(binary=None, cdp_timeout=15.0):
        nonlocal calls
        calls += 1
        return False, "nope"

    monkeypatch.setattr(museai_backend, "_LAST_REFRESH_ATTEMPT", 0.0)
    monkeypatch.setattr(museai_backend, "refresh_museai_cookies", _fake_refresh)

    museai_backend.maybe_refresh_museai_cookies(binary="muse-cli", min_interval=60.0)
    museai_backend.maybe_refresh_museai_cookies(binary="muse-cli", min_interval=60.0)
    assert calls == 1


def test_worker_run_retries_once_after_auth_refresh(monkeypatch):
    attempts: list[tuple[int, str, str]] = [
        (1, "", "auth error: api/session -> 401 (cookies expired? re-export)"),
        (0, '{"ok": true}', ""),
    ]
    activities: list[tuple[str, str]] = []

    class _FakeProc:
        def __init__(self, code: int, out: str, err: str) -> None:
            self.returncode = code
            self.pid = 12345
            self._out = out
            self._err = err

        def communicate(self, *_args, **_kwargs):
            return self._out, self._err

        def poll(self):
            return self.returncode

    def _fake_popen(argv, *_args, **_kwargs):
        # On Linux, subprocess_env() runs login_shell_path_dirs() through
        # subprocess.Popen before muse-cli starts; do not let that consume an
        # attempt meant for muse-cli.
        if not argv or argv[0] != "muse-cli":
            return _FakeProc(0, "", "")
        return _FakeProc(*attempts.pop(0))

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(
        museai_backend,
        "maybe_refresh_museai_cookies",
        lambda binary=None: (True, "Refreshed muse.ai sign-in from Brave."),
    )

    worker = museai_worker.MuseAiWorker.__new__(museai_worker.MuseAiWorker)
    worker._cancelled = False
    worker._proc = None
    worker._on_activity = lambda kind, text: activities.append((kind, text))
    code, out, _err = worker._run("muse-cli", ["status"], 10)

    assert code == 0
    assert out == '{"ok": true}'
    assert attempts == []
    assert activities == [("tool", "Refreshed muse.ai sign-in from Brave.")]
