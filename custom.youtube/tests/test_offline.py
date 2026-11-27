#!/usr/bin/env python3
"""Offline simulation of the custom.youtube helper.

Runs the real youtube.py code against a fake YouTube upload server on
localhost. No Google credential, no authd call and no external network.
Auth is stubbed out; only the upload protocol logic is exercised.

Checks:
  1. dry run validates args and prints the plan without any request.
  2. --publish-at forces privacy private even when public was asked.
  3. a full resumable upload: initiate, a 308 after chunk 1, a dropped
     connection on chunk 2 (exercises the retry + resume path), then a
     201 Created with the video resource on the final chunk.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import youtube  # noqa: E402

DUMMY = os.path.join(os.path.dirname(__file__), "dummy.mp4")
FAKE_VIDEO_ID = "dQw4w9WgXcQ"


class FakeYouTube(BaseHTTPRequestHandler):
    """Minimal stand-in for the resumable upload endpoint."""

    protocol_version = "HTTP/1.1"
    received = 0
    initiate_body: dict = {}
    dropped_once = False

    def log_message(self, *args):  # keep test output clean
        pass

    def _send(self, code, body=b"", headers=None):
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        FakeYouTube.initiate_body = json.loads(self.rfile.read(length) or b"{}")
        location = f"http://127.0.0.1:{self.server.server_port}/upload/session1"
        self._send(200, headers={"Location": location})

    def do_PUT(self):
        length = int(self.headers.get("Content-Length", "0"))
        content_range = self.headers.get("Content-Range", "")
        body = self.rfile.read(length) if length else b""
        total = int(content_range.rsplit("/", 1)[1])
        if content_range.startswith("bytes */"):
            # Status query: report what is stored so far.
            if FakeYouTube.received == 0:
                self._send(308)
            else:
                self._send(
                    308,
                    headers={"Range": f"bytes=0-{FakeYouTube.received - 1}"},
                )
            return
        start = int(content_range.split(" ", 1)[1].split("-", 1)[0])
        end = start + len(body) - 1
        # First chunk: pretend the connection broke after the bytes landed.
        if start == 0 and FakeYouTube.received == 0:
            FakeYouTube.received = end + 1
            self._send(308, headers={"Range": f"bytes=0-{end}"})
            return
        # Second chunk, first attempt: drop the connection entirely.
        if start == youtube.CHUNK_SIZE and not FakeYouTube.dropped_once:
            FakeYouTube.dropped_once = True
            self.close_connection = True
            return
        FakeYouTube.received = end + 1
        if FakeYouTube.received >= total:
            resource = {
                "id": FAKE_VIDEO_ID,
                "snippet": {"title": "Offline Test"},
                "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
            }
            self._send(201, json.dumps(resource).encode(),
                       {"Content-Type": "application/json"})
        else:
            self._send(308, headers={"Range": f"bytes=0-{end}"})


def run_main(argv):
    """Run youtube.main with stdout captured. Returns (exit code, stdout)."""
    import io
    from contextlib import redirect_stdout, redirect_stderr
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = youtube.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    if isinstance(code, SystemExit):
        code = code.code if isinstance(code.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def main() -> int:
    assert os.path.isfile(DUMMY), f"missing dummy file: {DUMMY}"
    size = os.path.getsize(DUMMY)
    assert size > youtube.CHUNK_SIZE, (
        f"dummy file must span several chunks, got {size} bytes"
    )

    # 1. Dry run: no request, no quota.
    code, out, _ = run_main([
        "upload", "--file", DUMMY, "--title", "Offline Test",
        "--description", "dry run", "--tags", "cat,kitten",
        "--category-id", "15", "--privacy", "private", "--dry-run",
    ])
    plan = json.loads(out)
    assert code == 0, f"dry run failed with exit {code}"
    assert plan["dry_run"] is True
    assert plan["chunks"] == (size + youtube.CHUNK_SIZE - 1) // youtube.CHUNK_SIZE
    assert plan["snippet"]["categoryId"] == "15"
    print(f"1. dry run OK: {plan['chunks']} chunks planned, no request sent")

    # 2. --publish-at forces privacy private.
    code, out, _ = run_main([
        "upload", "--file", DUMMY, "--title", "Offline Test",
        "--privacy", "public", "--publish-at", "2026-11-28T07:00:00+07:00",
        "--dry-run",
    ])
    plan = json.loads(out)
    assert plan["status"]["privacyStatus"] == "private"
    assert plan["status"]["publishAt"] == "2026-11-28T00:00:00Z"
    print("2. publish-at forces private OK")

    # 3. Full upload against the fake server.
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeYouTube)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    youtube._apply_auth = lambda request: None  # no credential in this test
    youtube._sleep_backoff = lambda attempt: None  # no sleeps in tests
    youtube.UPLOAD_URL = f"http://127.0.0.1:{port}/upload/youtube/v3/videos"
    try:
        code, out, err = run_main([
            "upload", "--file", DUMMY, "--title", "Offline Test",
            "--description", "fake server upload", "--tags", "cat",
            "--category-id", "15", "--privacy", "private",
        ])
    finally:
        server.shutdown()
        server.server_close()
    assert code == 0, f"fake upload failed with exit {code}: {err}"
    result = json.loads(out)
    assert result["id"] == FAKE_VIDEO_ID, f"unexpected video id: {result}"
    assert result["privacyStatus"] == "private"
    body = FakeYouTube.initiate_body
    assert body["snippet"]["categoryId"] == "15"
    assert body["snippet"]["tags"] == ["cat"]
    assert body["status"]["privacyStatus"] == "private"
    assert FakeYouTube.received == size, (
        f"server got {FakeYouTube.received} of {size} bytes"
    )
    print(
        f"3. fake upload OK: {size} bytes in chunks, 308 resume and a "
        f"dropped connection recovered, video id {result['id']}"
    )
    print("ALL OFFLINE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
