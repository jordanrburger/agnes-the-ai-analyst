from __future__ import annotations

import json
import socket
from datetime import UTC, datetime
from pathlib import Path

import typer

telemetry_app = typer.Typer(help="Send your Claude Code and Codex sessions to this Agnes server.", no_args_is_help=True)


def _refuse_headers(hint: str) -> None:
    typer.echo("{}")
    typer.echo(hint, err=True)
    raise typer.Exit(1)


@telemetry_app.command("headers")
def headers() -> None:
    """Print the OTLP auth header as JSON (used by Claude Code's otelHeadersHelper)."""
    from cli.config import resolve_server_url
    from cli.lib import telemetry_token

    record = telemetry_token.load()
    if record is None:
        _refuse_headers("No telemetry token stored. Run: agnes telemetry enable")
    current = resolve_server_url()
    if current is None:
        _refuse_headers("No Agnes server is configured, so no telemetry token is sent. Run: agnes auth login")
    stored = str(record.get("server") or "").rstrip("/")
    if stored != current.rstrip("/"):
        _refuse_headers(
            f"The stored telemetry token belongs to {stored or 'another server'}, not {current}. "
            "Run: agnes telemetry enable --replace"
        )
    typer.echo(json.dumps({"Authorization": f"Bearer {record['token']}"}))


CLIENT_IDS = ("claude-code", "codex")
OK_STATUSES = {"installed", "unchanged", "removed", "absent", "not_installed", "notice", "skipped"}
DISABLE_DONE = {"removed", "absent", "not_installed", "skipped"}
CODEX_PROFILE_DETAIL = "Codex follows only the default agnes profile"
CODEX_OPT_IN_DETAIL = (
    "opt-in mode: Codex has no per-folder switch, so its sessions are not sent; "
    "`agnes telemetry enable --mode always` sends every Codex and Claude Code session"
)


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


class TelemetryFailure(typer.Exit):
    def __init__(self, message: str, stage: str) -> None:
        super().__init__(1)
        self.message = message
        self.stage = stage


def _fail(message: str, *, as_json: bool | None, stage: str = "telemetry") -> None:
    if as_json:
        typer.echo(json.dumps({"report": [{"stage": stage, "status": "error", "detail": message}]}))
    elif as_json is not None:
        typer.echo(message, err=True)
    raise TelemetryFailure(message, stage)


def _device_name() -> str:
    raw = "".join(c for c in socket.gethostname() if " " <= c <= "~")
    return raw.strip()[:60].strip() or "device"


def _codex_skipped_row() -> dict:
    return {"stage": "codex", "status": "skipped", "detail": CODEX_PROFILE_DETAIL, "grant": None}


def _claude_installed() -> bool:
    from cli.commands.refresh_marketplace import _claude_base_cmd
    from cli.lib.session_paths import user_settings_path

    return _claude_base_cmd() is not None or user_settings_path().parent.exists()


def _mint(server: str, *, as_json: bool | None) -> dict:
    from cli.client import api_post
    from cli.error_render import render_error

    try:
        resp = api_post("/auth/tokens/telemetry", json={"device": _device_name()})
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


