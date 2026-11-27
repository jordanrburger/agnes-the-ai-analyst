"""``agnes doctor`` — collect a redacted support bundle into one file.

The support loop's first artifact: "run one command, attach one file". The
bundle has two origin-labeled sections:

- **Client** — always present, works fully offline: CLI version, server URL,
  auth verdict (never the token), workspace/pull state, the local-delivery
  comparison from ``agnes diagnose``, and the tail of the client-side
  transport error log.
- **Server** — ``GET /api/admin/doctor/support`` (admin-only). When the
  caller is not an admin or the server is unreachable, the section is
  replaced by an explicit one-line reason — a partial bundle must say it is
  partial (command-UX standard), and the moments a doctor is needed most are
  exactly the moments the server half is missing.

The rendered text is scrubbed before it leaves the process: the configured
token's literal value plus ``Bearer``/``Authorization``/``token=`` patterns
(the error-log tail may quote request headers).

Sibling: ``agnes admin doctor --new-instance`` is the *deployment gate*
(active pass/fail checks, admin-only); this command is the *support
snapshot* (state collection, degrades gracefully for any user).
Design: docs/superpowers/specs/2026-08-23-support-bundle-doctor-design.md.
"""

import json
import platform
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import typer

from cli.client import RedirectHardStop, _log_file, api_get
from cli.config import _config_dir, get_server_url, get_token, load_config

doctor_app = typer.Typer(help="Collect a redacted support bundle (one attachable file)")

_ERROR_LOG_ENTRIES = 5
_ERROR_LOG_ENTRY_LINES = 30
_ATTACHED_ERRORS_BYTES = 12_000
_ERROR_LOG_HEADER = re.compile(r"=== (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) (.*) ===")
_CLIENT_STATUS_DEADLINE_S = 90.0

_SCRUB_REPLACEMENT = "<redacted>"
# Ordered: literal token replacement happens first (strongest guarantee),
# then pattern scrubs for credential shapes the collected text may quote.
# Every pattern is linear-time — negated character classes with no nested
# quantifiers — because the error-log tail and a connector's own error
# strings are arbitrary untrusted text (see the security playbook's ReDoS
# rule).
_SCRUB_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[^\s\"']+"),
    re.compile(r"(?i)(authorization[\"']?\s*[:=]\s*)[^\s\"']+"),
    re.compile(r"(?i)\b(token|api[_-]?key|secret|password)=([^&\s\"']+)"),
    # Credentials in URL userinfo — `scheme://user:password@host`. The
    # sneakiest path out: an upstream connector failure quotes its own
    # connection URL into `sync_state.error`, which the server hands over
    # verbatim, and no header/query-param shape matches it. Keeps the
    # scheme, user and host (the diagnostic content), drops the password.
    re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^:@/\s\"']+):[^@/\s\"']+@"),
)


def _scrub(text: str, literals: tuple[str, ...]) -> str:
    for lit in literals:
        # Length guard so a degenerate short token can't turn the scrub into
        # a text shredder (replacing e.g. every "1234" in the bundle).
        if lit and len(lit) >= 8:
            text = text.replace(lit, _SCRUB_REPLACEMENT)
    text = _SCRUB_PATTERNS[0].sub(rf"\g<1>{_SCRUB_REPLACEMENT}", text)
    text = _SCRUB_PATTERNS[1].sub(rf"\g<1>{_SCRUB_REPLACEMENT}", text)
    text = _SCRUB_PATTERNS[2].sub(rf"\g<1>={_SCRUB_REPLACEMENT}", text)
    text = _SCRUB_PATTERNS[3].sub(rf"\g<1>:{_SCRUB_REPLACEMENT}@", text)
    return text


def _scrub_value(value, literals: tuple[str, ...]):
    if isinstance(value, str):
        return _scrub(value, literals)
    if isinstance(value, dict):
        return {key: _scrub_value(item, literals) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub_value(item, literals) for item in value]
    return value


