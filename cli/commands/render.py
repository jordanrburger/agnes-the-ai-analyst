from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.lib.terminal_text import terminal_plain

_POLL_SECONDS = 1.5
_GIVE_UP_SECONDS = 300
_SAFE_LABEL = re.compile(r"[^A-Za-z0-9_.-]+")


def _detail(resp) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message")
        return f"{detail.get('error')}: {message}" if message else str(detail.get("error"))
    return str(detail or f"HTTP {resp.status_code}")


_TERMINAL_CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _plain(value: Any) -> str:
    return _TERMINAL_CONTROL.sub("", str(value))


def _echo_live_data(live: Any, indent: str) -> None:
    if not isinstance(live, dict) or live.get("state") == "not_applicable":
        return
    reason = f": {_plain(live['reason'])}" if live.get("reason") else ""
    typer.echo(f"{indent}live data: {_plain(live.get('state'))}{reason}")
    for query in live.get("queries") or []:
        if query.get("state") != "ready":
            why = f": {_plain(query['reason'])}" if query.get("reason") else ""
            typer.echo(f"{indent}  - {_plain(query.get('name'))} {_plain(query.get('state'))}{why}")


def _echo_trace(trace: Any, indent: str) -> None:
    if not isinstance(trace, dict):
        return
    reason = f": {terminal_plain(trace['reason'])}" if trace.get("reason") else ""
    cut = ", truncated" if trace.get("truncated") else ""
    for count in ("hidden", "untraced", "dropped"):
        if trace.get(count):
            cut += f", {int(trace[count])} {count}"
    typer.echo(
        f"{indent}trace: {terminal_plain(trace.get('state'))}{reason}, {len(trace.get('elements') or [])} number(s): "
        f"{trace.get('verified') or 0} verified, {trace.get('mismatch') or 0} mismatch, "
        f"{trace.get('unverified') or 0} unverified{cut}"
    )
    for cell in trace.get("elements") or []:
        if cell.get("verdict") == "verified":
            continue
        why = f" ({terminal_plain(cell['reason'])})" if cell.get("reason") else ""
        typer.echo(
            f"{indent}  - {terminal_plain(cell.get('query'))}.{terminal_plain(cell.get('field'))} "
            f"shows {terminal_plain(cell.get('text'))!r}: {terminal_plain(cell.get('verdict'))}, {terminal_plain(cell.get('state'))}{why}"
        )


