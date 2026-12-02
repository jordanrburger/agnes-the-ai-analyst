"""`agnes artifact channel …` and `agnes artifact watch …` — readers' watches.

A thin 1:1 wrapper over ``app/api/artifact_watches.py``:

- a **channel** is where your notifications go, set up once and reused for
  every artifact you watch — a URL, or one of your agents with a standing
  instruction whose answer reaches you in Agnes, Telegram or Slack;
- a **watch** routes one artifact (an id, share id or reader link) into one
  of your channels. Changes are coalesced per channel for its digest window,
  so five watched artifacts through one agent channel cost one agent run per
  window, not five.

Registered onto ``artifact_app`` at the bottom of ``cli/commands/artifact.py``.
The artifact argument reuses that module's resolver lazily (no import at
module load) so either module can be imported first.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_patch, api_post
from cli.lib import auth_header as auth_header_lib
from cli.lib.user_input import read_user_text

_ME = "/api/me/artifact-watch-channels"


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str) -> str:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp, *, ref: str | None = None) -> None:
    _artifact_mod()._fail(resp, ref=ref)


_ARTIFACT = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_resolve,
    help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
)
_CHANNEL = typer.Argument(..., metavar="CHANNEL", help="Your channel's name or id")


def _events(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [e.strip() for e in raw.split(",") if e.strip()]


# ---------------------------------------------------------------------------
# channels
# ---------------------------------------------------------------------------

channel_app = typer.Typer(help="Manage where changes to the artifacts you watch are delivered.", no_args_is_help=True)


def _channel_line(c: dict) -> str:
    if c.get("target_kind") == "agent":
        target = f"agent {c.get('agent_slug')} → {c.get('deliver_to')}"
    else:
        target = f"url {c.get('url')}"
    digest = "immediately" if not c.get("digest_minutes") else f"every {c.get('digest_minutes')} min"
    state = "" if c.get("active") else " [disabled]"
    last = f" — last: {c.get('last_status')}" if c.get("last_status") else ""
    err = f" ({c.get('last_error')})" if c.get("last_error") else ""
    header = f", auth header {c.get('auth_header_name')} (set)" if c.get("auth_header_set") else ""
    return f"{c.get('name')}{state}: {target}{header}, {digest}, {c.get('watch_count', 0)} watched{last}{err}"


@channel_app.command("list")
def channel_list(as_json: bool = typer.Option(False, "--json")):
    """List your watch channels and where an agent channel can deliver."""
    resp = api_get(_ME)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No watch channels. Create one: agnes artifact channel add NAME --agent SLUG --instruction TEXT")
    for c in rows:
        typer.echo(_channel_line(c))
    surfaces = [k for k, v in (body.get("surfaces") or {}).items() if v]
    typer.echo(f"Agent answers can reach you on: {', '.join(surfaces)}")


@channel_app.command("add")
def channel_add(
    name: str = typer.Argument(..., help="Your label for the channel"),
    url: str | None = typer.Option(None, "--url", help="Deliver a signed POST to this URL"),
    agent: str | None = typer.Option(None, "--agent", help="Run this agent of yours (slug, or a shared agent's id)"),
    instruction: str | None = typer.Option(None, "--instruction", help="What the agent does with each digest"),
    instruction_file: Path | None = typer.Option(None, "--instruction-file", exists=True, dir_okay=False),
    deliver_to: str = typer.Option(
        "agnes", "--deliver-to", help="agnes | telegram | slack | google_chat (agent channels)"
    ),
    digest_minutes: int = typer.Option(15, "--digest-minutes", help="Coalesce changes this long; 0 = immediately"),
    header: str | None = typer.Option(None, "--header", help=auth_header_lib.HEADER_HELP),
    header_stdin: bool = typer.Option(False, "--header-stdin", help=auth_header_lib.HEADER_STDIN_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create a watch channel that posts to a URL or runs an agent.

    Create a channel: --url URL, or --agent SLUG with --instruction/--instruction-file.
    """
    if (url is None) == (agent is None):
        typer.echo("Error: give exactly one of --url or --agent", err=True)
        raise typer.Exit(2)
    if instruction_file is not None:
        instruction = read_user_text(instruction_file)
    body: dict = {"name": name, "digest_minutes": digest_minutes}
    auth_header = auth_header_lib.header_from_options(header, header_stdin)
    if auth_header is not None:
        body["auth_header"] = auth_header
    if url is not None:
        body.update(target_kind="url", url=url)
    else:
        body.update(target_kind="agent", agent=agent, instruction=instruction, deliver_to=deliver_to)
    resp = api_post(_ME, json=body)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"channel {row.get('name')} ({row.get('id')}) — {_channel_line(row)}")
    if row.get("secret"):
        typer.echo(f"secret: {row['secret']}")
        typer.echo("(shown once — it is the signing key: x-agnes-signature = sha256=HMAC-SHA256(secret, raw body))")