def scrub_literals() -> tuple[str, ...]:
    from cli.lib import telemetry_token

    stored_telemetry = telemetry_token.load()
    return tuple(t for t in (get_token(), stored_telemetry["token"] if stored_telemetry else None) if t)


def attachable_client_section() -> dict:
    section = _scrub_value(_build_bundle()["client"], scrub_literals())
    errors = section.get("recent_errors")
    if errors:
        kept: list[dict] = []
        for entry in reversed(errors["entries"]):
            if kept and len(json.dumps([entry, *kept])) > _ATTACHED_ERRORS_BYTES:
                break
            kept.insert(0, entry)
        section["recent_errors"] = {**errors, "entries": kept}
    return section


def _human_bytes(n) -> str:
    if not isinstance(n, (int, float)):
        return "?"
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TiB"


def probe_auth() -> dict:
    info: dict = {}
    try:
        resp = api_get("/api/health/detailed")
        if resp.status_code == 200:
            info["verified"] = True
            info["caller_role"] = (resp.json() or {}).get("caller_role")
        elif resp.status_code == 401:
            info["verified"] = False
            info["detail"] = "server rejected the token (401) — run `agnes auth login`"
        else:
            info["verified"] = None
            info["detail"] = f"auth probe returned HTTP {resp.status_code}"
    except RedirectHardStop as e:
        info["verified"] = None
        info["detail"] = f"server relocated: {e.user_message}"
    except Exception as e:
        info["verified"] = None
        info["detail"] = f"server unreachable: {e}"
    return info


def _collect_auth() -> dict:
    token = get_token()
    if not token:
        # Detail carries the next step only — the renderer supplies the
        # "not logged in" label, and repeating it read as a stutter.
        return {"token_present": False, "detail": "run `agnes auth login`"}

    info: dict = {"token_present": True}
    try:
        import jwt

        payload = jwt.decode(token, options={"verify_signature": False})
        info["email"] = payload.get("email")
    except Exception:
        # Opaque PAT — fall back to the email recorded next to it.
        try:
            data = json.loads((_config_dir() / "token.json").read_text(encoding="utf-8"))
            info["email"] = data.get("email")
        except Exception:
            info["email"] = None
    try:
        from cli.token_status import format_status_line

        info["token_status"] = format_status_line(token)
    except Exception:
        pass

    info.update(probe_auth())
    return info


def _collect_workspace() -> dict:
    from cli.config import get_sync_state, get_workspace_root
    from cli.lib.local_tables import count_local_tables
    from cli.lib.upload_plan import SessionPlan, pending_sessions
    from cli.lib.workspace_resolve import resolve_data_workspace

    root = resolve_data_workspace()
    if root is None or not root.exists():
        return {"path": None, "detail": "`agnes init` never ran on this machine"}

    out: dict = {"path": str(root)}
    out["initialized"] = (root / ".claude" / "init-complete").exists()
    try:
        queryable, unregistered = count_local_tables(root)
        out["tables_queryable"] = queryable
        out["tables_downloaded_no_view"] = unregistered
    except Exception as e:
        out["tables_detail"] = f"count failed: {e}"
    try:
        state = get_sync_state(root)
        out["last_pull"] = state.get("last_sync")
        out["pulled_tables"] = len(state.get("tables", {}) or {})
    except Exception as e:
        out["last_pull_detail"] = f"sync state unreadable: {e}"
    try:
        ws_root = get_workspace_root()
        pending = pending_sessions(Path(ws_root)) if ws_root else SessionPlan()
        out["sessions_pending_upload"] = len(pending.to_upload)
        out["sessions_skipped"] = pending.skipped()
    except Exception as e:
        out["sessions_pending_detail"] = f"count failed: {e}"
    return out


def _collect_local_delivery() -> dict:
    # The manifest-vs-disk comparison `agnes diagnose` runs — reused, not
    # re-derived (one diagnostics vocabulary).
    from cli.commands.diagnose import _local_delivery_check

    return _local_delivery_check()