def _is_this_machine(host: str) -> bool:
    import ipaddress

    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _plain_http_off_host(server: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(server)
    return parts.scheme == "http" and not _is_this_machine((parts.hostname or "").lower())


def _probe_token(server: str, token: str, *, as_json: bool | None) -> int | None:
    import httpx

    from cli.client import _USER_AGENT
    from cli.server_moved import is_redirect, moved_server_message

    try:
        with httpx.Client(
            base_url=server,
            headers={"User-Agent": _USER_AGENT, "Authorization": f"Bearer {token}"},
            timeout=5.0,
        ) as client:
            resp = client.post("/api/otlp/v1/logs", content=b"", headers={"Content-Type": "application/x-protobuf"})
    except httpx.HTTPError:
        return None
    if is_redirect(resp.status_code):
        _fail(
            moved_server_message(resp.status_code, resp.headers.get("location", ""), server),
            as_json=as_json,
            stage="server",
        )
    return resp.status_code


MODES = ("always", "opt-in")
REQUIRED_REFUSAL = "your group must send session telemetry, so it is sent from every folder and cannot be switched"
UNKNOWN_POLICY_REFUSAL = (
    "could not check with the server whether your group must send session telemetry, so {change}; "
    "try again when the server answers"
)


def _apply_mode(mode: str | None, *, as_json: bool | None) -> None:
    from cli.config import load_config, save_config
    from cli.lib.server_features import TELEMETRY_OPT_IN, refresh_server_features
    from cli.lib.telemetry_policy import required_by_server

    if mode is not None and mode not in MODES:
        _fail(f"unknown mode '{mode}' (known: {', '.join(MODES)})", as_json=as_json, stage="mode")
    if TELEMETRY_OPT_IN not in refresh_server_features():
        if mode == "opt-in":
            _fail(
                "this server does not let you choose where telemetry is sent; ask an admin to turn on the "
                "telemetry_opt_in switch",
                as_json=as_json,
                stage="mode",
            )
        if mode is not None:
            save_config({"telemetry_mode": mode})
        return
    required = required_by_server()
    if required is not False:
        if mode == "opt-in":
            _fail(
                REQUIRED_REFUSAL if required else UNKNOWN_POLICY_REFUSAL.format(change="--mode opt-in was not set"),
                as_json=as_json,
                stage="mode",
            )
        if required is None and mode is None and load_config().get("telemetry_mode") == "opt-in":
            return
        save_config({"telemetry_mode": "required"})
        return
    if mode is not None:
        save_config({"telemetry_mode": mode})
    elif load_config().get("telemetry_mode") == "required":
        save_config({"telemetry_mode": "always"})


def enable_telemetry(
    targets: list[str], *, force: bool, replace: bool, as_json: bool | None, mode: str | None = None
) -> tuple[list[dict], str, bool]:
    from cli.client import api_get
    from cli.config import get_token, resolve_server_url, save_config
    from cli.error_render import render_error
    from cli.lib import telemetry_setup, telemetry_token
    from cli.profile import is_default

    server = resolve_server_url()
    if server and _plain_http_off_host(server.rstrip("/")):
        _fail(
            f"{server.rstrip('/')} is not HTTPS. A telemetry token never expires, so it is only sent over HTTPS "
            "(or to this machine). Point agnes at the server's https:// address and run enable again.",
            as_json=as_json,
            stage="server",
        )
    _apply_mode(mode, as_json=as_json)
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
    previous_token = None
    if record is not None and not stored_here:
        old_server = str(record.get("server") or "another server")
        if not replace:
            _fail(
                f"A telemetry token for {old_server} is stored on this machine. Sign in to {old_server} and run "
                f"`agnes telemetry disable` to revoke it, or rerun with --replace to abandon that token.",
                as_json=as_json,
            )
        previous_token = record["token"]
        rows.append(
            {
                "stage": "old-token",
                "status": "notice",
                "detail": f"the token '{record.get('name') or 'telemetry'}' stays valid on {old_server} "
                "until it is revoked there",
                "grant": None,
            }
        )
    claude_ready = "claude-code" in targets and _claude_installed()
    codex_default = "codex" in targets and is_default()
    codex_ready = codex_default and telemetry_setup.codex_installed()
    has_target = claude_ready or codex_ready
    if stored_here:
        probe = _probe_token(server, record["token"], as_json=as_json)
        if probe == 401 and has_target:
            previous_token = record["token"]
            rows.append(
                {
                    "stage": "old-token",
                    "status": "notice",
                    "detail": f"the stored token '{record.get('name') or 'telemetry'}' was revoked; minting a new one",
                    "grant": None,
                }
            )
            record = _mint(server, as_json=as_json)
            telemetry_token.save(record)
        elif probe != 200:
            reason = "could not be reached" if probe is None else f"answered HTTP {probe}"
            rows.append(
                {
                    "stage": "token-check",
                    "status": "notice",
                    "detail": f"{server} {reason}, so the stored token was not verified and is kept",
                    "grant": None,
                }
            )
    elif has_target:
        record = _mint(server, as_json=as_json)
        telemetry_token.save(record)

    grants = _grants()
    if "claude-code" in targets:
        if claude_ready:
            rows.append(telemetry_setup.install_claude(server, force=force, previous=grants.get("claude-code")))
        else:
            rows.append(
                {"stage": "claude-code", "status": "not_installed", "detail": "Claude Code not detected", "grant": None}
            )
        rows.extend(_install_rows(server))
    elif isinstance(grants.get("claude-code"), dict) and telemetry_token.headers_path().exists():
        if telemetry_token.helper_path().exists():
            telemetry_token.write_script()
        withheld = telemetry_setup.publish_claude_header(server)
        if withheld:
            rows.append(
                {
                    "stage": "claude-code",
                    "status": "notice",
                    "detail": f"{withheld}; its header file was removed, so Claude Code sends no telemetry "
                    "until that is fixed and `agnes telemetry enable --client claude-code` runs",
                    "grant": None,
                }
            )
    if telemetry_token.switch_mode() == telemetry_token.MODE_OPT_IN:
        if isinstance(grants.get("codex"), dict) and is_default():
            removed = telemetry_setup.remove_codex(grants["codex"], record["token"] if record else None)
            if removed["status"] in DISABLE_DONE:
                grants.pop("codex", None)
            rows.append({**removed, "detail": CODEX_OPT_IN_DETAIL})
        elif "codex" in targets:
            rows.append({"stage": "codex", "status": "skipped", "detail": CODEX_OPT_IN_DETAIL, "grant": None})
    elif "codex" in targets:
        if codex_ready:
            rows.append(
                telemetry_setup.apply_codex(
                    server, record["token"], force=force, previous=grants.get("codex"), previous_token=previous_token
                )
            )
        elif codex_default:
            rows.append(telemetry_setup.state_codex(None))
        else:
            rows.append(_codex_skipped_row())
    for row in rows:
        if row["grant"] is not None:
            grants[row["stage"]] = row["grant"]
    failed = [r for r in rows if r["status"] not in OK_STATUSES]
    applied = [r for r in rows if r["status"] in ("installed", "unchanged") and r["grant"] is not None]
    save_config({"telemetry_grant": grants})
    if applied:
        save_config({"telemetry_enabled": True})
    if applied and not failed and telemetry_token.switch_mode() == telemetry_token.MODE_OPT_IN:
        trailer = (
            "Session telemetry is set up but sends nothing yet. Run `agnes telemetry on` in each folder whose "
            f"sessions should go to {server}, or `agnes telemetry on --everywhere`, then restart Claude Code."
        )
    elif applied and not failed:
        trailer = (
            f"Session telemetry enabled — restart Claude Code and Codex. "
            f"Prompts, answers and tool content are sent to {server}."
        )
    elif applied:
        trailer = (
            f"Session telemetry is on for {', '.join(r['stage'] for r in applied)}; "
            "it is not set up for the rest. Fix the rows above, then re-run `agnes telemetry enable`."
        )
    else:
        trailer = "Session telemetry was not enabled. Fix the rows above, then re-run `agnes telemetry enable`."
    return rows, trailer, not failed and bool(applied)


def _install_rows(server: str) -> list[dict]:
    from cli.lib.windows_install import install_problem

    problem = install_problem(server)
    return [{"stage": "cli-install", "status": "notice", "detail": problem, "grant": None}] if problem else []


@telemetry_app.command("enable")
def enable(
    client: list[str] | None = typer.Option(None, "--client", help="Only this client (repeatable); default: both."),
    force: bool = typer.Option(False, "--force", help="Overwrite telemetry settings you set yourself."),
    replace: bool = typer.Option(
        False, "--replace", help="Abandon a telemetry token stored for another server and mint a new one."
    ),
    mode: str | None = typer.Option(
        None,
        "--mode",
        help="always: send every session (the default). opt-in: send only where `agnes telemetry on` turned it on.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Send this machine's Claude Code and Codex sessions to the Agnes server."""
    targets = _clients(client)
    rows, trailer, ok = enable_telemetry(targets, force=force, replace=replace, as_json=as_json, mode=mode)
    _emit(rows, as_json=as_json, trailer=trailer)
    if not ok:
        raise typer.Exit(1)


def _switch(value: str, *, everywhere: bool, as_json: bool) -> None:
    from cli.lib import telemetry_switch
    from cli.lib.server_features import TELEMETRY_OPT_IN, refresh_server_features
    from cli.lib.telemetry_token import SWITCH_VARIABLE

    if TELEMETRY_OPT_IN not in refresh_server_features():
        _fail(
            "this server does not let you switch session telemetry per folder; ask an admin to turn on the "
            "telemetry_opt_in switch",
            as_json=as_json,
            stage="switch",
        )
    from cli.config import save_config
    from cli.lib import telemetry_token
    from cli.lib.telemetry_policy import required_by_server

    required = required_by_server()
    stored = telemetry_token.switch_mode()
    if required is True:
        if stored != telemetry_token.MODE_REQUIRED:
            save_config({"telemetry_mode": telemetry_token.MODE_REQUIRED})
            if telemetry_token.helper_path().exists():
                telemetry_token.write_script()
        _fail(REQUIRED_REFUSAL, as_json=as_json, stage="switch")
    if required is None and (value == "off" or stored == telemetry_token.MODE_REQUIRED):
        _fail(UNKNOWN_POLICY_REFUSAL.format(change="nothing was changed"), as_json=as_json, stage="switch")
    if stored == telemetry_token.MODE_REQUIRED:
        save_config({"telemetry_mode": telemetry_token.MODE_ALWAYS})
        if telemetry_token.helper_path().exists():
            telemetry_token.write_script()
    path = telemetry_switch.user_settings_file() if everywhere else telemetry_switch.folder_settings_path(Path.cwd())
    status = telemetry_switch.write_value(path, value)
    if status == "skipped_malformed":
        _fail(f"{path} is not a JSON object with an env object; left untouched", as_json=as_json, stage="switch")
    scope = (
        "every Claude Code session on this machine" if everywhere else f"Claude Code sessions started in {Path.cwd()}"
    )
    detail = f"{SWITCH_VARIABLE}={value} in {path}: {scope}"
    rows = [{"stage": "claude-code", "status": status, "detail": detail, "grant": None}]
    trailer = "Restart Claude Code: a session reads this when it starts."
    if not everywhere:
        trailer += " A setting in this folder wins over `--everywhere`."
    _emit(rows, as_json=as_json, trailer=trailer)


@telemetry_app.command("on")
def switch_on(
    everywhere: bool = typer.Option(False, "--everywhere", help="Every session on this machine, not only this folder."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Send the Claude Code sessions started in this folder to the Agnes server.

    Writes AGNES_TELEMETRY=on into this folder's .claude/settings.local.json, or with --everywhere into your
    Claude Code user settings. Needs `agnes telemetry enable` first; the server must have the telemetry_opt_in
    switch on.
    """
    _switch("on", everywhere=everywhere, as_json=as_json)


@telemetry_app.command("off")
def switch_off(
    everywhere: bool = typer.Option(False, "--everywhere", help="Every session on this machine, not only this folder."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Keep the Claude Code sessions started in this folder from being sent.

    Writes AGNES_TELEMETRY=off into this folder's .claude/settings.local.json, or with --everywhere into your
    Claude Code user settings. The token and the rest of the setup stay; `agnes telemetry disable` removes them.
    """
    _switch("off", everywhere=everywhere, as_json=as_json)


def _reception() -> dict | None:
    from cli.client import api_get
    from cli.config import get_token

    if not get_token():
        return None
    try:
        resp = api_get("/api/me/telemetry", timeout=5.0)
        if resp.status_code != 200:
            return None
        body = resp.json()
    except Exception:  # noqa: BLE001
        return None
    return body if isinstance(body, dict) else None


def _export_policy() -> dict | None:
    from cli.config import get_workspace_root
    from cli.lib.content_export import describe, governing_workspace, read_policy, withholds_content
    from cli.lib.hooks import workspace_has_content_policy_hook
    from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT, cached_server_features
    from cli.lib.telemetry_private import pending_private

    if TELEMETRY_HONOURS_CONTENT_EXPORT not in cached_server_features():
        return None
    workspace = governing_workspace(Path.cwd())
    if workspace is None:
        return {"workspace": None, "covers": "this-workspace-only", "marks_sessions_private": False}
    policy = read_policy(workspace)
    anchor = get_workspace_root()
    return {
        "workspace": str(workspace),
        "covers": "this-workspace-only",
        "enabled": policy.enabled,
        "source": policy.source,
        "description": describe(policy),
        "marks_sessions_private": withholds_content(policy),
        "hook_installed": workspace_has_content_policy_hook(workspace),
        "unconfirmed_private": len(pending_private(Path(anchor) if anchor else workspace)),
    }


def _export_policy_lines(policy: dict) -> list[str]:
    if policy["workspace"] is None:
        return [
            "session content export: no workspace here, so no export policy applies and sessions started in this "
            "folder send their content. A policy covers only the workspace it is in."
        ]
    lines = [policy["description"]]
    if policy["marks_sessions_private"]:
        lines.append(
            "  Sessions started in this workspace are marked private as they start: the server keeps their usage "
            "without their content. Content sent in the seconds before the mark is erased by it, not prevented."
        )
        lines.append(
            "  Claude Code applies this only to a session started in the workspace folder itself, not in a subfolder. "
            "Codex applies it once you have trusted the Agnes hooks."
        )
        if not policy["hook_installed"]:
            lines.append(
                "  warning: the Claude Code hook that applies this is not installed yet, so Claude Code sessions here "
                "still keep their content: run `agnes update`, then start a new session."
            )
    lines.append(
        f"  This policy covers only this workspace ({policy['workspace']}). Sessions in other folders are unaffected."
    )
    if policy["unconfirmed_private"]:
        lines.append(
            f"  warning: the server has not confirmed {policy['unconfirmed_private']} private session(s) yet, so their "
            "content stays there until `agnes push` or `agnes update` gets through."
        )
    return lines


@telemetry_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report.")):
    """Show what is wired up for session telemetry (never the token)."""
    from cli.config import load_config, resolve_server_url
    from cli.lib import telemetry_setup, telemetry_token
    from cli.lib.telemetry_setup import CLAUDE_ENV

    grants = _grants()
    record = telemetry_token.load()
    rows = [
        telemetry_setup.state_claude(grants.get("claude-code")),
        telemetry_setup.state_codex(grants.get("codex"), record["token"] if record else None),
        *_install_rows(resolve_server_url() or ""),
    ]
    from cli.lib.telemetry_policy import required_by_server

    info = {
        "enabled": bool(load_config().get("telemetry_enabled")),
        "required_by_server": required_by_server(),
        "endpoint": f"{(resolve_server_url() or '').rstrip('/')}/api/otlp",
        "token_name": record.get("name") if record else None,
        "token_minted_at": record.get("minted_at") if record else None,
        "token_server": record.get("server") if record else None,
        "content_flags": {k: v for k, v in CLAUDE_ENV.items() if k.startswith("OTEL_LOG_")},
    }
    from cli.lib import telemetry_switch

    mode = telemetry_token.switch_mode()
    if mode is not None:
        here, source = telemetry_switch.effective_for(Path.cwd())
        if not info["enabled"] or record is None:
            sends_here = False
        elif mode == telemetry_token.MODE_REQUIRED:
            sends_here = True
        elif mode == telemetry_token.MODE_OPT_IN:
            sends_here = here == "on"
        else:
            sends_here = here != "off"
        info["mode"] = mode
        info["this_folder"] = {"switch": here, "set_in": source or None, "sends": sends_here}
    export_policy = _export_policy()
    if export_policy is not None:
        info["content_export"] = export_policy
    reception = _reception()
    if reception is not None:
        info["last_received_at"] = reception.get("last_received_at")
        info["quiet"] = bool(reception.get("quiet"))
        info["quiet_after_hours"] = reception.get("quiet_after_hours")
    if as_json:
        typer.echo(json.dumps({"report": [{k: r[k] for k in ("stage", "status", "detail")} for r in rows], **info}))
        return
    typer.echo(f"enabled: {info['enabled']}")
    if info["required_by_server"] is not None:
        typer.echo(f"required by server: {'yes' if info['required_by_server'] else 'no'}")
    if "mode" in info:
        folder = info["this_folder"]
        where = f" ({folder['switch']} in {folder['set_in']})" if folder["set_in"] else ""
        if info["mode"] == "required":
            where = ", because your group must send session telemetry"
        typer.echo(
            f"mode: {info['mode']} — sessions started in this folder are "
            f"{'sent' if folder['sends'] else 'not sent'}{where}"
        )
    typer.echo(f"endpoint: {info['endpoint']}")
    typer.echo(f"token: {info['token_name'] or 'none'}" + (f" (minted {info['token_minted_at']})" if record else ""))
    if reception is not None:
        typer.echo(f"last received: {info['last_received_at'] or 'none in the retained sessions'}")
        if info["quiet"]:
            typer.echo(
                f"warning: no session telemetry from you reached the server in the last {info['quiet_after_hours']} "
                "hours, although sessions of yours that ran in that time were uploaded, so Claude Code or Codex telemetry is "
                "not getting through: run `agnes telemetry headers`, which must print an Authorization header, "
                "then `agnes telemetry enable`, and restart Claude Code and Codex."
            )
    if info["enabled"]:
        erased = export_policy is not None and export_policy["marks_sessions_private"]
        typer.echo(
            "content sent: prompts, answers and tool content"
            + (", which the server erases for sessions marked private in this workspace" if erased else "")
        )
    else:
        typer.echo("telemetry is off")
    if export_policy is not None:
        for line in _export_policy_lines(export_policy):
            typer.echo(line)
    _emit(rows, as_json=False)


@telemetry_app.command("disable")
def disable(
    client: list[str] | None = typer.Option(None, "--client", help="Only this client (repeatable); default: both."),
    as_json: bool = typer.Option(False, "--json", help="Emit a single JSON report."),
):
    """Stop sending sessions, remove what enable wrote and revoke the token."""
    from cli.client import api_delete
    from cli.config import resolve_server_url, save_config
    from cli.lib import telemetry_setup, telemetry_token
    from cli.profile import is_default

    targets = _clients(client)
    grants = _grants()
    record = telemetry_token.load()
    rows: list[dict] = []
    if "claude-code" in targets:
        claude_row = telemetry_setup.remove_claude(grants.get("claude-code"))
        if claude_row["status"] in DISABLE_DONE:
            telemetry_token.clear_helper()
        rows.append(claude_row)
    if "codex" in targets:
        if is_default():
            rows.append(telemetry_setup.remove_codex(grants.get("codex"), record["token"] if record else None))
        else:
            rows.append(_codex_skipped_row())
    for row in rows:
        if row["status"] in DISABLE_DONE and row["status"] != "skipped":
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
    save_config({"telemetry_enabled": None, "telemetry_grant": None})
    if record is not None:
        current = (resolve_server_url() or "").rstrip("/")
        stored = str(record.get("server") or "").rstrip("/")
        if stored != current:
            rows.append(
                {
                    "stage": "token",
                    "status": "error",
                    "detail": f"the token '{record.get('name') or 'telemetry'}' belongs to {stored or 'another server'}"
                    f", not {current or 'the current login'}, so it was not revoked and stays valid there. "
                    f"Sign in to {stored or 'that server'} and run `agnes telemetry disable` again; the "
                    "stored record is kept",
                    "grant": None,
                }
            )
            _emit(rows, as_json=as_json)
            raise typer.Exit(1)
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