@channel_app.command("update")
def channel_update(
    channel: str = _CHANNEL,
    name: str | None = typer.Option(None, "--name"),
    url: str | None = typer.Option(
        None,
        "--url",
        help="URL channels: deliver to this receiver from now on; keeps the channel's id, watches and secret",
    ),
    instruction: str | None = typer.Option(None, "--instruction"),
    instruction_file: Path | None = typer.Option(None, "--instruction-file", exists=True, dir_okay=False),
    deliver_to: str | None = typer.Option(None, "--deliver-to", help="agnes | telegram | slack | google_chat"),
    digest_minutes: int | None = typer.Option(None, "--digest-minutes"),
    active: bool | None = typer.Option(None, "--active/--inactive", help="Switch the channel on or off"),
    header: str | None = typer.Option(None, "--header", help=auth_header_lib.HEADER_HELP),
    header_stdin: bool = typer.Option(False, "--header-stdin", help=auth_header_lib.HEADER_STDIN_HELP),
    clear_header: bool = typer.Option(False, "--clear-header", help="Remove the channel's auth header"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Rename, retune, re-point, or switch a channel on or off.

    Rename, retune or switch a channel on/off (switching on clears its failure streak).
    --url moves a URL channel to a new receiver: every artifact it carries follows, and
    the signing secret stays. A channel with an auth header needs --header, --header-stdin
    or --clear-header with --url, because the header is bound to the URL.
    """
    if instruction_file is not None:
        instruction = read_user_text(instruction_file)
    body: dict = {
        k: v
        for k, v in {
            "name": name,
            "url": url,
            "instruction": instruction,
            "deliver_to": deliver_to,
            "digest_minutes": digest_minutes,
            "active": active,
        }.items()
        if v is not None
    }
    if clear_header and (header is not None or header_stdin):
        typer.echo("Error: --clear-header cannot be combined with --header or --header-stdin", err=True)
        raise typer.Exit(2)
    auth_header = auth_header_lib.header_from_options(header, header_stdin)
    if clear_header:
        body["auth_header"] = None
    elif auth_header is not None:
        body["auth_header"] = auth_header
    resp = api_patch(f"{_ME}/{quote(channel, safe='')}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2, default=str) if as_json else _channel_line(row))


@channel_app.command("remove")
def channel_remove(channel: str = _CHANNEL):
    """Delete a channel and every watch that uses it."""
    resp = api_delete(f"{_ME}/{quote(channel, safe='')}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"channel {channel} removed")


@channel_app.command("test")
def channel_test(channel: str = _CHANNEL, as_json: bool = typer.Option(False, "--json")):
    """Send one test through a channel: a signed delivery, or one run of its agent.

    Send one test: a signed POST (url) or one real run of your agent (agent).
    """
    resp = api_post(f"{_ME}/{quote(channel, safe='')}/test", json={})
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    if not result.get("ok"):
        typer.echo(f"failed — {result.get('error')}", err=True)
        raise typer.Exit(1)
    if result.get("job_id"):
        typer.echo(f"your agent is running (job {result['job_id']}); its answer will reach you like a real one")
    else:
        typer.echo(f"delivered — HTTP {result.get('status_code')} in {result.get('duration_ms', 0)} ms")


# ---------------------------------------------------------------------------
# owner webhooks: send a test to a URL before saving it (registered on
# `agnes artifact webhook` by cli/commands/artifact.py)
# ---------------------------------------------------------------------------


def webhook_test_url(
    artifact_id: str = _ARTIFACT,
    url: str = typer.Argument(..., help="The receiver to try — it need not be a saved webhook yet"),
    header: str | None = typer.Option(None, "--header", help=auth_header_lib.HEADER_HELP),
    header_stdin: bool = typer.Option(False, "--header-stdin", help=auth_header_lib.HEADER_STDIN_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Send one signed test delivery to URL now, before adding it as a webhook."""
    body: dict = {"url": url}
    auth_header = auth_header_lib.header_from_options(header, header_stdin)
    if auth_header is not None:
        body["auth_header"] = auth_header
    resp = api_post(f"/api/artifacts/{artifact_id}/webhooks/test-url", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    took = f"{result.get('duration_ms', 0)} ms"
    if result.get("ok"):
        typer.echo(f"delivered — HTTP {result.get('status_code')} in {took}")
        return
    typer.echo(f"failed — {result.get('error') or 'HTTP ' + str(result.get('status_code'))} ({took})", err=True)
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# watches
# ---------------------------------------------------------------------------

watch_app = typer.Typer(help="Watch artifacts through one of your channels.", no_args_is_help=True)


def _watch_line(wt: dict) -> str:
    title = wt.get("artifact_title") or wt.get("artifact_id")
    last = f" — last: {wt.get('last_status')}" if wt.get("last_status") else ""
    err = f" ({wt.get('last_error')})" if wt.get("last_error") else ""
    return f"[{wt.get('id')}] {title} → {wt.get('channel_name')} on {','.join(wt.get('events') or [])}{last}{err}"


@watch_app.command("add")
def watch_add(
    artifact_id: str = _ARTIFACT,
    channel: str = typer.Option(..., "--channel", help="Your channel's name or id"),
    events: str | None = typer.Option(
        None,
        "--events",
        help="Comma-separated subset of version,comment,read,expiry (default: version); read and expiry only on an artifact you can manage",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Watch an artifact (id, share id or link) through one of your channels."""
    body: dict = {"channel": channel}
    wanted = _events(events)
    if wanted is not None:
        body["events"] = wanted
    resp = api_post(f"/api/artifacts/{artifact_id}/watches", json=body)
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2, default=str) if as_json else f"watching — {_watch_line(row)}")


@watch_app.command("list")
def watch_list(
    artifact_id: str | None = typer.Argument(
        None, metavar="[ARTIFACT]", help="Only this artifact (id, share id or link)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Everything you watch, or your watches on one artifact."""
    if artifact_id is None:
        resp = api_get("/api/me/artifact-watches")
    else:
        # An optional argument cannot carry the resolver callback (it would
        # run on None), so resolve here the same way the callback does.
        artifact_id = _resolve(SimpleNamespace(resilient_parsing=False), artifact_id)  # type: ignore[arg-type]
        resp = api_get(f"/api/artifacts/{artifact_id}/watches")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("Not watching anything. Start: agnes artifact watch add <link> --channel NAME")
    for wt in rows:
        typer.echo(_watch_line(wt))


@watch_app.command("update")
def watch_update(
    artifact_id: str = _ARTIFACT,
    watch_id: str = typer.Argument(...),
    events: str = typer.Option(
        ...,
        "--events",
        help="Comma-separated subset of version,comment,read,expiry; adding read or expiry needs an artifact you can manage",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change which kinds of change one watch delivers.

    Anything already queued for the watch is kept.
    """
    resp = api_patch(f"/api/artifacts/{artifact_id}/watches/{watch_id}", json={"events": _events(events)})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    typer.echo(json.dumps(row, indent=2, default=str) if as_json else f"watching — {_watch_line(row)}")


@watch_app.command("remove")
def watch_remove(artifact_id: str = _ARTIFACT, watch_id: str = typer.Argument(...)):
    """Stop one watch.

    Stop one watch (its id is in `agnes artifact watch list`).
    """
    resp = api_delete(f"/api/artifacts/{artifact_id}/watches/{watch_id}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"watch {watch_id} removed")


__all__ = ["channel_app", "watch_app", "webhook_test_url"]