def _strip_blank_edges(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _parse_error_log(text: str) -> list[dict]:
    entries: list[dict] = [{"time": None, "context": None, "lines": []}]
    for line in text.splitlines():
        header = _ERROR_LOG_HEADER.fullmatch(line)
        if header:
            entries.append({"time": header[1], "context": header[2], "lines": []})
        else:
            entries[-1]["lines"].append(line)
    entries = [{**entry, "lines": _strip_blank_edges(entry["lines"])} for entry in entries]
    return entries if entries[0]["lines"] else entries[1:]


def _collect_recent_errors() -> dict | None:
    try:
        entries = _parse_error_log(_log_file().read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    if not entries:
        return None
    kept = [
        {
            **entry,
            "lines": entry["lines"][-_ERROR_LOG_ENTRY_LINES:],
            "lines_dropped": max(0, len(entry["lines"]) - _ERROR_LOG_ENTRY_LINES),
        }
        for entry in entries[-_ERROR_LOG_ENTRIES:]
    ]
    return {"entries_total": len(entries), "entries": kept}


def _render_recent_errors(errors: dict) -> list[str]:
    entries = errors["entries"]
    longest_run = max((len(run) for e in entries for line in e["lines"] for run in re.findall(r"`+", line)), default=0)
    fence = "`" * max(3, longest_run + 1)
    lines = [
        "",
        "### Errors from earlier commands (last-error.log)",
        "",
        f"Logged by earlier agnes commands, not by this doctor run: the last {len(entries)} "
        f"of {errors['entries_total']} entries, oldest first.",
        "",
        f"{fence}text",
    ]
    for i, entry in enumerate(entries):
        if i:
            lines.append("")
        if entry["time"] is None:
            lines.append("--- lines before the first dated entry (no time or request recorded) ---")
        else:
            lines.append(f"=== {entry['time']} {entry['context']} ===")
        if entry["lines_dropped"]:
            lines.append(f"[... {entry['lines_dropped']} lines dropped ...]")
        lines += entry["lines"]
    lines.append(fence)
    return lines


def _recent_error_note(errors: dict | None) -> str | None:
    if not errors:
        return None
    last = errors["entries"][-1]
    if last["time"] is None:
        return None
    try:
        when = datetime.fromisoformat(last["time"])
    except ValueError:
        return None
    if datetime.now(UTC) - when > timedelta(hours=24):
        return None
    return f"  Last error from an earlier command: {last['time']} {last['context']} (in the bundle)"


def _fetch_server_section() -> dict:
    """The admin support snapshot — or an explicit reason why not."""
    try:
        resp = api_get("/api/admin/doctor/support", timeout=60.0)
    except RedirectHardStop as e:
        return {"unavailable": f"server relocated: {e.user_message}"}
    except BaseException as e:  # noqa: BLE001 — a doctor must not die mid-report
        return {"unavailable": f"server unreachable: {e}"}
    if resp.status_code == 200:
        return resp.json()
    if resp.status_code in (401, 403):
        return {
            "unavailable": (
                "requires admin — ask an instance admin to run `agnes doctor` and attach their bundle's server section"
            )
        }
    return {"unavailable": f"server returned HTTP {resp.status_code}"}


def _client_row(cid: str, capability: str, state: str, detail: str) -> dict:
    return {"client": cid, "capability": capability, "state": state, "detail": detail, "hint": ""}


def _status_global_within_deadline(ids: list[str]) -> dict[str, list | Exception]:
    from cli import clients as client_registry

    outcomes: dict[str, list | Exception] = {}

    def run(cid: str) -> None:
        try:
            outcomes[cid] = client_registry.get(cid).status_global()
        except Exception as exc:  # noqa: BLE001
            outcomes[cid] = exc

    workers = [threading.Thread(target=run, args=(cid,), daemon=True) for cid in ids]
    for worker in workers:
        worker.start()
    deadline = time.monotonic() + _CLIENT_STATUS_DEADLINE_S
    for worker in workers:
        worker.join(max(0.0, deadline - time.monotonic()))
    return dict(outcomes)


def _collect_clients() -> list[dict]:
    from cli import clients as client_registry

    rows: list[dict] = []
    try:
        enabled = client_registry.enabled_clients()
        global_scope = bool(load_config().get("global_scope"))
    except Exception:  # noqa: BLE001 — diagnostics must not abort
        return rows
    ids = [c for c in enabled if global_scope or c != "claude-code"]
    outcomes = _status_global_within_deadline(ids)
    for cid in enabled:
        outcome = outcomes.get(cid)
        if cid not in ids:
            rows.append(_client_row(cid, "global", "disabled", "global_scope not enabled"))
        elif outcome is None:
            rows.append(
                _client_row(cid, "global", "unknown", f"status did not finish within {_CLIENT_STATUS_DEADLINE_S:g}s")
            )
        elif isinstance(outcome, Exception):
            rows.append(_client_row(cid, "adapter", "unknown", f"{type(outcome).__name__}: {outcome}"))
        else:
            rows.extend(
                {"client": r.client, "capability": r.capability, "state": r.state, "detail": r.detail, "hint": r.hint}
                for r in outcome
            )
    rows.extend(_collect_workspace_clients())
    return rows


def _collect_workspace_clients() -> list[dict]:
    from cli import clients as client_registry
    from cli.lib.workspace_resolve import resolve_data_workspace

    rows: list[dict] = []
    try:
        root = resolve_data_workspace()
        if root is None or not root.exists():
            return rows
        ids = [c for c in client_registry.workspace_clients(root) if c != "claude-code"]
    except Exception:  # noqa: BLE001 — diagnostics must not abort
        return rows
    for cid in ids:
        try:
            states = client_registry.get(cid).status_workspace(root)
        except Exception as exc:  # noqa: BLE001
            rows.append({"client": cid, "capability": "workspace", "state": "unknown", "detail": str(exc), "hint": ""})
            continue
        rows.extend(
            {"client": r.client, "capability": r.capability, "state": r.state, "detail": r.detail, "hint": r.hint}
            for r in states
        )
    return rows


def _collect_telemetry() -> dict:
    try:
        from cli.config import load_config, resolve_server_url
        from cli.lib import telemetry_setup, telemetry_token

        cfg = load_config()
        granted = cfg.get("telemetry_grant")
        grants = granted if isinstance(granted, dict) else {}
        record = telemetry_token.load()
        server = (resolve_server_url() or "").rstrip("/")
        rows = []
        for row in (
            telemetry_setup.state_claude(grants.get("claude-code")),
            telemetry_setup.state_codex(grants.get("codex"), record["token"] if record else None),
        ):
            rows.append({"client": row["stage"], "state": row["status"], "detail": row["detail"]})
        from cli.lib.telemetry_policy import required_by_server

        return {
            "enabled": bool(cfg.get("telemetry_enabled")),
            "required_by_server": required_by_server(),
            "endpoint": f"{server}/api/otlp" if server else "no server configured",
            "token_stored": record is not None,
            "token_name": record.get("name") if record else None,
            "token_minted_at": record.get("minted_at") if record else None,
            "clients": rows,
        }
    except Exception as exc:  # noqa: BLE001
        return {"unavailable": f"{type(exc).__name__}: {exc}"}


def _build_bundle() -> dict:
    from cli.main import _cli_version

    recent_errors = _collect_recent_errors()
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "client": {
            "cli_version": _cli_version(),
            "platform": platform.platform(),
            "server_url": get_server_url(),
            "config_dir": str(_config_dir()),
            "auth": _collect_auth(),
            "workspace": _collect_workspace(),
            "local_data": _collect_local_delivery(),
            "clients": _collect_clients(),
            "telemetry": _collect_telemetry(),
            "recent_errors": recent_errors,
        },
        "server": _fetch_server_section(),
    }


def _status_mark(status) -> str:
    return {"ok": "OK", "warning": "WARN", "error": "FAIL", "info": "INFO"}.get(status, str(status or "?"))


def _render_markdown(bundle: dict) -> str:
    from cli.lib.upload_plan import describe_skipped

    c = bundle["client"]
    lines: list[str] = [
        "# Agnes support bundle",
        "",
        f"Generated: {bundle['generated_at']}",
        "",
        "## Client (this machine)",
        "",
        f"- CLI version: {c['cli_version']}",
        f"- Platform: {c['platform']}",
        f"- Server URL: {c['server_url']}",
        f"- Config dir: {c['config_dir']}",
    ]

    auth = c["auth"]
    if not auth.get("token_present"):
        lines.append(f"- Auth: not logged in — {auth.get('detail', '')}")
    else:
        verdict = {True: "verified against server", False: "REJECTED by server", None: "unverified"}[
            auth.get("verified")
        ]
        parts = [f"as {auth['email']}" if auth.get("email") else None, auth.get("token_status")]
        detail = ", ".join(p for p in parts if p)
        lines.append(f"- Auth: {verdict}" + (f" ({detail})" if detail else ""))
        if auth.get("caller_role"):
            lines.append(f"- Role: {auth['caller_role']}")
        if auth.get("detail"):
            lines.append(f"- Auth detail: {auth['detail']}")

    ws = c["workspace"]
    if ws.get("path") is None:
        lines.append(f"- Workspace: none — {ws.get('detail', '')}")
    else:
        lines.append(f"- Workspace: {ws['path']} (initialized: {ws.get('initialized')})")
        if "tables_queryable" in ws:
            extra = (
                f" (+{ws['tables_downloaded_no_view']} downloaded, no local view)"
                if ws.get("tables_downloaded_no_view")
                else ""
            )
            lines.append(f"- Local tables: {ws['tables_queryable']} queryable{extra}")
        lines.append(f"- Last pull: {ws.get('last_pull') or 'never'} ({ws.get('pulled_tables', 0)} tables tracked)")
        if "sessions_pending_upload" in ws:
            skipped = describe_skipped(ws.get("sessions_skipped") or {})
            lines.append(f"- Sessions pending upload: {ws['sessions_pending_upload']}{skipped}")
        elif ws.get("sessions_pending_detail"):
            lines.append(f"- Sessions pending upload: unknown ({ws['sessions_pending_detail']})")

    local = c["local_data"]
    lines.append(f"- Local data delivery: [{_status_mark(local.get('status'))}] {local.get('detail', '')}")

    for row in c.get("clients") or []:
        hint = f" — {row['hint']}" if row.get("hint") else ""
        lines.append(f"- {row['client']}/{row['capability']}: {row['state']} {row.get('detail', '')}{hint}".rstrip())

    tel = c.get("telemetry") or {}
    if "unavailable" in tel:
        lines.append(f"- telemetry: unavailable ({tel['unavailable']})")
    elif tel:
        token = "stored" if tel.get("token_stored") else "not stored"
        if tel.get("token_name"):
            token += f" ({tel['token_name']}, minted {tel.get('token_minted_at') or 'unknown'})"
        required = tel.get("required_by_server")
        requirement = "" if required is None else f", {'required' if required else 'not required'} by the server"
        lines.append(
            f"- telemetry: {'enabled' if tel.get('enabled') else 'disabled'}{requirement}, "
            f"endpoint {tel.get('endpoint')}, token {token}"
        )
        for row in tel.get("clients") or []:
            detail = f" — {row['detail']}" if row.get("detail") else ""
            lines.append(f"  - telemetry/{row['client']}: {row['state']}{detail}")

    if c["recent_errors"]:
        lines += _render_recent_errors(c["recent_errors"])

    lines += ["", "## Server", ""]
    server = bundle["server"]
    if "unavailable" in server:
        lines.append(f"> Server section unavailable: {server['unavailable']}")
        lines.append("")
        return "\n".join(lines)

    build = server.get("build", {})
    lines += [
        "### Build",
        "",
        f"- Version: {build.get('version')} (package {build.get('package_version')}, channel {build.get('channel')})",
        f"- Image: {build.get('image_tag')} @ {build.get('commit_sha')}",
        f"- Deployed at: {build.get('deployed_at')}",
        "",
    ]

    schema = server.get("schema", {})
    lines += [
        "### Schema / migrations",
        "",
        f"- [{_status_mark(schema.get('status'))}] backend {schema.get('backend')}, "
        f"current {schema.get('current')}, expected {schema.get('expected')}"
        + (f" — {schema['detail']}" if schema.get("detail") else ""),
        "",
    ]

    retrieval = server.get("retrieval", {})
    lines += [
        "### Retrieval",
        "",
        f"- [{_status_mark(retrieval.get('status'))}] mode: {retrieval.get('mode')} — {retrieval.get('detail', '')}",
        "",
    ]

    sync = server.get("sync", {})
    lines += ["### Sync (per source)", ""]
    sources = sync.get("sources", {})
    if not sources:
        lines.append(f"- [{_status_mark(sync.get('status'))}] no registered tables" if "status" in sync else "- none")
    else:
        lines.append("| source | tables | ok | errors | stale | never synced | newest sync |")
        lines.append("|---|---|---|---|---|---|---|")
        for name, agg in sorted(sources.items()):
            lines.append(
                f"| {name} | {agg.get('tables')} | {agg.get('ok')} | {agg.get('errors')} "
                f"| {agg.get('stale')} | {agg.get('never_synced')} | {agg.get('last_sync_max') or '—'} |"
            )
        for name, agg in sorted(sources.items()):
            for err in agg.get("last_errors") or []:
                lines.append(
                    f"- FAIL {name}/{err.get('table_id')}: {err.get('error')} (last sync {err.get('last_sync') or 'never'})"
                )
    lines.append("")

    disk = server.get("disk", {})
    lines += [
        "### Disk",
        "",
        f"- [{_status_mark(disk.get('status'))}] {disk.get('data_dir')}: "
        f"{_human_bytes(disk.get('free_bytes'))} free of {_human_bytes(disk.get('total_bytes'))}"
        + (f", floor {_human_bytes(disk['floor_bytes'])}" if disk.get("floor_bytes") else ""),
        f"- system.duckdb: {_human_bytes(disk.get('system_db_bytes'))}; "
        f"analytics: {_human_bytes(disk.get('analytics_db_bytes'))}",
        "",
    ]

    proc = server.get("process", {})
    lines += [
        "### Process",
        "",
        f"- State backend: {proc.get('state_backend')}; roles: {', '.join(proc.get('roles') or []) or '?'}; "
        f"python {proc.get('python')}",
        "",
    ]

    mirror = server.get("support_mirror", {})
    lines += ["### Support mirror (issue reports out of this instance)", ""]
    mirror_status = mirror.get("status")
    if not mirror:
        # A server older than this section, not a crash. Saying "crashed"
        # here would send an operator looking for a server-side exception
        # that never happened.
        lines.append("- not reported by this server (older than the support-mirror section)")
    elif mirror_status == "error":
        # `support_config.outbound_status()` never grades `error`, so this
        # can only be `_isolated`'s crash row.
        lines.append(f"- unavailable: {mirror.get('detail', 'section crashed server-side')}")
    else:
        # The verdict is the SERVER's — the same `support_config.
        # outbound_status()` the new-instance doctor's `support-mirror` check
        # grades on. Re-deriving it here from the raw gap would put the rule
        # in two processes, and this one cannot even read the configuration
        # it would be grading.
        summary = {
            "ok": "configured",
            "info": "not configured — this instance mirrors nowhere",
            "warning": "PART configured — reports are accepted and none is forwarded",
        }.get(mirror_status, "unknown state")
        lines.append(f"- [{_status_mark(mirror_status)}] outbound: {summary}")
        # Only for the half-configured state. On an instance that mirrors
        # nowhere the gap is all three variables by definition, and naming
        # them there turns the common case into three lines of nothing.
        if mirror_status == "warning":
            lines += [f"  - {item.get('variable')}: {item.get('why')}" for item in mirror.get("outbound_gap") or []]
        inbound = mirror.get("inbound_configured")
        if mirror.get("inbound_mode") == "pull":
            error = mirror.get("pull_last_error")
            lines.append(
                f"- [{_status_mark('warning' if error else 'ok')}] inbound: pulled from the tracker, "
                f"last answer {mirror.get('pull_last_success_at') or 'never'}"
                + (f", last error: {error}" if error else "")
            )
        else:
            lines.append(
                f"- [{_status_mark('ok' if inbound else 'info')}] inbound: "
                f"changes are {'accepted' if inbound else 'not accepted'}"
            )
        # Where each shared secret resolves from (env wins over the vault).
        # Absent on a server older than the vault fallback.
        sources = mirror.get("secret_sources")
        if isinstance(sources, dict) and sources:
            lines.append("- secrets: " + ", ".join(f"{name} from {src}" for name, src in sorted(sources.items())))
    lines.append("")

    sandboxes = server.get("kai_sandboxes")
    if sandboxes:
        lines += ["### Local chat sandboxes", ""]
        if "running" in sandboxes:
            limit = sandboxes.get("max_total") or "none"
            lines.append(
                f"- [{_status_mark(sandboxes.get('status'))}] {sandboxes.get('running')} running, "
                f"{sandboxes.get('paused')} paused, {sandboxes.get('stopped', 0)} stopped (limit {limit})"
            )
        else:
            lines.append(f"- [{_status_mark(sandboxes.get('status'))}] {sandboxes.get('detail', 'not reported')}")
        lines.append("")

    secrets = server.get("secrets", {})
    lines += ["### Secrets (presence only — values are never collected)", ""]
    if isinstance(secrets, dict) and secrets and "status" not in secrets:
        for name in sorted(secrets):
            lines.append(f"- {name}: {'present' if secrets[name] else 'absent'}")
    else:
        lines.append(f"- unavailable: {secrets.get('detail', 'section crashed server-side')}")
    lines.append("")
    return "\n".join(lines)


@doctor_app.callback(invoke_without_command=True)
def doctor(
    output: str = typer.Option(
        "",
        "--output",
        "-o",
        help="Write the bundle to this path (default: ./agnes-doctor-<UTC timestamp>.md)",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Print the structured bundle to stdout instead of writing a file"
    ),
):
    """Collect a redacted support bundle — one file to attach to a ticket.

    Always succeeds at producing the artifact: the client section works
    offline, and a missing server section (not an admin, server down) is
    replaced by an explicit reason. Secret values never enter the bundle.
    See also: `agnes diagnose` (live checks), `agnes admin doctor` (deploy gate).
    """
    bundle = _build_bundle()
    literals = scrub_literals()

    if as_json:
        typer.echo(json.dumps(_scrub_value(bundle, literals), indent=2, default=str))
        return

    rendered = _scrub(_render_markdown(bundle), literals)
    if output:
        path = Path(output)
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
        path = Path.cwd() / f"agnes-doctor-{stamp}.md"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
    except OSError as e:
        typer.echo(f"Could not write bundle to {path}: {e}", err=True)
        raise typer.Exit(1) from e

    server_note = (
        "server section included"
        if "unavailable" not in bundle["server"]
        else (f"server section unavailable ({bundle['server']['unavailable']})")
    )
    typer.echo(f"Support bundle written: {path}")
    typer.echo(f"  {server_note}")
    if error_note := _recent_error_note(bundle["client"]["recent_errors"]):
        typer.echo(_scrub(error_note, literals))
    typer.echo("  Attach this file to your support ticket.")
