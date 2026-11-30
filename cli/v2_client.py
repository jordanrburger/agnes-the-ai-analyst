"""HTTP client helpers for /api/v2/* endpoints (CLI side)."""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cli import maintenance
from cli.client import forget_revoked_elevation, query_timeout, send_dropping_revoked_elevation
from cli.config import get_server_url, get_token
from cli.error_render import render_error
from cli.server_moved import is_redirect, redirect_body

if TYPE_CHECKING:
    import pyarrow as pa


@dataclass
class V2ClientError(Exception):
    status_code: int
    body: Any
    # `message` retained for backwards compat with any existing caller
    # that reads `.message`. Renderer is the canonical str path now.
    message: str = ""

    def __str__(self) -> str:
        # Prefer the structured renderer — it pretty-prints typed BQ errors
        # (cross_project_forbidden, remote_scan_too_large, etc.) instead
        # of the historical truncate-and-flatten form. Falls back to
        # truncated form for unrecognized bodies, so we never make output
        # WORSE than the status-quo (#160 §4.7).
        return render_error(self.status_code, self.body)


class V2MaintenanceError(V2ClientError):
    def __init__(self, method: str | None, resp: httpx.Response):
        super().__init__(status_code=resp.status_code, body=None, message=maintenance.friendly_message(method, resp))

    def __str__(self) -> str:
        return self.message


def _headers() -> dict:
    token = get_token()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _parse_error_body(r: httpx.Response) -> Any:
    if "json" in r.headers.get("content-type", ""):
        try:
            return r.json()
        except Exception:
            return r.text
    return r.text


def _send(method: str, send: Callable[[float | None], httpx.Response]) -> httpx.Response:
    r = send_dropping_revoked_elevation(lambda: maintenance.send_with_maintenance_wait(method, send))
    if maintenance.is_maintenance_response(r):
        raise V2MaintenanceError(method, r)
    return r


def _raise_for_status(r: httpx.Response, request: httpx.Request | None = None) -> None:
    """Turn a non-success response into a V2ClientError — or, for a 401, one
    of the two typed credential errors (`cli/auth_errors.py`, spec §5.2).

    A 3xx is checked FIRST and separately: these helpers only ever guarded
    `>= 400`, so a redirect fell through to `r.json()` on an empty body and
    surfaced as `internal CLI error (JSONDecodeError)` — no status, no
    destination, no remedy. See `cli/server_moved.py` for why the redirect
    is explained rather than followed.

    A 401 is where every credential fails, regardless of which endpoint this
    client called — `agnes auth status`/`whoami`, `agnes library`, `agnes
    chat`, and every other `/api/*` caller through this module — so it is
    classified here, once, via `cli.auth_errors.classify_401`, instead of
    each command re-deriving `not_signed_in` vs `credential_expired` from the
    response body. A 403 is left as a plain `V2ClientError`: it means
    "authenticated but not permitted" (an RBAC refusal), a different failure
    than "this credential itself no longer works".
    """
    if is_redirect(r.status_code):
        raise V2ClientError(status_code=r.status_code, body=redirect_body(r, get_server_url()))
    if r.status_code == 401:
        from cli.auth_errors import classify_401, response_request

        sent = request if request is not None else response_request(r)
        raise classify_401(_parse_error_body(r), request=sent)
    if r.status_code >= 400:
        raise V2ClientError(status_code=r.status_code, body=_parse_error_body(r))


def api_get_json(path: str, /, *, headers: dict | None = None, timeout: float = 30, **params) -> dict:
    """GET `path`, raising `V2ClientError` on a non-2xx response.

    `timeout` defaults to 30s for the general case but is a real parameter
    (task-7-review I-4) so a best-effort local read that must not hang the
    terminal — `agnes status --json`'s `_identity_for_status`, `agnes
    whoami`'s `_fetch_me` — can pass a short one instead of standing up a
    second HTTP client just to get a different timeout.
    """
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send(
        "GET",
        lambda cap: httpx.get(
            url,
            headers={**_headers(), **(headers or {})},
            params=params or None,
            timeout=timeout if cap is None else min(timeout, cap),
        ),
    )
    _raise_for_status(r)
    return r.json()


