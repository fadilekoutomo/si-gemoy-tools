#!/usr/bin/env python3
"""YouTube Data API v3 helper for the custom.youtube connector.

Stdlib only (urllib). No google-api-python-client, no third-party packages.

Auth comes from the registered connection ``custom.youtube`` through the
dynamic-credential surrogate in
``/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py``.
No client ID, client secret, access token or refresh token is ever stored in
this file, in a command argument, in an environment variable or in a log.
The surrogate only ever travels inside the Authorization header, which this
script never prints.

Commands:
  upload        Resumable upload of one video (videos.insert).
  list-videos   Newest videos on the connected channel (uploads playlist).
  channel-info  The connected channel (channels.list mine=true).
  video-status  Privacy, publish time and processing state of one video.

Every command prints one JSON object to stdout. Progress and human notes go
to stderr. Exit code 0 means the API call succeeded; anything else means it
did not, and stdout stays empty so a failed call is never mistaken for data.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import (  # noqa: E402
    DynamicCredentialError,
    add_surrogate_to_request,
    read_json_response,
    read_response_body,
)

CONNECTOR_NAME = "custom.youtube"
API_BASE = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
ALLOWED_HOSTS = ["www.googleapis.com"]

# Chunk size for the resumable upload. Google requires every chunk except the
# last to be a multiple of 256 KiB.
CHUNK_SIZE = 1024 * 1024
MAX_RETRIES = 5
RETRYABLE_STATUS = (500, 502, 503, 504)

VALID_PRIVACY = ("private", "unlisted", "public")
DEFAULT_CATEGORY_ID = "22"  # People & Blogs, the default in Google's own
# upload sample. For cat videos pass 15 (Pets & Animals) instead.


class YoutubeError(RuntimeError):
    """An error returned by the YouTube Data API, or a local failure."""


class _Retryable(YoutubeError):
    """A transient upload failure (5xx or network error). Safe to retry."""


class _UploadFinished(Exception):
    """Carries the finished video resource when a status query completes."""

    def __init__(self, payload: dict):
        super().__init__("upload already finished")
        self.payload = payload


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _emit(payload: dict) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _fail(message: str) -> "NoReturn":
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def _opener() -> urllib.request.OpenerDirector:
    """An opener with no redirect handler at all.

    Redirects are refused by construction, and HTTP 308 (Resume
    Incomplete) reaches the caller as an HTTPError instead of being
    mistaken for a redirect, which is what the resumable upload
    protocol needs.

    ProxyHandler comes first and is mandatory on this VM: outbound
    traffic must go through the egress proxy (https_proxy env), which
    is also the Sentinel that swaps the hsurr: surrogate for the real
    credential. A custom opener without it connects direct to the API
    host and fails the TLS handshake (SSL WRONG_VERSION_NUMBER).
    """
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.ProxyHandler())
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    return opener


def _apply_auth(request: urllib.request.Request) -> None:
    """Attach the surrogate bearer token, or explain why it is missing."""
    try:
        add_surrogate_to_request(
            request, CONNECTOR_NAME, allowed_hosts=ALLOWED_HOSTS
        )
    except (DynamicCredentialError, OSError) as err:
        raise YoutubeError(
            f"no usable credential for {CONNECTOR_NAME}: {err}. "
            "Connect the channel first (see CONNECTOR.md) and retry."
        ) from err


def _open(request: urllib.request.Request, data: bytes | None = None,
          timeout: float = 180.0):
    """Open an authenticated API request. HTTP errors become YoutubeError."""
    _apply_auth(request)
    try:
        return _opener().open(request, data=data, timeout=timeout)
    except urllib.error.HTTPError as err:
        raise _api_error(err) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise YoutubeError(f"network error calling {request.full_url}: {err}") from err


def _open_upload(request: urllib.request.Request, data: bytes | None = None,
                 timeout: float = 300.0):
    """Open an authenticated upload request. HTTPError propagates so the
    caller can handle 308 Resume Incomplete itself."""
    _apply_auth(request)
    return _opener().open(request, data=data, timeout=timeout)


def _api_error(err: urllib.error.HTTPError) -> YoutubeError:
    """Turn an HTTPError into a readable YoutubeError from Google's body."""
    if err.code in (301, 302, 303, 307, 308):
        return YoutubeError(
            f"HTTP {err.code} redirect refused, verify the endpoint"
        )
    try:
        body = read_response_body(err)
        payload = json.loads(body.decode("utf-8", errors="replace"))
        info = payload.get("error", {})
        message = info.get("message", "")
        reasons = [
            e.get("reason", "") for e in info.get("errors", [])
            if isinstance(e, dict)
        ]
        detail = f"HTTP {err.code}"
        if reasons:
            detail += f" ({', '.join(r for r in reasons if r)})"
        if message:
            detail += f": {message}"
        return YoutubeError(detail)
    except (ValueError, AttributeError, UnicodeDecodeError):
        return YoutubeError(f"HTTP {err.code} from YouTube (unparsable body)")


