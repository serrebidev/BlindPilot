# SPDX-License-Identifier: MIT
"""What BlindPilot needs from muse-cli, loaded only in its child processes."""

import base64
import json
import mimetypes
import os
import re
import sys
import uuid
from importlib.metadata import PackageNotFoundError, version


def assemble(groups, frame):
    if frame.total_chunks <= 1:
        return frame.payload
    if not frame.chunk_id or not 0 <= frame.chunk_index < frame.total_chunks <= 1024:
        raise ValueError("Invalid muse.ai response fragment metadata")
    count, parts = groups.setdefault(frame.chunk_id, (frame.total_chunks, {}))
    if count != frame.total_chunks or (
        frame.chunk_index in parts and parts[frame.chunk_index] != frame.payload
    ):
        raise ValueError("Conflicting muse.ai response fragments")
    parts[frame.chunk_index] = frame.payload
    if (
        len(groups) > 16
        or sum(len(p) for _count, chunks in groups.values() for p in chunks.values())
        > 64 * 1024 * 1024
    ):
        groups.clear()
        raise ValueError("muse.ai response exceeds the receive limit")
    if len(parts) != count:
        return None
    del groups[frame.chunk_id]
    return b"".join(parts[i] for i in range(count))


def install():
    try:
        installed = version("muse-cli")
        from muse_cli import gateway
    except (ImportError, PackageNotFoundError):
        return

    # Current Muse web client adds Run now; 0.3.2's bundled route table predates it.
    gateway.ROUTES.setdefault(
        "tasks.run", {"method": "tasks.run", "http": "POST", "path": "/tasks/{job_id}/run"}
    )
    if installed == "0.3.2":
        _reassemble_chunks(gateway)
    _stream_watch()
    _voice_call()
    _long_send()


def _voice_call():
    from muse_cli import cli

    plain_watch = cli.cmd_watch

    # Calls live in the bridge behind muse-cli's full-screen app. Started here,
    # it runs in muse-cli's own Python without BlindPilot having to find it.
    def watch(args):
        if not os.environ.get("BLINDPILOT_MUSEAI_CALL"):
            return plain_watch(args)
        from muse_cli import bridge

        # The bridge waits on its input in a blocking read, and on Windows that
        # stops any library that looks at standard input while it loads: numpy
        # did, and the call never connected. Requests move to another handle.
        requests = os.dup(0)
        empty = os.open(os.devnull, os.O_RDONLY)
        os.dup2(empty, 0)
        os.close(empty)
        serve = bridge.serve
        # Whatever handle this muse-cli picks, the requests are on ours: a
        # release that moves them itself would otherwise read the empty one.
        bridge.serve = lambda backend, _fd, writer: serve(backend, requests, writer)
        return bridge.main([])

    cli.cmd_watch = watch


def _long_send():
    from muse_cli import cli

    plain_send = cli.cmd_send

    # Windows starts no process with more than 32,767 characters of arguments.
    def send(args):
        if os.environ.get("BLINDPILOT_MUSEAI_STDIN"):
            args.text = sys.stdin.buffer.read().decode("utf-8")
        extra = json.loads(os.environ.get("BLINDPILOT_MUSEAI_EXTRA") or "{}")
        if extra:
            _send_with(cli, extra)
        return plain_send(args)

    cli.cmd_send = send


def _send_with(cli, extra):
    """Send files, or a quoted message, along with the next message.

    muse-cli's own send carries text only. As in the web client, each file is
    first written to the agent's computer, then named in the message.
    """
    plain_connect = cli.connect
    refs = None

    def connect(*args, **kwargs):
        nonlocal refs
        gw = plain_connect(*args, **kwargs)
        if refs is None:  # A later connection only waits for the answer.
            refs = [_upload(gw, path) for path in extra.get("files", [])]
        plain_open = gw._open

        def _open(method, *a, **k):
            if method == "chat.stream":
                body = {**k["body"], "items": [*k["body"]["items"], *refs]}
                if extra.get("in_reply_to"):
                    body["in_reply_to"] = extra["in_reply_to"]
                k["body"] = body
            return plain_open(method, *a, **k)

        gw._open = _open
        return gw

    cli.connect = connect