def api_post_json(path: str, payload: dict, *, headers: dict | None = None) -> dict:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send(
        "POST", lambda _cap: httpx.post(url, json=payload, headers={**_headers(), **(headers or {})}, timeout=120)
    )
    _raise_for_status(r)
    return r.json()


def api_delete(path: str, /, **params) -> dict:
    """DELETE `path`, optionally with query parameters.

    ``path`` is positional-only for the same reason ``api_get_stream``'s is:
    a route whose own query parameter is named ``path`` must not collide
    with this function's first argument.
    """
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send("DELETE", lambda _cap: httpx.delete(url, headers=_headers(), params=params or None, timeout=30))
    _raise_for_status(r)
    if not r.content:
        return {}
    if "json" in r.headers.get("content-type", ""):
        return r.json()
    return {}


def api_put_json(path: str, payload: dict) -> dict:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send("PUT", lambda _cap: httpx.put(url, json=payload, headers=_headers(), timeout=30))
    _raise_for_status(r)
    if not r.content:
        return {}
    return r.json()


def api_put_bytes(path: str, data: bytes, content_type: str, *, timeout: float = 120) -> dict:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = httpx.put(url, content=data, headers={**_headers(), "Content-Type": content_type}, timeout=timeout)
    _raise_for_status(r)
    if not r.content:
        return {}
    return r.json()


def api_patch_json(path: str, payload: dict) -> dict:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send("PATCH", lambda _cap: httpx.patch(url, json=payload, headers=_headers(), timeout=30))
    _raise_for_status(r)
    if not r.content:
        return {}
    return r.json()


def api_post_multipart(
    path: str,
    *,
    files: dict | None = None,
    data: dict | None = None,
) -> dict:
    """POST a multipart/form-data request — used for Store ZIP/photo uploads.

    `files` mirrors httpx.post(..., files=...): each value is an
    (filename, bytes, content_type) tuple or an open file-like object.
    `data` is the form fields. Returns parsed JSON.
    """
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send(
        "POST",
        lambda _cap: httpx.post(
            url, files=files or None, data=data or None, headers=_headers(), timeout=query_timeout(600)
        ),
    )
    _raise_for_status(r)
    return r.json()


def api_put_multipart(
    path: str,
    *,
    files: dict | None = None,
    data: dict | None = None,
) -> dict:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send(
        "PUT",
        lambda _cap: httpx.put(
            url, files=files or None, data=data or None, headers=_headers(), timeout=query_timeout(600)
        ),
    )
    _raise_for_status(r)
    return r.json()