def _api_get(path: str, params: dict) -> dict:
    """One authenticated GET against the YouTube Data API. Returns parsed JSON."""
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{API_BASE}{path}?{query}", method="GET")
    with _open(request) as response:
        return read_json_response(response)


def _parse_publish_at(value: str) -> str:
    """Validate an ISO 8601 publish time and return it in RFC 3339 form."""
    text = value.strip()
    try:
        parsed = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as err:
        raise YoutubeError(
            f"--publish-at {value!r} is not ISO 8601 "
            "(example: 2026-11-28T07:00:00+07:00)"
        ) from err
    if parsed.tzinfo is None:
        _log("warning: --publish-at has no timezone, assuming UTC")
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    now = _dt.datetime.now(_dt.timezone.utc)
    if parsed <= now:
        _log(
            "warning: --publish-at is in the past, "
            "YouTube will publish the video right away"
        )
    return parsed.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_metadata(title: str, description: str, tags: list[str]) -> None:
    if not title or len(title) > 100:
        raise YoutubeError("title must be 1 to 100 characters")
    if "<" in title or ">" in title:
        raise YoutubeError("title must not contain < or > (YouTube rejects them)")
    if len(description.encode("utf-8")) > 5000:
        raise YoutubeError("description must be at most 5000 bytes")
    if "<" in description or ">" in description:
        raise YoutubeError("description must not contain < or >")
    total = sum(len(t) for t in tags) + max(0, len(tags) - 1)
    if total > 500:
        raise YoutubeError("tags must total at most 500 characters")


def _initiate_session(body: dict, file_size: int, mime: str) -> str:
    """Start a resumable upload. Returns the session URI from Location."""
    url = f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status"
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, method="POST")
    request.add_header("Content-Type", "application/json; charset=UTF-8")
    request.add_header("X-Upload-Content-Length", str(file_size))
    request.add_header("X-Upload-Content-Type", mime)
    with _open(request, data=data) as response:
        session_uri = response.headers.get("Location")
    if not session_uri:
        raise YoutubeError(
            "YouTube accepted the initiate request but returned no "
            "Location header, so there is no session URI to upload to"
        )
    return session_uri


def _stored_bytes(range_header: str) -> int:
    """Bytes YouTube has stored, from a Range header like bytes=0-999999."""
    if not range_header:
        return 0
    try:
        end = int(range_header.split("=", 1)[1].rsplit("-", 1)[1])
    except (IndexError, ValueError) as exc:
        raise YoutubeError(
            f"unparsable Range header from YouTube: {range_header!r}"
        ) from exc
    return end + 1


def _query_upload_state(session_uri: str, file_size: int) -> int:
    """Ask YouTube how many bytes it already has. Returns the byte count.

    Returns 0 when nothing is stored yet. Raises _UploadFinished when the
    upload already completed, carrying the finished video resource.
    """
    request = urllib.request.Request(session_uri, method="PUT")
    request.add_header("Content-Length", "0")
    request.add_header("Content-Range", f"bytes */{file_size}")
    try:
        with _open_upload(request, data=b"") as response:
            payload = read_json_response(response)
            if "id" in payload:
                raise _UploadFinished(payload)
            return file_size
    except urllib.error.HTTPError as err:
        if err.code == 308:
            return _stored_bytes(err.headers.get("Range", ""))
        if err.code in RETRYABLE_STATUS:
            raise _Retryable(str(_api_error(err))) from err
        raise _api_error(err) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise _Retryable(f"network error querying upload state: {err}") from err


