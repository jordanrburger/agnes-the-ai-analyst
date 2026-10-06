from __future__ import annotations

import json
import socket
from datetime import UTC, datetime

import typer

telemetry_app = typer.Typer(help="Send your Claude Code and Codex sessions to this Agnes server.", no_args_is_help=True)


@telemetry_app.command("headers")
def headers() -> None:
    """Print the OTLP auth header as JSON (used by Claude Code's otelHeadersHelper)."""
    from cli.config import resolve_server_url
    from cli.lib import telemetry_token

    record = telemetry_token.load()
    if record is None:
        typer.echo("{}")
        typer.echo("No telemetry token stored. Run: agnes telemetry enable", err=True)
        raise typer.Exit(1)
    current = resolve_server_url()
    stored = str(record.get("server") or "").rstrip("/")
    if current is not None and stored != current.rstrip("/"):
        typer.echo("{}")
        typer.echo(
            f"The stored telemetry token belongs to {stored or 'another server'}, not {current}. "
            "Run: agnes telemetry enable",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(json.dumps({"Authorization": f"Bearer {record['token']}"}))


CLIENT_IDS = ("claude-code", "codex")
OK_STATUSES = {"installed", "unchanged", "removed", "absent", "not_installed", "notice"}
DISABLE_DONE = {"removed", "absent", "not_installed"}


def _clients(values: list[str] | None) -> list[str]:
    given = list(dict.fromkeys(values or []))
    unknown = [v for v in given if v not in CLIENT_IDS]
    if unknown:
        typer.echo(f"error: unknown client(s): {', '.join(unknown)} (known: {', '.join(CLIENT_IDS)})", err=True)
        raise typer.Exit(2)
    return given or list(CLIENT_IDS)


def _emit(rows: list[dict], *, as_json: bool, trailer: str | None = None) -> None:
    if as_json:
        typer.echo(json.dumps({"report": [{k: r[k] for k in ("stage", "status", "detail")} for r in rows]}))
        return
    for row in rows:
        typer.echo(f"  {row['stage']:<12} {row['status']:<18} {row['detail']}")
    if trailer:
        typer.echo(trailer)


def _grants() -> dict:
    from cli.config import load_config

    value = load_config().get("telemetry_grant")
    return dict(value) if isinstance(value, dict) else {}


def _fail(message: str, *, as_json: bool, stage: str = "telemetry") -> None:
    if as_json:
        typer.echo(json.dumps({"report": [{"stage": stage, "status": "error", "detail": message}]}))
    else:
        typer.echo(message, err=True)
    raise typer.Exit(1)


def _claude_installed() -> bool:
    from cli.commands.refresh_marketplace import _claude_base_cmd
    from cli.lib.session_paths import user_settings_path

    return _claude_base_cmd() is not None or user_settings_path().parent.exists()


def _mint(server: str, *, as_json: bool) -> dict:
    from cli.client import api_post
    from cli.error_render import render_error

    try:
        resp = api_post("/auth/tokens/telemetry", json={"device": socket.gethostname()[:60]})
    except Exception as exc:  # noqa: BLE001
        _fail(f"Could not reach {server}: {exc}", as_json=as_json)
    if resp.status_code == 501:
        _fail("this server does not support session telemetry", as_json=as_json)
    if resp.status_code != 201:
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        _fail(render_error(resp.status_code, body), as_json=as_json)
    try:
        data = resp.json()
        token, token_id = data["token"], data["id"]
    except (ValueError, KeyError, TypeError):
        _fail("the server's reply to the token request was not understood", as_json=as_json)
    if not token or not token_id:
        _fail("the server's reply to the token request was not understood", as_json=as_json)
    return {
        "token": token,
        "token_id": token_id,
        "name": data.get("name", ""),
        "server": server,
        "minted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


@telemetry_app.command("enable")
def enable(
    client: list[str] | None = typer.Option(None, "--client", help="Only this client (repeatable); default: both."),
    force: bool = typer.Option(False, "--force", help="Overwrite telemetry settings you set yourself."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Send this machine's Claude Code and Codex sessions to the Agnes server."""
    from cli.client import api_get
    from cli.config import get_token, resolve_server_url, save_config
    from cli.error_render import render_error
    from cli.lib import telemetry_setup, telemetry_token

    targets = _clients(client)
    server = resolve_server_url()
    verified = False
    if server and get_token():
        try:
            verified = api_get("/api/catalog/tables").status_code == 200
        except Exception:  # noqa: BLE001
            verified = False
    if not verified:
        _fail(
            render_error(
                401,
                {
                    "detail": {
                        "kind": "auth_failed",
                        "hint": "No working Agnes credentials. Run `agnes auth login` or `agnes init` first.",
                    }
                },
            ),
            as_json=as_json,
            stage="auth",
        )
    server = server.rstrip("/")

    record = telemetry_token.load()
    stored_here = record is not None and str(record.get("server") or "").rstrip("/") == server
    rows: list[dict] = []
    if record is not None and not stored_here:
        old_server = str(record.get("server") or "another server")
        rows.append(
            {
                "stage": "old-token",
                "status": "notice",
                "detail": f"the token '{record.get('name') or 'telemetry'}' on {old_server} was not revoked "
                f"(this login cannot); revoke it there, or run `agnes telemetry disable` against {old_server}",
                "grant": None,
            }
        )
    if not stored_here:
        record = _mint(server, as_json=as_json)
        telemetry_token.save(record)

    grants = _grants()
    if "claude-code" in targets:
        if _claude_installed():
            rows.append(telemetry_setup.apply_claude(server, force=force, previous=grants.get("claude-code")))
        else:
            rows.append(
                {"stage": "claude-code", "status": "not_installed", "detail": "Claude Code not detected", "grant": None}
            )
    if "codex" in targets:
        rows.append(telemetry_setup.apply_codex(server, record["token"], force=force, previous=grants.get("codex")))
    for row in rows:
        if row["grant"] is not None:
            grants[row["stage"]] = row["grant"]
    failed = [r for r in rows if r["status"] not in OK_STATUSES]
    applied = [r for r in rows if r["status"] in ("installed", "unchanged")]
    save_config({"telemetry_grant": grants})
    if not failed and applied:
        save_config({"telemetry_enabled": True})
    trailer = (
        f"Session telemetry enabled — restart Claude Code and Codex. "
        f"Prompts, answers and tool content are sent to {server}."
        if not failed and applied
        else "Session telemetry was not fully enabled. Fix the rows above, then re-run `agnes telemetry enable`."
    )
    _emit(rows, as_json=as_json, trailer=trailer)
    if failed or not applied:
        raise typer.Exit(1)


@telemetry_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report.")):
    """Show what is wired up for session telemetry (never the token)."""
    from cli.config import load_config, resolve_server_url
    from cli.lib import telemetry_setup, telemetry_token
    from cli.lib.telemetry_setup import CLAUDE_ENV

    grants = _grants()
    rows = [telemetry_setup.state_claude(grants.get("claude-code")), telemetry_setup.state_codex(grants.get("codex"))]
    record = telemetry_token.load()
    info = {
        "enabled": bool(load_config().get("telemetry_enabled")),
        "endpoint": f"{(resolve_server_url() or '').rstrip('/')}/api/otlp",
        "token_name": record.get("name") if record else None,
        "token_minted_at": record.get("minted_at") if record else None,
        "token_server": record.get("server") if record else None,
        "content_flags": {k: v for k, v in CLAUDE_ENV.items() if k.startswith("OTEL_LOG_")},
    }
    if as_json:
        typer.echo(json.dumps({"report": [{k: r[k] for k in ("stage", "status", "detail")} for r in rows], **info}))
        return
    typer.echo(f"enabled: {info['enabled']}")
    typer.echo(f"endpoint: {info['endpoint']}")
    typer.echo(f"token: {info['token_name'] or 'none'}" + (f" (minted {info['token_minted_at']})" if record else ""))
    if info["enabled"]:
        typer.echo("content sent: prompts, answers and tool content")
    else:
        typer.echo("telemetry is off: nothing is sent")
    _emit(rows, as_json=False)


@telemetry_app.command("disable")
def disable(
    client: list[str] | None = typer.Option(None, "--client", help="Only this client (repeatable); default: both."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Stop sending sessions, remove what enable wrote and revoke the token."""
    from cli.client import api_delete
    from cli.config import save_config
    from cli.lib import telemetry_setup, telemetry_token

    targets = _clients(client)
    grants = _grants()
    rows: list[dict] = []
    if "claude-code" in targets:
        rows.append(telemetry_setup.remove_claude(grants.get("claude-code")))
    if "codex" in targets:
        rows.append(telemetry_setup.remove_codex(grants.get("codex")))
    for row in rows:
        if row["status"] in DISABLE_DONE:
            grants.pop(row["stage"], None)
    stuck = [r for r in rows if r["status"] not in DISABLE_DONE]
    if stuck:
        save_config({"telemetry_grant": grants})
        rows.append(
            {
                "stage": "flag",
                "status": "skipped",
                "detail": "left enabled — still installed: "
                + ", ".join(r["stage"] for r in stuck)
                + ". Fix, then re-run.",
                "grant": None,
            }
        )
        _emit(rows, as_json=as_json)
        raise typer.Exit(1)
    if grants:
        save_config({"telemetry_grant": grants})
        rows.append(
            {
                "stage": "flag",
                "status": "ok",
                "detail": "still enabled: " + ", ".join(grants),
                "grant": None,
            }
        )
        _emit(rows, as_json=as_json)
        return
    record = telemetry_token.load()
    save_config({"telemetry_enabled": None, "telemetry_grant": None})
    if record is not None:
        try:
            resp = api_delete(f"/auth/tokens/{record['token_id']}")
            revoked = resp.status_code in (200, 204, 404)
            detail = "" if revoked else f"HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001
            revoked, detail = False, str(exc)
        if not revoked:
            rows.append(
                {
                    "stage": "token",
                    "status": "error",
                    "detail": f"could not revoke the token ({detail}); it is still valid on the server and stays "
                    "stored — re-run `agnes telemetry disable` to retry",
                    "grant": None,
                }
            )
            _emit(rows, as_json=as_json)
            raise typer.Exit(1)
        rows.append({"stage": "token", "status": "revoked", "detail": "", "grant": None})
        telemetry_token.clear()
    rows.append({"stage": "flag", "status": "ok", "detail": "telemetry_enabled cleared", "grant": None})
    _emit(rows, as_json=as_json)