def _upload(gw, path):
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^a-zA-Z0-9._-]", "_", stem)[:80]
    ext = re.sub(r"[^a-zA-Z0-9.]", "_", ext)
    target = f"workspace/user/files/{stem}_{uuid.uuid4().hex[:8]}{ext}"
    with open(path, "rb") as source:
        first = True
        while True:
            # An outgoing request is one frame of at most 65,535 bytes.
            piece = source.read(40_000)
            if not piece and not first:
                break
            gw.call_json(
                "fs.write",
                body={
                    "path": target,
                    "data_base64": base64.b64encode(piece).decode("ascii"),
                    "overwrite": first,
                    "append": not first,
                    "create_parent": True,
                },
            )
            first = False
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return {"type": "file_ref", "mime_type": mime, "path": target, "filename": name}


def _reassemble_chunks(gateway):
    # 0.3.2 decodes partial protobuf messages; later releases reassemble them.
    def read_frame(self):
        if not hasattr(self, "_blindpilot_chunks"):
            self._blindpilot_chunks = {}
        with self._recv_lock:
            while True:
                data, _flags = self.ws.recv()
                frame = gateway.NoiseTransportFrame()
                frame.ParseFromString(bytes(self.noise.decrypt(bytes(data))))
                payload = assemble(self._blindpilot_chunks, frame)
                if payload is not None:
                    response = gateway.ServiceResponse()
                    response.ParseFromString(payload)
                    service_frame = gateway.ServiceFrame()
                    service_frame.ParseFromString(response.payload)
                    return service_frame

    gateway.Gateway._read_frame = read_frame


def _stream_watch():
    from muse_cli import cli

    plain_watch = cli.cmd_watch

    # 0.3.2's watch sends capabilities as {} and no session, so it never sees a
    # side chat's live status, and prints nothing until it ends. Later releases
    # subscribe properly but print formatted rows, stop after 60 s of quiet,
    # and have no Activity feed, so every version gets this one. With
    # BLINDPILOT_MUSEAI_WATCH set to a chat id, subscribe the way the web
    # client does and stream each event as one JSON line while the agent works.
    # The web client's Activity panel is a second subscription on the same
    # connection: `activity.updated` carries each task and every tool call in
    # it (the command run, the file written) as it happens.
    def watch(args):
        session = os.environ.get("BLINDPILOT_MUSEAI_WATCH")
        if not session:
            return plain_watch(args)
        gw = cli.connect(cli.load_config())
        try:
            chat = gw._open(
                "chat.subscribe",
                body={
                    "after_stream_seq": 0,
                    "after_chat_event_seq": 0,
                    "capabilities": ["chat_cancel", "delta_stream"],
                    "session_id": session,
                },
            )
            streams = {chat}
            try:
                streams.add(
                    gw._open("activity.subscribe", body={"capabilities": ["ACTIVITY_FEED_GOALS"]})
                )
            except Exception:
                pass
            bufs = {}
            while True:
                frame = gw._read_frame()
                if frame.stream_id not in streams:
                    continue
                kind = frame.WhichOneof("kind")
                if kind == "reset":
                    if frame.stream_id == chat:
                        return None
                    streams.discard(frame.stream_id)
                    continue
                part = frame.response if kind == "response" else frame.body_chunk
                buf = bufs.get(frame.stream_id, b"")
                buf += bytes(part.body if kind == "response" else part.data)
                *lines, bufs[frame.stream_id] = buf.split(b"\n")
                for line in lines:
                    if line.strip():
                        sys.stdout.write(line.decode("utf-8", "replace") + "\n")
                sys.stdout.flush()
                if part.end_body and frame.stream_id == chat:
                    return None
        finally:
            gw.close()

    cli.cmd_watch = watch


install()