def _put_chunk(session_uri: str, chunk: bytes, start: int, file_size: int,
               mime: str, timeout: float = 120.0) -> dict | int:
    """PUT one chunk. Returns the video resource on completion, else the
    number of bytes YouTube has stored. Raises _Retryable on 5xx or a
    network error, YoutubeError on anything permanent."""
    end = start + len(chunk) - 1
    request = urllib.request.Request(session_uri, method="PUT")
    request.add_header("Content-Type", mime)
    request.add_header("Content-Length", str(len(chunk)))
    request.add_header("Content-Range", f"bytes {start}-{end}/{file_size}")
    try:
        with _open_upload(request, data=chunk, timeout=timeout) as response:
            if response.status in (200, 201):
                return read_json_response(response)
            raise YoutubeError(
                f"unexpected HTTP {response.status} on chunk upload"
            )
    except urllib.error.HTTPError as err:
        if err.code == 308:
            return _stored_bytes(err.headers.get("Range", ""))
        if err.code in RETRYABLE_STATUS:
            raise _Retryable(str(_api_error(err))) from err
        raise _api_error(err) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise _Retryable(f"network error during chunk upload: {err}") from err


def _sleep_backoff(attempt: int) -> None:
    time.sleep(min(2 ** attempt, 32))


def cmd_upload(args: argparse.Namespace) -> int:
    if not os.path.isfile(args.file):
        raise YoutubeError(f"file not found: {args.file}")
    file_size = os.path.getsize(args.file)
    if file_size == 0:
        raise YoutubeError("file is empty, nothing to upload")
    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else []
    _validate_metadata(args.title, args.description, tags)

    privacy = args.privacy
    publish_at = None
    if args.publish_at:
        # publishAt is only valid on a private video that has never been
        # published (YouTube Data API, video resource, status.publishAt).
        if privacy != "private":
            _log(
                "note: --publish-at needs a private video, "
                f"forcing --privacy private (was {privacy})"
            )
            privacy = "private"
        publish_at = _parse_publish_at(args.publish_at)

    mime = mimetypes.guess_type(args.file)[0] or "application/octet-stream"
    if not mime.startswith("video/") and mime != "application/octet-stream":
        raise YoutubeError(
            f"refusing to upload {args.file} as {mime}; "
            "YouTube accepts video/* or application/octet-stream"
        )

    status: dict = {"privacyStatus": privacy}
    if publish_at:
        status["publishAt"] = publish_at
    body = {
        "snippet": {
            "title": args.title,
            "description": args.description,
            "tags": tags,
            "categoryId": args.category_id,
        },
        "status": status,
    }

    chunks = (file_size + CHUNK_SIZE - 1) // CHUNK_SIZE
    _log(
        f"upload plan: {file_size} bytes in {chunks} chunk(s) of "
        f"{CHUNK_SIZE} bytes, category {args.category_id}, "
        f"privacy {privacy}"
        + (f", publish at {publish_at}" if publish_at else "")
    )
    if args.dry_run:
        _log("dry run: no request was sent, no quota was used")
        _emit({
            "dry_run": True,
            "file": args.file,
            "file_size_bytes": file_size,
            "chunks": chunks,
            "chunk_size_bytes": CHUNK_SIZE,
            "mime_type": mime,
            "snippet": body["snippet"],
            "status": body["status"],
            "initiate_url": f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status",
        })
        return 0

    # One initiate call costs 1 unit from the 100/day Video Uploads bucket.
    # A resumed upload reuses the same session URI, so it costs no extra
    # quota. Only a brand-new session (after a 404) costs another unit.
    restarts = 0
    while True:
        session_uri = _initiate_session(body, file_size, mime)
        _log("resumable session opened")
        uploaded = 0
        try:
            with open(args.file, "rb") as handle:
                while uploaded < file_size:
                    handle.seek(uploaded)
                    chunk = handle.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    attempt = 0
                    while True:
                        try:
                            result = _put_chunk(
                                session_uri, chunk, uploaded, file_size, mime
                            )
                        except _Retryable as err:
                            if attempt < MAX_RETRIES:
                                attempt += 1
                                _log(
                                    f"retriable error on chunk at byte "
                                    f"{uploaded} ({err}), retry {attempt} "
                                    f"of {MAX_RETRIES}"
                                )
                                _sleep_backoff(attempt)
                                uploaded = _query_upload_state(
                                    session_uri, file_size
                                )
                                handle.seek(uploaded)
                                chunk = handle.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                continue
                            raise
                        if isinstance(result, dict):
                            _emit(_video_summary(result))
                            return 0
                        uploaded = result
                        _log(
                            f"uploaded {uploaded}/{file_size} bytes "
                            f"({uploaded * 100 // file_size}%)"
                        )
                        break
            if uploaded >= file_size:
                # The last chunk returned 308 instead of the resource, which
                # means the server has every byte but has not answered yet.
                uploaded = _query_upload_state(session_uri, file_size)
                if uploaded >= file_size:
                    raise YoutubeError(
                        "all bytes are on YouTube but no video resource was "
                        "returned; check video-status after a short wait"
                    )
        except _UploadFinished as finished:
            _emit(_video_summary(finished.payload))
            return 0
        except YoutubeError as err:
            if "HTTP 404" in str(err) and restarts < 1:
                # The session URI expired. Start one new session and upload
                # from the beginning; this costs one more insert call.
                restarts += 1
                _log("session URI expired (404), starting a new session")
                continue
            raise
        raise YoutubeError(
            "upload loop ended without a finished video resource; "
            "run video-status once the video appears in list-videos"
        )