def render_command(
    target: str = typer.Argument(..., help="An http(s) URL, or an artifact id, share id or reader link"),
    version: int | None = typer.Option(None, "--version", min=1, help="Artifact version (default: newest live)"),
    viewport: list[str] | None = typer.Option(
        None, "--viewport", help="desktop, tablet, phone or WIDTHxHEIGHT; repeat up to three times"
    ),
    wait_ms: int | None = typer.Option(None, "--wait-ms", min=0, max=30000, help="Longest wait for the page to load"),
    scheme: str | None = typer.Option(None, "--scheme", help="light or dark"),
    full_page: bool = typer.Option(False, "--full-page", help="Capture the whole page, not only the viewport"),
    out: Path = typer.Option(Path("."), "--out", help="Directory the PNG screenshots are written to"),
    as_url: bool = typer.Option(
        False, "--url", help="Treat TARGET as a plain URL even when it looks like a reader link"
    ),
    trace: bool = typer.Option(
        False, "--trace", help="Also check each number bound to live data against its source (artifacts only)"
    ),
    selector: str | None = typer.Option(None, "--selector", help="With --trace: only numbers inside this CSS selector"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Render an artifact version or a URL and save its screenshots.

    Artifact versions open with your own read access; URLs open with no Agnes credentials through the
    instance's sandbox egress rules.

    A render helps find defects (console errors, failed requests, overflow); it does not prove a page looks right.

    Live data that did not load is a finding, except "unobservable: runner_without_live_data" (a render runner older
    than the server), which is shown but not counted.

    --trace lists each visible number bound to live data and has the server check it against its source for you,
    now: "verified" means the element's rendered text matches that value; numbers decorated with CSS content or
    hidden by styles stay "unverified" (styled_content, obscured), and cells in a shadow root are not traced.
    """
    body: dict[str, Any] = {"full_page": full_page}
    from src.artifacts.refs import ArtifactRefError, parse_argument_ref

    try:
        kind, token = ("url", target) if as_url else parse_argument_ref(target)
    except ArtifactRefError:
        kind, token = "url", target
    if kind == "words":
        from cli.commands.artifact import by_link_words

        kind, token = "share", str(by_link_words(target, token).get("share_id") or token)
    if kind == "url":
        body["url"] = token
    else:
        body["artifact_id"] = token
    if version is not None:
        body["version"] = version
    if viewport:
        body["viewports"] = viewport
    if wait_ms is not None:
        body["wait_ms"] = wait_ms
    if scheme:
        body["color_scheme"] = scheme
    if trace:
        body["trace"] = True
    if selector:
        body["selector"] = selector
    resp = api_post("/api/render-jobs", json=body)
    if resp.status_code >= 400:
        typer.echo(f"Render refused: {_detail(resp)}", err=True)
        raise typer.Exit(1)
    job = resp.json()
    path = f"/api/render-jobs/{quote(str(job['id']), safe='')}"
    give_up = time.monotonic() + _GIVE_UP_SECONDS
    while job.get("status") in ("queued", "running") and time.monotonic() < give_up:
        time.sleep(_POLL_SECONDS)
        resp = api_get(path)
        if resp.status_code >= 400:
            typer.echo(f"Render lookup failed: {_detail(resp)}", err=True)
            raise typer.Exit(1)
        job = resp.json()
    saved: list[str] = []
    out.mkdir(parents=True, exist_ok=True)
    for item in job.get("viewports") or []:
        shot = item.get("screenshot") if isinstance(item, dict) else None
        if not isinstance(shot, dict) or not shot.get("url"):
            continue
        png = api_get(str(shot["url"]), timeout=60)
        if png.status_code != 200:
            continue
        label = _SAFE_LABEL.sub("_", str(item.get("label") or "viewport"))[:40]
        dest = out / f"render-{job['id'][:12]}-{label}.png"
        dest.write_bytes(png.content)
        saved.append(str(dest))
    if as_json:
        typer.echo(json.dumps({**job, "saved": saved, "source": "server"}, indent=2, default=str))
        return
    typer.echo(f"Render {job['id']}: {job['status']}" + (f" ({job['outcome']})" if job.get("outcome") else ""))
    if job.get("error"):
        typer.echo(f"  did not run: {job['error']}")
    target_info = job.get("target") or {}
    if target_info.get("kind") == "artifact":
        typer.echo(
            f"  artifact {target_info.get('artifact_id')} v{target_info.get('version')} "
            f"sha256 {str(target_info.get('version_sha256') or '')[:16]}"
        )
    for item in job.get("viewports") or []:
        typer.echo(
            f"  {item.get('label')} {item.get('width')}x{item.get('height')}: "
            f"{'ready' if item.get('ready') else 'not ready'}"
            f"{', timed out' if item.get('timed_out') else ''}, "
            f"{len(item.get('console_errors') or [])} console error(s), "
            f"{len(item.get('page_errors') or [])} uncaught exception(s), "
            f"{len(item.get('failed_requests') or [])} failed request(s)"
            f"{', horizontal overflow' if item.get('horizontal_overflow') else ''}"
        )
        for line in (item.get("page_errors") or [])[:5] + (item.get("console_errors") or [])[:5]:
            typer.echo(f"    - {line}")
        _echo_live_data(item.get("live_data"), "    ")
        _echo_trace(item.get("trace"), "    ")
    live = job.get("live_data") if isinstance(job.get("live_data"), dict) else None
    if live and live.get("state") != "not_applicable":
        summary = f" ({_plain(live['summary'])})" if live.get("summary") else ""
        typer.echo(f"  live data: {_plain(live.get('state'))}{summary}")
    for path_saved in saved:
        typer.echo(f"  saved {path_saved}")
    typer.echo(job.get("notice") or "")
    typer.echo("source: server")