def api_get_stream(path: str, dest: io.IOBase | str, /, *, overwrite: bool = True, **params) -> int:
    """Stream a binary response (e.g. /bundle.zip) into ``dest``.

    ``dest`` is either a writable binary file-like or a filesystem path.
    Returns the byte count written. Raises V2ClientError on non-2xx with
    the parsed error body.

    ``path``/``dest`` are positional-only (task-5-review Critical 1): a
    caller downloading a route whose OWN query parameter happens to be
    named ``path`` (e.g. `GET .../files/download?path=<file>`) needs
    `path=<file>` to land in ``**params``, not collide with this
    function's first positional argument of the same name — before the
    ``/`` that used to raise ``TypeError: got multiple values for
    argument 'path'`` on every real call.
    """
    url = f"{get_server_url().rstrip('/')}{path}"
    with httpx.stream(
        "GET",
        url,
        headers=_headers(),
        params=params or None,
        timeout=query_timeout(600),
    ) as r:
        # A redirect here is worse than elsewhere: without this the 3xx is
        # not an error, so the loop below writes the redirect's (empty) body
        # to `dest` and reports success — a downloaded file that is not the
        # file. Checked before the `>= 400` branch, which never saw it.
        if is_redirect(r.status_code):
            raise V2ClientError(status_code=r.status_code, body=redirect_body(r, get_server_url()))
        if r.status_code >= 400:
            # Read the (likely small) error body, then hand it to the SAME
            # classifier every other verb uses — a 401 here must raise the
            # typed `cli.auth_errors` error (`not_signed_in` /
            # `credential_expired` / `credential_rejected`), not a generic
            # `V2ClientError` that reports an expired credential as an
            # unexplained download failure.
            body = b"".join(r.iter_bytes())
            headers = {k: v for k, v in r.headers.items() if k.lower() not in ("content-encoding", "content-length")}
            buffered = httpx.Response(r.status_code, content=body, headers=headers)
            from cli.auth_errors import response_request

            forget_revoked_elevation(r)
            sent_request = response_request(r)
            if maintenance.is_maintenance_response(buffered):
                raise V2MaintenanceError("GET", buffered)
            _raise_for_status(buffered, sent_request)
        if not isinstance(dest, str):
            total = 0
            for chunk in r.iter_bytes():
                dest.write(chunk)
                total += len(chunk)
            return total
        # A path destination is written ATOMICALLY: the stream lands in a
        # temporary file beside the destination and only replaces it once
        # the whole body arrived. Opening `dest` itself with "wb" truncated
        # it up front, so a mid-stream failure (a dropped connection, a
        # server error after the headers) replaced an existing, complete
        # file with a partial one — with `--force` on a real download, that
        # is data loss for a file the caller already had.
        import os
        import stat
        import tempfile

        directory = os.path.dirname(os.path.abspath(dest)) or "."
        # The mode the replacement must end up with. `os.replace` swaps in
        # the temp file's INODE, so unlike the old `open(dest, "wb")` — which
        # truncated the existing inode and kept its mode — nothing carries
        # the destination's permissions over by itself: an existing 0600
        # secret or 0755 script came back world-readable / non-executable
        # after `--force` (Devin Review on #2529). Existing destination →
        # its own mode; new file → the umask-derived mode `open()` would
        # have created (`mkstemp` alone makes it 0600).
        try:
            keep_mode: int | None = stat.S_IMODE(os.stat(dest).st_mode)
        except OSError:
            keep_mode = None
        if keep_mode is None:
            umask = os.umask(0)
            os.umask(umask)
            keep_mode = 0o666 & ~umask
        fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=f".{os.path.basename(dest)}.", suffix=".part")
        total = 0
        try:
            with os.fdopen(fd, "wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
                    total += len(chunk)
                if hasattr(os, "fchmod"):
                    os.fchmod(fh.fileno(), keep_mode)
            if overwrite:
                os.replace(tmp_path, dest)
            else:
                os.link(tmp_path, dest)
                os.unlink(tmp_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return total


def _post_arrow(path: str, payload: dict) -> tuple[pa.Table, httpx.Headers]:
    url = f"{get_server_url().rstrip('/')}{path}"
    r = _send("POST", lambda _cap: httpx.post(url, json=payload, headers=_headers(), timeout=query_timeout(600)))
    _raise_for_status(r)
    import pyarrow as pa

    reader = pa.ipc.open_stream(io.BytesIO(r.content))
    return reader.read_all(), r.headers


def api_post_arrow(path: str, payload: dict) -> pa.Table:
    """Post JSON, expect Arrow IPC stream response."""
    table, _headers = _post_arrow(path, payload)
    return table


def api_post_arrow_with_headers(path: str, payload: dict) -> tuple[pa.Table, httpx.Headers]:
    """Like :func:`api_post_arrow`, but also returns the response headers.

    ``/api/v2/scan`` has no JSON body to carry values like
    ``X-Agnes-Row-Scope``, ``X-Agnes-Policy-Fingerprint`` or
    ``X-Agnes-Policy-Table-Id`` (table access policies §10.3, §3.4) -- a
    caller that needs them (``agnes snapshot create``/``refresh``,
    ``cli/commands/snapshot.py``) reads this instead of the header-blind
    :func:`api_post_arrow`.
    """
    return _post_arrow(path, payload)