def _video_summary(video: dict) -> dict:
    snippet = video.get("snippet", {})
    status = video.get("status", {})
    video_id = video.get("id", "")
    summary = {
        "id": video_id,
        "title": snippet.get("title"),
        "privacyStatus": status.get("privacyStatus"),
        "publishAt": status.get("publishAt"),
        "uploadStatus": status.get("uploadStatus"),
        "watch_url": f"https://www.youtube.com/watch?v={video_id}" if video_id else None,
        "shorts_url": f"https://www.youtube.com/shorts/{video_id}" if video_id else None,
    }
    return summary


def cmd_list_videos(args: argparse.Namespace) -> int:
    # videos.list needs video IDs, so the channel's own videos are reached
    # through its uploads playlist: channels.list (1 unit) gives the
    # playlist ID, playlistItems.list (1 unit) gives the videos.
    channel = _api_get("/channels", {
        "part": "contentDetails",
        "mine": "true",
    })
    items = channel.get("items", [])
    if not items:
        raise YoutubeError("no channel found for the connected account")
    uploads = items[0].get("contentDetails", {}).get(
        "relatedPlaylists", {}).get("uploads")
    if not uploads:
        raise YoutubeError("channel has no uploads playlist")
    params = {
        "part": "snippet,status",
        "playlistId": uploads,
        "maxResults": str(args.max_results),
    }
    if args.page_token:
        params["pageToken"] = args.page_token
    page = _api_get("/playlistItems", params)
    videos = []
    for item in page.get("items", []):
        snippet = item.get("snippet", {})
        status = item.get("status", {})
        video_id = snippet.get("resourceId", {}).get("videoId", "")
        videos.append({
            "id": video_id,
            "title": snippet.get("title"),
            "publishedAt": snippet.get("publishedAt"),
            "privacyStatus": status.get("privacyStatus"),
            "watch_url": f"https://www.youtube.com/watch?v={video_id}" if video_id else None,
        })
    _emit({
        "videos": videos,
        "nextPageToken": page.get("nextPageToken"),
        "totalResults": page.get("pageInfo", {}).get("totalResults"),
    })
    return 0


def cmd_channel_info(args: argparse.Namespace) -> int:
    del args
    channel = _api_get("/channels", {
        "part": "snippet,statistics,contentDetails",
        "mine": "true",
    })
    items = channel.get("items", [])
    if not items:
        raise YoutubeError("no channel found for the connected account")
    item = items[0]
    snippet = item.get("snippet", {})
    stats = item.get("statistics", {})
    _emit({
        "id": item.get("id"),
        "title": snippet.get("title"),
        "handle": snippet.get("customUrl"),
        "description": snippet.get("description"),
        "subscriberCount": stats.get("subscriberCount"),
        "videoCount": stats.get("videoCount"),
        "viewCount": stats.get("viewCount"),
        "uploadsPlaylistId": item.get("contentDetails", {}).get(
            "relatedPlaylists", {}).get("uploads"),
    })
    return 0


