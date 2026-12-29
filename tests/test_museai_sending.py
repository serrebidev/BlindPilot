# SPDX-License-Identifier: MIT
"""What goes to muse-cli with a message, and what comes back around it."""

import json
import threading
import time
from types import SimpleNamespace

import museai_backend


def test_the_hook_uploads_in_pieces_and_names_the_file_in_the_message(monkeypatch, tmp_path):
    import base64

    from museai_cli_patch import sitecustomize

    path = tmp_path / "my notes (1).txt"
    data = b"x" * 100_000
    path.write_bytes(data)
    written, opened = [], []

    def connect(_cfg):
        return SimpleNamespace(
            call_json=lambda method, body: written.append((method, body)),
            _open=lambda method, *a, **k: opened.append((method, a, k)),
        )

    cli = SimpleNamespace(connect=connect)
    sitecustomize._send_with(cli, {"files": [str(path)], "in_reply_to": "m1"})
    gw = cli.connect({})
    cli.connect({})  # Reconnecting while waiting uploads nothing again.
    # muse-cli passes some arguments by place; those calls go through as they are.
    gw._open("chat.history", None, {"limit": 1}, None, route=None)
    gw._open("chat.stream", body={"items": [{"type": "text", "text": "Hi"}]})
    assert all(len(json.dumps(b)) < 60_000 for _m, b in written)
    assert b"".join(base64.b64decode(b["data_base64"]) for _m, b in written) == data
    assert [b["overwrite"] for _m, b in written] == [True, False, False]
    target = written[0][1]["path"]
    assert target.startswith("workspace/user/files/my_notes__1__") and target.endswith(".txt")
    assert opened[0] == ("chat.history", (None, {"limit": 1}, None), {"route": None})
    body = opened[1][2]["body"]
    assert body["in_reply_to"] == "m1"
    assert body["items"][1] == {
        "type": "file_ref",
        "mime_type": "text/plain",
        "path": target,
        "filename": "my notes (1).txt",
    }


def test_two_callers_share_one_sign_in_renewal(monkeypatch):
    renewals = []

    def renew(binary=None, cdp_timeout=15.0):
        renewals.append(1)
        time.sleep(0.1)
        return True, "Renewed."

    monkeypatch.setattr(museai_backend, "_LAST_REFRESH_ATTEMPT", 0.0)
    monkeypatch.setattr(museai_backend, "_LAST_REFRESH_OK", False)
    monkeypatch.setattr(museai_backend, "refresh_museai_cookies", renew)
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(museai_backend.maybe_refresh_museai_cookies())
        )
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(renewals) == 1
    assert [ok for ok, _said in results] == [True, True]


def test_the_error_stream_after_an_answer_does_not_hide_it():
    assert museai_backend.json_in('[{"a": 1}]\nPreparing [your] export...') == [{"a": 1}]
    assert museai_backend.json_in("nothing") is None