def cmd_video_status(args: argparse.Namespace) -> int:
    video = _api_get("/videos", {
        "part": "snippet,status,processingDetails",
        "id": args.video_id,
    })
    items = video.get("items", [])
    if not items:
        raise YoutubeError(f"no video found with id {args.video_id}")
    item = items[0]
    snippet = item.get("snippet", {})
    status = item.get("status", {})
    processing = item.get("processingDetails", {})
    summary = _video_summary(item)
    summary["channelId"] = snippet.get("channelId")
    summary["processingStatus"] = processing.get("processingStatus")
    summary["processingFailureReason"] = processing.get("processingFailureReason")
    _emit(summary)
    return 0


def cmd_video_stats(args: argparse.Namespace) -> int:
    """Show views, likes and comments of one video (videos.list, 1 unit).

    Used to learn from channel performance: compare these numbers across
    videos to see which topic, length or hook performed best.
    """
    video = _api_get("/videos", {
        "part": "snippet,statistics,status",
        "id": args.video_id,
    })
    items = video.get("items", [])
    if not items:
        raise YoutubeError(f"no video found with id {args.video_id}")
    item = items[0]
    snippet = item.get("snippet", {})
    status = item.get("status", {})
    stats = item.get("statistics", {})
    _emit({
        "id": item.get("id"),
        "title": snippet.get("title"),
        "publishedAt": snippet.get("publishedAt"),
        "privacyStatus": status.get("privacyStatus"),
        "viewCount": stats.get("viewCount"),
        "likeCount": stats.get("likeCount"),
        "commentCount": stats.get("commentCount"),
    })
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="youtube.py",
        description=(
            "YouTube Data API v3 helper for the custom.youtube connector. "
            "Stdlib only. Auth comes from the registered connection."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser(
        "upload",
        help="Upload one video with a resumable upload (videos.insert).",
        description=(
            "Upload one video with the resumable protocol: open a session, "
            "then PUT 1 MiB chunks, resuming after interruptions. A failed "
            "upload never re-uploads from scratch while its session lives."
        ),
    )
    up.add_argument("--file", required=True, help="Video file to upload.")
    up.add_argument("--title", required=True, help="Video title, 1 to 100 chars.")
    up.add_argument("--description", default="", help="Video description.")
    up.add_argument("--tags", default="",
                    help="Comma-separated tags, 500 chars total.")
    up.add_argument("--category-id", default=DEFAULT_CATEGORY_ID,
                    help="Video category ID. Default 22 (People & Blogs). "
                    "Use 15 (Pets & Animals) for cat videos.")
    up.add_argument("--privacy", choices=VALID_PRIVACY, default="private",
                    help="Privacy status. Default private (safest first "
                    "upload). Use public or unlisted once the first upload "
                    "is verified.")
    up.add_argument("--publish-at", default="",
                    help="ISO 8601 time to publish at (schedule). Forces "
                    "privacy private. Example: 2026-11-28T07:00:00+07:00.")
    up.add_argument("--dry-run", action="store_true",
                    help="Validate everything and print the upload plan "
                    "without sending any request or using any quota.")
    up.set_defaults(func=cmd_upload)

    lv = sub.add_parser(
        "list-videos",
        help="List the newest videos on the connected channel.",
        description=(
            "Lists videos through the channel uploads playlist "
            "(channels.list plus playlistItems.list, 1 unit each)."
        ),
    )
    lv.add_argument("--max-results", type=int, default=10,
                    help="Videos per page, 1 to 50. Default 10.")
    lv.add_argument("--page-token", default="",
                    help="nextPageToken from a previous call.")
    lv.set_defaults(func=cmd_list_videos)

    ci = sub.add_parser(
        "channel-info",
        help="Show the connected channel (channels.list mine=true).",
    )
    ci.set_defaults(func=cmd_channel_info)

    vs = sub.add_parser(
        "video-status",
        help="Show privacy, publish time and processing state of one video.",
    )
    vs.add_argument("--video-id", required=True, help="YouTube video ID.")
    vs.set_defaults(func=cmd_video_status)

    vst = sub.add_parser(
        "video-stats",
        help="Show views, likes and comments of one video.",
    )
    vst.add_argument("--video-id", required=True, help="YouTube video ID.")
    vst.set_defaults(func=cmd_video_stats)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", None) == "list-videos":
        if not 1 <= args.max_results <= 50:
            return _fail("--max-results must be 1 to 50")
    try:
        return args.func(args)
    except YoutubeError as err:
        return _fail(str(err))
    except KeyboardInterrupt:
        return _fail("interrupted by user")


if __name__ == "__main__":
    raise SystemExit(main())
