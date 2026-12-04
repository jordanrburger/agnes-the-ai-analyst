"""`agnes admin telemetry` — telemetry export from the terminal."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import typer

from cli.chat_cost_format import format_chat_cost
from cli.client import api_delete, api_get, api_post, api_put, error_detail_object, get_client
from cli.lib.terminal_text import terminal_plain

app = typer.Typer(help="Telemetry export and admin queries.")
_SECTION_USAGE = "Usage & cost"
_SECTION_TRACES = "Trace export"
_SECTION_SESSIONS = "Session telemetry"
_SECTION_MAINTENANCE = "Maintenance"


def _handle_error(resp, context: str) -> None:
    """Print a clean error and exit non-zero for non-2xx responses."""
    if resp.status_code == 401:
        typer.echo(
            "[err] authentication required — run `agnes auth login` or import a PAT",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code >= 400:
        try:
            body = resp.json().get("detail", resp.text)
        except Exception:
            body = resp.text
        typer.echo(f"[err] server returned {resp.status_code}: {body}", err=True)
        raise typer.Exit(1)


def _handle_llm_error(resp, context: str) -> None:
    """``_handle_error`` plus the LLM-observability-specific hint: a typed
    ``501 requires_postgres_backend`` means this instance's app-state backend
    is still DuckDB — the ledger and the feedback table are Postgres-only
    under the A3 ratchet, so there is nothing this command can do until the
    instance migrates (docs/migrations.md)."""
    if resp.status_code == 501:
        try:
            body = resp.json()
        except Exception:
            body = {}
        if body.get("error") == "requires_postgres_backend":
            typer.echo(
                f"[err] {context} needs the Postgres app-state backend (see docs/migrations.md)",
                err=True,
            )
            raise typer.Exit(1)
    _handle_error(resp, context)


@app.command(rich_help_panel=_SECTION_USAGE)
def export(
    format: str = typer.Option("csv", "--format", help="csv|json|parquet"),
    since: str | None = typer.Option(
        None, "--since", help="ISO date or datetime, e.g. '2026-01-01' or '2026-05-01T00:00:00Z'."
    ),
    until: str | None = typer.Option(None, "--until", help="ISO date or datetime (exclusive upper bound)."),
    user: str | None = typer.Option(None, "--user"),
    source: str | None = typer.Option(None, "--source"),
    out: Path | None = typer.Option(None, "--out", help="Write to file; else stdout."),
):
    """Export telemetry events filtered by since/until/user/source."""
    if format not in ("csv", "json", "parquet"):
        typer.echo(f"[err] format must be csv|json|parquet, got {format!r}", err=True)
        raise typer.Exit(1)

    params: dict = {"format": format}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    if user:
        params["user_id"] = user
    if source:
        params["source"] = source

    try:
        with get_client(timeout=120.0) as client:
            with client.stream("GET", "/api/admin/telemetry/export", params=params) as resp:
                if resp.status_code == 401:
                    typer.echo(
                        "[err] authentication required — run `agnes auth login` or import a PAT",
                        err=True,
                    )
                    raise typer.Exit(1)
                if resp.status_code >= 400:
                    body = resp.read().decode(errors="replace")
                    typer.echo(f"[err] server returned {resp.status_code}: {body}", err=True)
                    raise typer.Exit(1)

                sink = out.open("wb") if out else sys.stdout.buffer
                try:
                    for chunk in resp.iter_bytes():
                        sink.write(chunk)
                    if out:
                        typer.echo(f"wrote {out}", err=True)
                finally:
                    if out:
                        sink.close()
    except typer.Exit:
        raise
    except Exception as exc:
        typer.echo(f"[err] cannot reach server: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command(rich_help_panel=_SECTION_USAGE)
def summary(
    window: str = typer.Option("7d", "--window", help="7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
    limit: int = typer.Option(10, "--limit", help="Max tables to show."),
):
    """Query telemetry: top tables, scan bytes, and remote/local split.

    Aggregates the query.remote / query.local / snapshot.create audit rows over
    the selected window — which tables are queried, how often, and (for remote
    tables) how many bytes were scanned.
    """
    if window not in ("7d", "30d", "all"):
        typer.echo(f"[err] window must be 7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/summary", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_error(resp, "summary")
    data = resp.json()
    qt = data.get("query_telemetry") or {}

    if json_out:
        import json

        typer.echo(json.dumps(qt, indent=2))
        return

    typer.echo(f"Query telemetry — window {data.get('window', window)}")
    typer.echo(
        f"  total scan bytes: {qt.get('total_scan_bytes', 0):,}   "
        f"remote: {qt.get('remote_queries', 0)}   "
        f"local: {qt.get('local_queries', 0)}   "
        f"snapshots: {qt.get('snapshot_creates', 0)}"
    )
    tables = (qt.get("top_tables") or [])[:limit]
    if not tables:
        typer.echo("  (no query activity in this window)")
        return
    typer.echo("")
    typer.echo(f"  {'table':<52} {'queries':>8} {'failed':>7} {'remote':>7} {'local':>6} {'scan_bytes':>14}")
    for t in tables:
        # A `*` marks an id that is not in the table registry: it was parsed
        # out of query SQL and may not name a real table. The column is wide
        # enough for a qualified `project.dataset.table` path, which is how an
        # unresolved id is now spelled.
        label = str(t.get("table_id", ""))[:51]
        if t.get("registered") is False:
            label = f"{label}*"
        typer.echo(
            f"  {label:<52} "
            f"{t.get('queries', 0):>8} {t.get('failed', 0):>7} "
            f"{t.get('remote', 0):>7} "
            f"{t.get('local', 0):>6} {t.get('scan_bytes', 0):>14,}"
        )
    if any(t.get("registered") is False for t in tables):
        typer.echo("")
        typer.echo("  * not in the table registry (parsed from query SQL)")


@app.command("mcp-clients", rich_help_panel=_SECTION_USAGE)
def mcp_clients(
    window: str = typer.Option("7d", "--window", help="7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """MCP tool calls counted by client name (Claude Code, Cursor, …) over the window.

    Counts only. A call recorded without a client name shows as `(unknown)`.
    """
    if window not in ("7d", "30d", "all"):
        typer.echo(f"[err] window must be 7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/summary", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_error(resp, "mcp-clients")
    data = resp.json()
    rows = data.get("mcp_clients") or []

    if json_out:
        typer.echo(json.dumps(rows, indent=2))
        return

    typer.echo(f"MCP tool calls by client — window {data.get('window', window)}")
    if not rows:
        typer.echo("  (no MCP tool calls in this window)")
        return
    typer.echo("")
    typer.echo(f"  {'client':<32} {'tool calls':>10} {'failed':>7} {'users':>6}")
    for row in rows:
        label = str(row.get("client") or "(unknown)")[:31]
        typer.echo(f"  {label:<32} {row.get('tool_calls', 0):>10} {row.get('failed', 0):>7} {row.get('users', 0):>6}")


def _ms(value) -> str:
    """``1234`` → ``1.2s``; ``None`` (no timed completion) → ``n/a``."""
    if not isinstance(value, (int, float)):
        return "n/a"
    return f"{value / 1000:.1f}s"


@app.command("chat-cost", rich_help_panel=_SECTION_USAGE)
def chat_cost(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    user: str = typer.Option(None, "--user", help="Restrict to one session owner's email."),
    limit: int = typer.Option(20, "--limit", help="Max (session, model) rows to show."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Measured chat cost, split cached vs uncached — not a model, a measurement.

    Whether an AI workflow is expensive turns almost entirely on how a
    re-read of a large cached prefix is priced: at the full input rate it
    dominates the bill, at the real cached rate (~0.1x input) it nearly
    vanishes. This reads both halves straight out of the recorded per-message
    usage and prices each session by the model it actually ran on
    (src/llm_pricing.py), so a cost claim can be checked instead of modelled.

    A row marked `cache:unavailable` predates the recording of prompt-cache
    figures: its cached tokens are unknown, not zero, and its cost is a floor.

    `llm/call` is the session's average completion wall time as the secret
    broker measured it (request start → last upstream byte); `n/a` means no
    timed completion was recorded for that session, not that it was instant.
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    params: dict = {"window": window, "limit": limit}
    if user:
        params["user"] = user

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/chat-cost", params=params)
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_error(resp, "chat-cost")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    t = data.get("totals") or {}
    share = t.get("cached_input_share")
    share_str = f"{share:.1%}" if isinstance(share, (int, float)) else "n/a"
    typer.echo(f"Chat cost — window {data.get('window', window)}")
    typer.echo(
        f"  total: {format_chat_cost(t)}   "
        f"in {t.get('input_tokens', 0):,}   out {t.get('output_tokens', 0):,}   "
        f"cache read {t.get('cache_read_tokens', 0):,}   cache write {t.get('cache_creation_tokens', 0):,}"
    )
    typer.echo(f"  share of read input served from cache: {share_str}")
    if t.get("llm_calls"):
        typer.echo(
            f"  llm: {t.get('llm_calls', 0):,} completions   "
            f"avg {_ms(t.get('avg_completion_ms'))} per completion   "
            f"avg first byte {_ms(t.get('avg_ttfb_ms'))}"
        )

    sessions = data.get("sessions") or []
    if not sessions:
        typer.echo("  (no assistant messages in this window)")
    else:
        typer.echo("")
        typer.echo(f"  {'session':<26} {'model':<20} {'msgs':>5} {'cost':>10} {'cached%':>8} {'llm/call':>9}  cache")
        for row in sessions:
            read_input = (
                (row.get("input_tokens") or 0)
                + (row.get("cache_read_tokens") or 0)
                + (row.get("cache_creation_tokens") or 0)
            )
            pct = f"{(row.get('cache_read_tokens') or 0) / read_input:.1%}" if read_input else "n/a"
            typer.echo(
                f"  {str(row.get('session_id', ''))[:25]:<26} "
                f"{str(row.get('model') or '-')[:19]:<20} "
                f"{row.get('messages', 0):>5} "
                f"{format_chat_cost(row, table=True)} "
                f"{pct:>8} {_ms(row.get('avg_completion_ms')):>9}  {row.get('cache_accounting', '?')}"
            )

    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@app.command("next-actions", rich_help_panel=_SECTION_USAGE)
def next_actions(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Suggested-action chips: offered, accepted and edited per source.

    `model` chips are the two the assistant writes under every answer; `memory`
    chips are follow-ups served from corporate memory. Acceptance rate is
    accepted ÷ offered. A typed 501 means the instance's app-state backend is
    still DuckDB — the signal is Postgres-only (docs/migrations.md).
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)
    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/next-actions", params={"window": window})
    except Exception as e:  # noqa: BLE001 - any transport failure is reported, never a traceback
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "next-actions")
    data = resp.json()
    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"Suggested actions — window {data.get('window', window)}")
    typer.echo(f"  {'source':<8} {'offered':>8} {'accepted':>9} {'edited':>7} {'rate':>7}")
    for source in ("model", "memory"):
        rate = (data.get("acceptance_rate") or {}).get(source)
        rate_str = f"{rate:.1%}" if isinstance(rate, (int, float)) else "n/a"
        typer.echo(
            f"  {source:<8} {(data.get('offered') or {}).get(source, 0):>8} "
            f"{(data.get('accepted') or {}).get(source, 0):>9} "
            f"{(data.get('edited') or {}).get(source, 0):>7} {rate_str:>7}"
        )
    top = data.get("top_accepted") or []
    if top:
        typer.echo("")
        typer.echo(f"  {'users':>5} {'count':>5}  {'source':<7} text")
        for row in top:
            typer.echo(
                f"  {row.get('users', 0):>5} {row.get('count', 0):>5}  "
                f"{str(row.get('source', ''))[:7]:<7} {row.get('text') or '(withheld)'}"
            )
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@app.command("llm-cost", rich_help_panel=_SECTION_USAGE)
def llm_cost(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    by: str = typer.Option("workload", "--by", help="workload|agent|user|model|purpose"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Measured LLM cost across every workload, priced at write time.

    Unlike `chat-cost` (chat sessions only), this reads the `llm_calls`
    ledger — every call from every call site (chat, builders, extraction,
    corporate memory, ...) — grouped by workload/agent/user/model/purpose.
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)
    if by not in ("workload", "agent", "user", "model", "purpose"):
        typer.echo(f"[err] by must be workload|agent|user|model|purpose, got {by!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/llm-cost", params={"window": window, "by": by})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "llm-cost")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    t = data.get("totals") or {}
    typer.echo(
        f"LLM cost — window {data.get('window', window)} by {data.get('by', by)}: "
        f"${t.get('cost_usd', 0):.4f} over {t.get('calls', 0)} calls "
        f"({t.get('failed_calls', 0)} failed, {t.get('incomplete_calls', 0)} interrupted)"
    )
    groups = data.get("groups") or []
    if not groups:
        typer.echo(
            "  (no LLM calls recorded in this window — the ledger fills as calls happen; see docs/observability.md)"
        )
    else:
        typer.echo("")
        typer.echo(
            f"  {'group':<28} {'calls':>6} {'failed':>6} {'interr.':>7} {'in':>10} {'out':>8} {'cache rd':>10} {'cache wr':>9} "
            f"{'cached%':>8} {'cost':>10}"
        )
        for g in groups:
            share = g.get("cached_input_share")
            share_str = f"{share:.1%}" if isinstance(share, (int, float)) else "n/a"
            typer.echo(
                f"  {str(g.get('key') or '-')[:27]:<28} {g.get('calls', 0):>6} "
                f"{g.get('failed_calls', 0):>6} {g.get('incomplete_calls', 0):>7} "
                f"{g.get('input_tokens', 0):>10,} {g.get('output_tokens', 0):>8,} "
                f"{g.get('cache_read_tokens', 0):>10,} {g.get('cache_creation_tokens', 0):>9,} "
                f"{share_str:>8} ${g.get('cost_usd', 0):>9.4f}"
            )
            if g.get("error_types"):
                typer.echo(f"    errors: {', '.join(g['error_types'])}")
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@app.command("adoption-usage", rich_help_panel=_SECTION_USAGE)
def adoption_usage(
    since: str = typer.Option(..., "--since", help="First UTC day, YYYY-MM-DD."),
    until: str | None = typer.Option(None, "--until", help="Last UTC day, YYYY-MM-DD (default: today)."),
    by: str = typer.Option("person", "--by", help="person|day"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Every person's tokens, prompts, sessions and cost for up to 92 days.

    The same numbers as the admin Adoption page; `--by day` gives one row per
    person and day.
    """
    params: dict = {"since": since, "by": by}
    if until:
        params["until"] = until
    rows: list[dict] = []
    while True:
        resp = api_get("/api/admin/adoption/usage", params=params, timeout=120)
        _handle_error(resp, "adoption-usage")
        data = resp.json()
        rows.extend(data.get("rows") or [])
        if data.get("next_cursor") is None:
            break
        params["after"] = data["next_cursor"]
    data = {**data, "rows": rows, "next_cursor": None}
    if json_out:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"Usage {data['since']} to {data['until']} by {data['by']}: {len(rows)} rows")
    if not rows:
        return
    typer.echo("")
    typer.echo(f"  {'person':<32} {'day':<10} {'tokens':>14} {'prompts':>8} {'sessions':>8} {'cost':>11}")
    for r in rows:
        who = terminal_plain(r.get("email") or r.get("username") or r.get("user_id") or "-")
        cost = _usd_text(r.get("cost_usd"))
        typer.echo(
            f"  {who[:31]:<32} {r.get('day') or '':<10} {r['tokens']:>14,} {r['prompts']:>8} "
            f"{r['sessions']:>8} {cost:>11}"
        )


@app.command("llm-routes", rich_help_panel=_SECTION_USAGE)
def llm_routes(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Show which model each LLM workload and purpose routes to.

    One row per workload/purpose seen in the window or configured in
    `ai.routes`: the model, why it was chosen, calls, cost, format failures,
    how often a cascade or a fallback answered, and any warnings about the
    route.
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/llm-routes", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    if resp.status_code == 404:
        typer.echo("[err] llm-routes needs the llm_model_routing switch on", err=True)
        raise typer.Exit(1)
    _handle_llm_error(resp, "llm-routes")
    data = resp.json()

    if json_out:
        typer.echo(json.dumps(data, indent=2, default=str))
        return

    state = "on" if data.get("enabled") else "off"
    typer.echo(f"LLM routes — window {data.get('window', window)}, model routing {state}")
    tiers = data.get("tiers") or {}
    if tiers:
        typer.echo("  tiers: " + ", ".join(f"{name}={model}" for name, model in tiers.items()))
    for name, status in (data.get("providers") or {}).items():
        lacks = [
            label
            for label, missing in (
                ("no key", status.get("key_set") is False),
                ("host not allowed", status.get("host_allowed") is False),
            )
            if missing
        ]
        typer.echo(
            f"  provider {name}: {status.get('provider')} ({status.get('subprocessor')}), "
            f"models {', '.join(status.get('models') or [])}" + (f" - {', '.join(lacks)}" if lacks else "")
        )
    routes = data.get("routes") or []
    if not routes:
        typer.echo("  (no LLM calls recorded and no routes configured)")
        return
    typer.echo("")
    typer.echo(
        f"  {'route':<38} {'model':<61} {'source':<30} {'calls':>6} {'cost':>10} {'fmt fail':>8} "
        f"{'esc %':>6} {'fb %':>6} {'$/call':>9} {'$/call casc.':>12}  warnings"
    )
    for r in routes:
        key = r["workload"] + (f"/{r['purpose']}" if r.get("purpose") else "")
        model = r["model"] + (f" [{r['provider']}]" if r.get("provider") else "")
        if r.get("cascade_model"):
            model += f" -> {r['cascade_model']}" + (f" [{r['cascade_provider']}]" if r.get("cascade_provider") else "")
        if r.get("fallback_models"):
            model += f" | fb {', '.join(r['fallback_models'])}"
        observed = r.get("observed_models") or []
        if observed and observed != [r["model"]]:
            model += f" (used: {', '.join(observed)})"
        typer.echo(
            f"  {key[:37]:<38} {model[:60]:<61} {str(r.get('source', ''))[:29]:<30} "
            f"{r.get('calls', 0):>6} ${r.get('cost_usd', 0):>9.4f} {r.get('format_failures', 0):>8} "
            f"{_pct_cell(r.get('escalation_rate')):>6} {_pct_cell(r.get('fallback_rate')):>6} "
            f"{_usd_cell(r.get('cost_per_call_usd')):>9} "
            f"{_usd_cell(r.get('cascade_only_cost_per_call_usd')):>12}  "
            f"{', '.join(r.get('warnings') or []) or '-'}"
        )


@app.command("llm-route-preview", rich_help_panel=_SECTION_USAGE)
def llm_route_preview(
    key: str = typer.Argument(..., help="The work to price: a workload, or workload/purpose."),
    target: str = typer.Argument(..., help="The tier (light, standard, heavy) or model id to price it at."),
    window: str = typer.Option("30d", "--window", help="7d|30d"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a summary."),
):
    """Estimate what a model route change would cost on recent calls.

    Prices the recorded tokens of one kind of work in the window (uncached
    input, cache writes, cache reads and output) at the target model's rates,
    next to what the calls cost as recorded. It is an estimate: it assumes
    the same tokens on the new model, and it says when the target does not
    cache prompts or has no price.

    The calls are recorded on the server and never pulled locally, so there
    is no --scope. Needs the llm_model_routing switch and a Postgres-backed
    instance.
    """
    if window not in ("7d", "30d"):
        typer.echo(f"[err] window must be 7d|30d, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get(
            "/api/admin/telemetry/llm-routes/preview", params={"key": key, "target": target, "window": window}
        )
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    if resp.status_code == 404:
        typer.echo("[err] llm-route-preview needs the llm_model_routing switch on", err=True)
        raise typer.Exit(1)
    if resp.status_code == 422:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, dict) and detail.get("message"):
            typer.echo(f"[err] {detail['message']}", err=True)
            raise typer.Exit(1)
    _handle_llm_error(resp, "llm-route-preview")
    data = resp.json()

    if json_out:
        typer.echo(json.dumps({**data, "source": "server"}, indent=2, default=str))
        return

    target_label = data.get("target_model", target)
    if data.get("target") and data.get("target") != target_label:
        target_label += f" ({data['target']})"
    typer.echo(f"Cost preview — {data.get('key', key)} on {target_label}, last {data.get('window', window)}")
    typer.echo(f"  calls:           {data.get('calls', 0):,} ({data.get('ok_calls', 0):,} completed)")
    typer.echo(
        f"  recorded cost:   {_usd_text(data.get('recorded_cost_usd'))} "
        f"({_usd_text(data.get('recorded_cost_per_call_usd'))} per completed call)"
    )
    typer.echo(
        f"  estimated cost:  {_usd_text(data.get('estimated_cost_usd'))} "
        f"({_usd_text(data.get('estimated_cost_per_call_usd'))} per completed call)"
    )
    typer.echo(f"  cached input:    {_share_text(data.get('cached_input_share'))}")
    for note in data.get("notes") or []:
        typer.echo(f"  note: {note}")
    typer.echo("")
    typer.echo("source: server")


def _pct_cell(value: object) -> str:
    return f"{value:.1%}" if isinstance(value, (int, float)) else "-"


def _usd_cell(value: object) -> str:
    return f"${value:.4f}" if isinstance(value, (int, float)) else "-"


def _share_text(value: object) -> str:
    return f"{value:.0%}" if isinstance(value, (int, float)) else "n/a"


def _usd_text(value: object) -> str:
    return f"${value:.4f}" if isinstance(value, (int, float)) else "n/a"


def _seconds_text(value: object) -> str:
    return f"{value:.1f}s" if isinstance(value, (int, float)) else "n/a"


@app.command("shadow-runs", rich_help_panel=_SECTION_USAGE)
def shadow_runs(
    window: str = typer.Option("30d", "--window", help="1d|7d|30d|all"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Show how shadow runs on other models compared with the real agent runs.

    Per model setup (the shadow model and the reviewer model it used) and
    real-run length in model calls: runs, judged runs, the
    share the judge found as good as the real answer, how often the real or
    the shadow answer was better, the average cost and wall time of the real
    run against the shadow run (judge excluded), and the share of answers a
    review sent back for a revision.

    Shadow runs are recorded on the server and never pulled locally, so there
    is no --scope. Needs the llm_model_routing switch and a Postgres-backed
    instance.
    """
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/shadow-runs", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    if resp.status_code == 404:
        typer.echo("[err] shadow runs are off on this server (the llm_model_routing switch)", err=True)
        raise typer.Exit(1)
    _handle_llm_error(resp, "shadow-runs")
    data = resp.json()

    if json_out:
        typer.echo(json.dumps({**data, "source": "server"}, indent=2, default=str))
        return

    t = data.get("totals") or {}
    typer.echo(
        f"Shadow runs — window {data.get('window', window)}: {t.get('runs', 0)} runs, {t.get('judged', 0)} judged, "
        f"{_share_text(t.get('agree_share'))} as good, {_usd_text(t.get('spent_usd'))} spent"
    )
    groups = data.get("groups") or []
    if groups:
        typer.echo("")
        typer.echo(
            f"  {'setup':<30} {'reviewer':<16} {'calls':>5} {'runs':>5} {'judged':>6} {'as good':>7} "
            f"{'real+':>5} {'shadow+':>7} {'real $':>9} {'shadow $':>9} {'real':>7} {'shadow':>7} {'revised':>7}"
        )
        for g in groups:
            typer.echo(
                f"  {str(g.get('arm') or '-')[:29]:<30} {str(g.get('reviewer_model') or '-')[:15]:<16} "
                f"{g.get('real_model_calls', ''):>5} {g.get('runs', 0):>5} "
                f"{g.get('judged', 0):>6} {_share_text(g.get('agree_share')):>7} {g.get('real_better', 0):>5} "
                f"{g.get('shadow_better', 0):>7} {_usd_text(g.get('real_usd')):>9} "
                f"{_usd_text(g.get('shadow_usd')):>9} {_seconds_text(g.get('real_s')):>7} "
                f"{_seconds_text(g.get('shadow_s')):>7} {_share_text(g.get('revised_share')):>7}"
            )
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")
    typer.echo("")
    typer.echo("source: server")


_ROUTE_COMPARE_PATH = "/api/admin/telemetry/route-compare"
_ROUTE_COMPARE_POLL_SECONDS = 3.0
_ROUTE_COMPARE_WAIT_SECONDS = 2 * 3600.0


def _route_compare_failure(resp) -> None:
    if resp.status_code not in (404, 409, 422):
        _handle_llm_error(resp, "route-compare")
        return
    try:
        body = resp.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    detail = detail if isinstance(detail, dict) else {}
    if detail.get("code") == "llm_model_routing_disabled":
        typer.echo("[err] route-compare needs the llm_model_routing switch on", err=True)
    elif detail.get("message"):
        typer.echo(f"[err] {detail['message']}", err=True)
    elif resp.status_code == 404:
        typer.echo("[err] this server has no route-compare; it runs an older Agnes", err=True)
    else:
        _handle_llm_error(resp, "route-compare")
        return
    raise typer.Exit(1)


def _print_route_compare_estimate(estimate: dict) -> None:
    typer.echo(f"Route comparison estimate — {estimate.get('purpose')} on {estimate.get('model')}")
    typer.echo(f"  conversations:   {estimate.get('stored', 0)} stored, {estimate.get('comparable', 0)} comparable")
    for reason, count in sorted((estimate.get("skipped") or {}).items()):
        typer.echo(f"    {count} x {reason}")
    typer.echo(f"  calls made on:   {', '.join(estimate.get('billed_models') or [])} only")
    typer.echo(
        f"  estimated cost:  {_usd_text(estimate.get('estimated_cost_usd'))} "
        f"({_usd_text(estimate.get('estimated_per_call_usd'))} per conversation)"
    )
    typer.echo(
        f"  recorded cost:   {_usd_text(estimate.get('recorded_cost_30d_usd'))} over "
        f"{estimate.get('recorded_calls_30d', 0):,} calls in the last 30 days "
        f"({_usd_text(estimate.get('recorded_per_call_usd'))} per call)"
    )
    for note in estimate.get("notes") or []:
        typer.echo(f"  note: {note}")


def _print_route_compare_result(run: dict) -> None:
    result = run.get("result") or {}
    compared = result.get("compared", 0)
    typer.echo(f"Route comparison — {result.get('purpose')} on {result.get('model')} (run {run.get('job_id')})")
    typer.echo(
        f"  compared {compared} of {result.get('stored', 0)} stored answers (requested {result.get('requested', 0)})"
    )
    fields = result.get("fields") or []
    if fields:
        typer.echo(f"  {'field':<16} {'agreed':>7} {'agreement':>10}  meaning")
    for field in fields:
        agreed = f"{field['agreed']}/{field['compared']}"
        typer.echo(f"  {field['field']:<16} {agreed:>7} {_pct_cell(field.get('agreement')):>10}  {field['label']}")
    disagreements = result.get("disagreements") or {}
    typer.echo(
        f"  disagreements: {disagreements.get('count', 0)} of {compared} compared (ids and fields only, no text)"
    )
    for record in disagreements.get("records") or []:
        typer.echo(f"    {record['id']}: {', '.join(record['fields'])}")
    skipped = result.get("skipped") or {}
    if skipped:
        typer.echo(f"  skipped: {sum(skipped.values())}")
        for reason, count in sorted(skipped.items()):
            typer.echo(f"    {count} x {reason}")
    stored_models = result.get("stored_models") or {}
    if stored_models:
        typer.echo("  stored answers came from: " + ", ".join(f"{name} ({n})" for name, n in stored_models.items()))
    cost = result.get("cost") or {}
    candidate = cost.get("candidate") or {}
    recorded = cost.get("recorded") or {}
    typer.echo(
        f"  cost on {candidate.get('model')}: {_usd_text(candidate.get('cost_usd'))} for "
        f"{candidate.get('calls', 0)} calls ({_usd_text(candidate.get('per_conversation_usd'))} per conversation)"
    )
    typer.echo(
        f"  recorded cost on {', '.join(recorded.get('models') or []) or 'the stored models'}: "
        f"{_usd_text(recorded.get('per_call_usd'))} per call, {_usd_text(recorded.get('cost_usd_30d'))} over "
        f"{recorded.get('calls_30d', 0):,} calls in the last 30 days"
    )
    typer.echo(
        f"  projected 30-day cost on {candidate.get('model')}: {_usd_text(cost.get('projected_30d_usd'))} "
        "(this sample's cost per conversation times the last 30 days' calls)"
    )
    for note in result.get("notes") or []:
        typer.echo(f"  note: {note}")


def _wait_for_route_compare(client, job_id: str) -> dict:
    deadline = time.monotonic() + _ROUTE_COMPARE_WAIT_SECONDS
    while True:
        resp = client.get(f"{_ROUTE_COMPARE_PATH}/{job_id}")
        _route_compare_failure(resp)
        run = resp.json()
        if run.get("status") in ("done", "failed"):
            return run
        if time.monotonic() >= deadline:
            typer.echo(
                f"[err] run {job_id} is still going; read it later with: "
                f"agnes admin telemetry route-compare --job {job_id}",
                err=True,
            )
            raise typer.Exit(1)
        time.sleep(_ROUTE_COMPARE_POLL_SECONDS)


@app.command("route-compare", rich_help_panel=_SECTION_USAGE)
def route_compare(
    purpose: str | None = typer.Option(None, "--purpose", help="The AI task to compare, for example session_facets."),
    model: str | None = typer.Option(None, "--model", help="The model to run it on, for example claude-haiku-5-5."),
    sample: int = typer.Option(50, "--sample", min=1, max=500, help="How many recent stored answers to compare."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the estimated cost and make no model call."),
    yes: bool = typer.Option(False, "--yes", help="Start the run, which spends money, and wait for its result."),
    job: str | None = typer.Option(None, "--job", help="Show the result of an earlier run by its id."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a summary."),
):
    """Compare another model with the stored answers of one AI task.

    Replays the most recent stored answers of a task on the model you name,
    pinned whatever the routes say, and reports how often each compared field
    agrees, what the calls cost beside what the task recorded, and which
    records disagreed. It prints no conversation text, only record ids and
    field names. Run it before routing a task to a cheaper model.

    --dry-run prices the run and makes no model call. A real run spends money
    on the server's AI provider, so it needs --yes; without either flag the
    estimate is shown and the command stops. --yes waits for the result, and
    --job shows the result of a run you started earlier.

    The answers, the cost ledger and the run results are server records, never
    pulled locally, so there is no --scope. Needs a super admin, the
    llm_model_routing switch and a Postgres-backed instance.
    """
    if job is not None:
        if purpose or model or yes or dry_run:
            raise typer.BadParameter("--job shows an earlier run and takes no other option except --json")
    elif not purpose or not model:
        raise typer.BadParameter("--purpose and --model are required, unless --job names an earlier run")
    elif dry_run and yes:
        raise typer.BadParameter("--dry-run and --yes cannot be combined")

    client = get_client(timeout=120)
    try:
        if job is not None:
            resp = client.get(f"{_ROUTE_COMPARE_PATH}/{job}")
            _route_compare_failure(resp)
            run = resp.json()
        else:
            resp = client.post(
                _ROUTE_COMPARE_PATH, json={"purpose": purpose, "model": model, "sample": sample, "confirm": yes}
            )
            _route_compare_failure(resp)
            started = resp.json()
            estimate = started.get("estimate") or {}
            if not yes:
                if json_out:
                    typer.echo(json.dumps({**started, "source": "server"}, indent=2, default=str))
                else:
                    _print_route_compare_estimate(estimate)
                    typer.echo("")
                    typer.echo("source: server")
                if dry_run:
                    return
                typer.echo("[err] a real run spends money; run again with --yes to make the calls", err=True)
                raise typer.Exit(2)
            typer.echo(
                f"started run {started.get('job_id')}: up to {estimate.get('comparable', 0)} calls on {model}, "
                f"estimated {_usd_text(estimate.get('estimated_cost_usd'))}. Waiting; Ctrl-C leaves it running and "
                f"`agnes admin telemetry route-compare --job {started.get('job_id')}` shows the result later.",
                err=True,
            )
            run = _wait_for_route_compare(client, str(started["job_id"]))
    except typer.Exit:
        raise
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e

    if json_out:
        typer.echo(json.dumps({**run, "source": "server"}, indent=2, default=str))
    elif run.get("status") == "failed":
        typer.echo(f"[err] run {run.get('job_id')} failed: {run.get('error')}", err=True)
    elif run.get("status") == "done":
        _print_route_compare_result(run)
        typer.echo("")
        typer.echo("source: server")
    else:
        typer.echo(f"run {run.get('job_id')} is {run.get('status')}; check again later with --job {run.get('job_id')}")
    if run.get("status") == "failed":
        raise typer.Exit(1)


@app.command("web-journeys", rich_help_panel=_SECTION_USAGE)
def web_journeys(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d"),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Show web-chat journey timings measured in the browser.

    Client-measured web-chat journey timings: p50/p75/p95
    duration plus long-task and layout-shift figures per journey
    (chat_load/chat_new/chat_open/chat_first_token). Postgres-backed
    instances only (typed 501 otherwise — see docs/migrations.md).
    """
    if window not in ("1d", "7d", "30d"):
        typer.echo(f"[err] window must be 1d|7d|30d, got {window!r}", err=True)
        raise typer.Exit(1)

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/web-journeys", params={"window": window})
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "web-journeys")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    typer.echo(f"Web-chat journey timings — window {data.get('window', window)}")
    journeys = data.get("journeys") or []
    if not journeys:
        typer.echo("  (no web-journey samples recorded in this window)")
    else:
        typer.echo("")
        typer.echo(
            f"  {'journey':<20} {'n':>6} {'p50 ms':>9} {'p75 ms':>9} {'p95 ms':>9} "
            f"{'lt mean':>8} {'lt p95':>8} {'cls p75':>8}"
        )
        for j in journeys:

            def _fmt(v):
                return f"{v:.1f}" if isinstance(v, (int, float)) else "n/a"

            typer.echo(
                f"  {str(j.get('journey') or '-')[:19]:<20} {j.get('n', 0):>6} "
                f"{_fmt(j.get('p50_ms')):>9} {_fmt(j.get('p75_ms')):>9} {_fmt(j.get('p95_ms')):>9} "
                f"{_fmt(j.get('long_tasks_mean')):>8} {_fmt(j.get('long_task_ms_p95')):>8} "
                f"{_fmt(j.get('layout_shift_p75')):>8}"
            )
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@app.command("web-events", rich_help_panel=_SECTION_USAGE)
def web_events(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d"),
    user: str | None = typer.Option(None, "--user", help="Email or user id: also show that person's timeline."),
    limit: int = typer.Option(20, "--limit", help="Rows per list (1-200)."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of tables."),
):
    """Show what people did in the browser.

    Busiest pages, where visits ended, errors, actions and page load times,
    and with --user that person's timeline, newest first. Postgres-backed
    instances only (typed 501 otherwise).
    """
    if window not in ("1d", "7d", "30d"):
        typer.echo(f"[err] window must be 1d|7d|30d, got {window!r}", err=True)
        raise typer.Exit(1)

    params: dict = {"window": window, "limit": limit}
    if user:
        params["user"] = user
    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/web-events", params=params)
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "web-events")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    def _ms(v):
        return f"{v:.0f}" if isinstance(v, (int, float)) else "n/a"

    typer.echo(f"Browser activity — window {data.get('window', window)}")
    sections = [
        (
            "Pages viewed",
            "pages",
            "route",
            ("views", "users"),
            lambda r: f"median time {_ms(r.get('median_time_ms'))} ms",
        ),
        ("Where visits ended", "exits", "route", ("visits", "users"), lambda r: ""),
        (
            "Errors",
            "errors",
            "message",
            ("count", "users"),
            lambda r: f"{r.get('kind') or '-'} {r.get('status') or ''} on {r.get('route')}",
        ),
        (
            "Actions",
            "actions",
            "target",
            ("count", "users"),
            lambda r: f"{r.get('action')} on {r.get('route')}",
        ),
        (
            "Page load",
            "load",
            "route",
            ("n",),
            lambda r: f"p50 {_ms(r.get('p50_ms'))} ms, p95 {_ms(r.get('p95_ms'))} ms",
        ),
    ]
    for title, key, label, counts, extra in sections:
        rows = data.get(key) or []
        typer.echo("")
        typer.echo(f"{title}:")
        if not rows:
            typer.echo("  (none)")
            continue
        for r in rows:
            nums = " ".join(f"{c} {r.get(c, 0)}" for c in counts)
            typer.echo(f"  {terminal_plain(r.get(label) or '-')[:60]:<60} {nums}  {terminal_plain(extra(r))}".rstrip())

    target = data.get("user")
    if target:
        typer.echo("")
        typer.echo(f"Timeline of {terminal_plain(target.get('email') or target.get('id'))} (newest first):")
        timeline = data.get("timeline") or []
        if not timeline:
            typer.echo("  (no events in this window)")
        for ev in timeline:
            what = terminal_plain(" ".join(str(x) for x in (ev.get("name"), ev.get("detail")) if x))
            dur = f" {_ms(ev.get('duration_ms'))} ms" if ev.get("duration_ms") is not None else ""
            path = terminal_plain(ev.get("path"))
            typer.echo(f"  {ev.get('recorded_at')}  {terminal_plain(ev.get('kind')):<9} {path}  {what}{dur}".rstrip())
    for note in data.get("notes") or []:
        typer.echo("")
        typer.echo(f"  note: {note}")


@app.command("llm-calls", rich_help_panel=_SECTION_USAGE)
def llm_calls(
    session_id: str | None = typer.Option(None, "--session-id"),
    turn_id: str | None = typer.Option(None, "--turn-id"),
    job_id: str | None = typer.Option(None, "--job-id"),
    user_id: str | None = typer.Option(None, "--user-id"),
    limit: int = typer.Option(50, "--limit", help="Max rows to show."),
    before: str | None = typer.Option(None, "--before", help="ISO cursor — fetch rows older than this."),
    before_id: str | None = typer.Option(
        None, "--before-id", help="Row-id tiebreaker for --before; pass the previous page's next_before_id."
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Detail rows for one session/turn/job/user from the LLM call ledger.

    One of --session-id, --turn-id, --job-id, --user-id is required — this
    is a drill-down into ONE unit of work, never an unbounded dump of every
    call the instance ever made.
    """
    if not any([session_id, turn_id, job_id, user_id]):
        typer.echo("[err] one of --session-id, --turn-id, --job-id, --user-id is required", err=True)
        raise typer.Exit(1)

    params: dict = {"limit": limit}
    if session_id:
        params["session_id"] = session_id
    if turn_id:
        params["turn_id"] = turn_id
    if job_id:
        params["job_id"] = job_id
    if user_id:
        params["user_id"] = user_id
    if before:
        params["before"] = before
    if before_id:
        params["before_id"] = before_id

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/llm-calls", params=params)
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "llm-calls")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    rows = data.get("rows") or []
    if not rows:
        typer.echo("  no calls recorded for that id — is this instance Postgres-backed? see docs/observability.md")
    else:
        typer.echo(
            f"  {'time':<26} {'kind':<11} {'workload':<12} {'purpose':<18} {'model':<22} "
            f"{'in':>8} {'out':>7} {'cache rd':>9} {'cost':>9}  status"
        )
        for row in rows:
            model = row.get("model_response") or row.get("model_requested") or "-"
            typer.echo(
                f"  {str(row.get('created_at') or '')[:25]:<26} {str(row.get('kind') or '-')[:10]:<11} "
                f"{str(row.get('workload') or '-')[:11]:<12} {str(row.get('purpose') or '-')[:17]:<18} "
                f"{str(model)[:21]:<22} {row.get('input_tokens', 0):>8,} {row.get('output_tokens', 0):>7,} "
                f"{row.get('cache_read_tokens', 0):>9,} ${row.get('cost_usd', 0):>8.4f}  {row.get('status', '-')}"
            )
        if data.get("next_before"):
            next_before_id = data.get("next_before_id")
            cursor_hint = f"--before {data['next_before']}"
            if next_before_id:
                cursor_hint += f" --before-id {next_before_id}"
            typer.echo(f"  more available — rerun with {cursor_hint}")
    for note in data.get("notes") or []:
        typer.echo(f"  note: {note}")


@app.command("feedback", rich_help_panel=_SECTION_USAGE)
def feedback(
    window: str = typer.Option("7d", "--window", help="1d|7d|30d|all"),
    verdict: str | None = typer.Option(None, "--verdict", help="up|down"),
    limit: int = typer.Option(50, "--limit", help="Max rows to show."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a table."),
):
    """Show chat-turn thumbs feedback; the table hides comment text.

    Chat-turn thumbs feedback — never prints the comment text in the
    table (use --json for that); the table shows only its length."""
    if window not in ("1d", "7d", "30d", "all"):
        typer.echo(f"[err] window must be 1d|7d|30d|all, got {window!r}", err=True)
        raise typer.Exit(1)
    if verdict is not None and verdict not in ("up", "down"):
        typer.echo(f"[err] verdict must be up|down, got {verdict!r}", err=True)
        raise typer.Exit(1)

    params: dict = {"window": window, "limit": limit}
    if verdict:
        params["verdict"] = verdict

    client = get_client(timeout=60)
    try:
        resp = client.get("/api/admin/telemetry/feedback", params=params)
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    _handle_llm_error(resp, "feedback")
    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2, default=str))
        return

    rows = data.get("rows") or []
    if not rows:
        typer.echo(
            "  no feedback recorded in this window — is this instance Postgres-backed? see docs/observability.md"
        )
        return
    typer.echo(f"  {'time':<26} {'session':<20} {'turn':<20} {'user':<24} {'verdict':<8} comment")
    for row in rows:
        comment = row.get("comment") or ""
        comment_label = f"{len(comment)} chars" if comment else "-"
        typer.echo(
            f"  {str(row.get('created_at') or '')[:25]:<26} {str(row.get('session_id') or '-')[:19]:<20} "
            f"{str(row.get('turn_id') or '-')[:19]:<20} {str(row.get('user_id') or '-')[:23]:<24} "
            f"{row.get('verdict', '-'):<8} {comment_label}"
        )


@app.command(rich_help_panel=_SECTION_MAINTENANCE)
def reprocess():
    """Force re-extraction of all sessions for the usage processor."""
    client = get_client(timeout=60)
    try:
        resp = client.post("/api/admin/telemetry/reprocess")
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    if resp.status_code == 401:
        typer.echo("[err] authentication required", err=True)
        raise typer.Exit(1)
    if resp.status_code == 403:
        typer.echo("[err] admin only", err=True)
        raise typer.Exit(1)
    if resp.status_code >= 400:
        typer.echo(f"[err] {resp.status_code}: {resp.text}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    typer.echo("Reprocess scheduled — UsageProcessor will re-extract on next scheduler tick.")
    for k, v in data.get("deleted", {}).items():
        typer.echo(f"  deleted {k}: {v}")


@app.command(rich_help_panel=_SECTION_MAINTENANCE)
def prune(
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of summary."),
):
    """Prune usage_events older than the server's retention window.

    The window is USAGE_EVENTS_RETENTION_DAYS or retention.usage_events_days on the server. On the DuckDB
    app-state backend one run deletes at most a fixed batch, oldest first: run it again to continue, or
    let the daily job do it.
    """
    client = get_client(timeout=60)
    try:
        resp = client.post("/api/admin/telemetry/prune")
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1) from e
    if resp.status_code == 401:
        typer.echo("[err] authentication required", err=True)
        raise typer.Exit(1)
    if resp.status_code == 403:
        typer.echo("[err] admin only", err=True)
        raise typer.Exit(1)
    if resp.status_code >= 400:
        typer.echo(f"[err] {resp.status_code}: {resp.text}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2))
        return
    if data.get("status") == "skipped":
        typer.echo(f"Skipped: {data.get('reason')}")
    else:
        typer.echo(
            f"Pruned {data['deleted']} events older than {data['retention_days']} days; {data['remaining']} remain."
        )
        if data.get("capped"):
            typer.echo(
                "This run was capped at its per-run limit (DuckDB app-state backend); there may be more. "
                "Run it again to continue, or wait for the daily job."
            )


_OTLP_HEADERS_PATH = "/api/admin/observability/otlp-headers"


def _read_otlp_headers_value() -> str:
    """The headers value for `otlp-headers set`, never a command argument:
    argv is visible to every process on the box and to the shell history.
    Hidden prompt on a terminal, one line from stdin when piped."""
    if sys.stdin.isatty():
        return typer.prompt("Auth headers (k1=v1,k2=v2)", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@app.command("otlp-headers", rich_help_panel=_SECTION_TRACES)
def otlp_headers(
    action: str = typer.Argument(..., help="set | clear | status"),
):
    """Set, clear or check the trace collector's auth headers.

    The OTLP trace collector's auth headers, a write-only vault secret —
    `PUT`/`DELETE`/`GET /api/admin/observability/otlp-headers`. The endpoint
    itself is `observability.otlp.endpoint` in /admin/server-config."""
    if action == "set":
        value = _read_otlp_headers_value()
        if not value:
            typer.echo("[err] no headers value provided", err=True)
            raise typer.Exit(2)
        resp = api_put(_OTLP_HEADERS_PATH, json={"value": value})
        _handle_error(resp, "otlp-headers set")
        typer.echo("OTLP headers set")
    elif action == "clear":
        resp = api_delete(_OTLP_HEADERS_PATH)
        _handle_error(resp, "otlp-headers clear")
        typer.echo("OTLP headers cleared")
    elif action == "status":
        resp = api_get(_OTLP_HEADERS_PATH)
        _handle_error(resp, "otlp-headers status")
        typer.echo(f"has_value={resp.json().get('has_value')}")
    else:
        typer.echo("[err] action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


@app.command("otlp-test", rich_help_panel=_SECTION_TRACES)
def otlp_test(
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of summary."),
):
    """Send one test span to the trace collector now.

    Send one synthetic span to the OTLP trace collector now, with the vault
    headers — `POST /api/admin/observability/otlp-test`. Exits 1 when the
    collector did not accept it."""
    resp = api_post("/api/admin/observability/otlp-test")
    _handle_error(resp, "otlp-test")
    data = resp.json()
    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2))
    elif data.get("ok"):
        typer.echo(
            f"OK: {data.get('endpoint_host')} accepted the test span (HTTP {data.get('status_code')}, {data.get('duration_ms')} ms)"
        )
    else:
        typer.echo(f"FAILED: {data.get('error')}", err=True)
    if not data.get("ok"):
        raise typer.Exit(1)


@app.command("otlp-status", rich_help_panel=_SECTION_TRACES)
def otlp_status(
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON instead of summary."),
):
    """Show where trace export goes and the effective content-export policy.

    Where OTLP trace export goes and the effective content-export policy
    (read-only; it changes in instance.yaml) — `GET /api/admin/observability/otlp-status`."""
    resp = api_get("/api/admin/observability/otlp-status")
    _handle_error(resp, "otlp-status")
    data = resp.json()
    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(
        f"source={data.get('source')} endpoint_host={data.get('endpoint_host')} "
        f"endpoint_refused={data.get('endpoint_refused')} endpoint_pinned={data.get('endpoint_pinned')} "
        f"headers_set={data.get('headers_set')} "
        f"headers_valid={data.get('headers_valid')}"
    )
    ce = data.get("content_export") or {}
    typer.echo(
        f"content_export: mode={ce.get('mode')} requested_mode={ce.get('requested_mode')} "
        f"placement={ce.get('placement') or '-'} approved_by={ce.get('approved_by') or '-'} "
        f"approved_at={ce.get('approved_at') or '-'} basis_recorded={ce.get('basis_recorded')} "
        f"workloads={','.join(ce.get('workloads') or []) or 'all'}"
    )
    for warning in ce.get("warnings") or []:
        typer.echo(f"warning: {warning}")


_IDENTITIES_PATH = "/api/admin/telemetry/identities"


def _error_code(resp) -> str | None:
    detail = error_detail_object(resp)
    return detail.get("code") if isinstance(detail, dict) else None


def _identity_error(resp, context: str) -> None:
    if resp.status_code == 404:
        code = _error_code(resp)
        if code == "identity_hints_disabled":
            typer.echo("[err] identity hints are not switched on on this server", err=True)
            raise typer.Exit(1)
        if code == "identity_paging_disabled":
            typer.echo(
                "[err] identity paging is not switched on on this server (features.telemetry_identity_paging)",
                err=True,
            )
            raise typer.Exit(1)
        if code == "identity_not_found":
            typer.echo(
                "[err] identity not found — list ids with `agnes admin telemetry identities`",
                err=True,
            )
            raise typer.Exit(1)
        if code == "user_not_found":
            typer.echo(
                "[err] user not found — pass an existing account e-mail or user id",
                err=True,
            )
            raise typer.Exit(1)
    if resp.status_code == 503 and _error_code(resp) == "identity_claims_timeout":
        typer.echo(
            "[err] reading this identity's stored telemetry timed out or was cancelled on the server; retry later "
            "(limits: session_telemetry.claims_statement_timeout_s, session_telemetry.claims_read_timeout_s)",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code == 422:
        if _error_code(resp) == "user_not_assignable":
            typer.echo("[err] that account cannot own telemetry sessions — assign a human account", err=True)
            raise typer.Exit(1)
    _handle_llm_error(resp, context)


@app.command("ingest-status", rich_help_panel=_SECTION_SESSIONS)
def ingest_status(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of summary."),
):
    """Show the state of session telemetry ingest.

    Show session telemetry ingest: last batch, counts, unassigned and claimed sessions, identities, the inbox of batches stored but not yet processed.
    """
    resp = api_get("/api/admin/telemetry/ingest")
    _identity_error(resp, "telemetry ingest-status")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    typer.echo(f"last batch: {data.get('last_received_at') or 'never'}")
    typer.echo(
        f"sessions: {data['sessions']['total']} ({data['sessions']['last_24h']} in 24 h), "
        f"unassigned {data['unassigned_sessions']}, claimed {data['claimed_sessions']}"
    )
    typer.echo(f"identities: {data['identities']['total']} ({data['identities']['unassigned']} unassigned)")
    inbox = data.get("inbox")
    if inbox is not None:
        typer.echo(f"store-first ingest: {'on' if data.get('store_first') else 'off'}")
        oldest = inbox.get("oldest_pending_age_seconds")
        waiting = f", oldest waiting {oldest:.0f} s" if oldest is not None else ""
        typer.echo(f"telemetry inbox: {inbox['pending_rows']} pending ({inbox['pending_bytes']} bytes){waiting}")
        failed = inbox.get("failed") or {}
        if failed:
            typer.echo(
                "telemetry inbox failed: " + ", ".join(f"{reason} {count}" for reason, count in sorted(failed.items()))
            )


@app.command("required", rich_help_panel=_SECTION_SESSIONS)
def required(
    stale_after_days: int = typer.Option(
        7, "--stale-after-days", min=1, max=365, help="A member whose last session is older than this is stale."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of summary."),
):
    """Show who must send session telemetry and whose last session is stale.

    Who must send session telemetry (session_telemetry.required_for_groups) and whose last session is stale.
    """
    resp = api_get("/api/admin/telemetry/required", params={"stale_after_days": stale_after_days})
    _handle_error(resp, "telemetry required")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    if not data["groups"]:
        typer.echo("no group is required to send session telemetry (session_telemetry.required_for_groups is empty)")
        return
    for group in data["groups"]:
        state = f"{group['members']} member(s)" if group["found"] else "not found on this instance"
        shown = group["name"] if group.get("label") in (None, group["name"]) else f"{group['label']} ({group['name']})"
        typer.echo(f"group {shown}: {state}")
    typer.echo(
        f"members: {len(data['members'])}, stale (no session in {data['stale_after_days']} days): {data['stale_members']}"
    )
    for member in data["members"]:
        mark = "!" if member["stale"] else " "
        token = "token" if member["telemetry_token"] else "no token"
        typer.echo(f"{mark} {member['email']:<40} last session {member['last_telemetry_at'] or 'never'}  {token}")


@app.command("quiet", rich_help_panel=_SECTION_SESSIONS)
def quiet(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a list.")):
    """Show whose sessions arrive but whose session telemetry stopped arriving.

    People with a telemetry token who had a Claude Code or Codex session that ran
    within the quiet window uploaded while none of their telemetry arrived in it. The window is session_telemetry.quiet_after_hours.
    """
    resp = api_get("/api/admin/telemetry/quiet")
    if resp.status_code == 404:
        typer.echo("[err] quiet telemetry is not switched on on this server", err=True)
        raise typer.Exit(1)
    _handle_error(resp, "telemetry quiet")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    hours = data["quiet_after_hours"]
    typer.echo(
        f"telemetry token holders: {data['token_holders']}, gone quiet (sessions uploaded, no telemetry in {hours} h): "
        f"{len(data['members'])}"
    )
    for member in data["members"]:
        active = member["last_upload_at"] or "unknown"
        typer.echo(
            f"! {member['email']:<40} last received {member['last_received_at'] or 'none retained'}  last session uploaded {active}"
        )


_HEALTH_WINDOWS = ("1h", "24h", "7d", "30d")


def _ms(value) -> str:
    if value is None:
        return "-"
    return f"{value / 1000:g} s" if value >= 1000 else f"{value} ms"


def _p95(timing: dict) -> str:
    if timing["p95_ms"] is None:
        return "-"
    return f"over {_ms(timing['p95_ms'])}" if timing["p95_over"] else f"within {_ms(timing['p95_ms'])}"


def _health_lines(data: dict) -> list[str]:
    verdict, requests, headroom = data["verdict"], data["requests"], data["headroom"]
    freshness, coverage = data["freshness"], data["coverage"]
    period = data["period"]
    lines = [
        f"telemetry health, last {data['window']} ({period['since']} to {period['until']}, UTC)",
        f"verdict: {verdict['state']} (loss measured: {'yes' if verdict['loss_measured'] else 'no'})",
        f"  {verdict['headline']} {verdict['detail']}",
    ]
    lines += [
        f"  - {item['text']}: {item['count']:,}" if item["count"] else f"  - {item['text']}"
        for item in verdict["evidence"]
    ]
    outcomes = ", ".join(f"{row['outcome']} {row['requests']:,}" for row in requests["by_outcome"]) or "none"
    lines.append(f"requests: {requests['total']:,} ({outcomes})")
    ledger = data["ledger"]
    if not ledger["covers_period"]:
        lines.append(
            f"  counting since {ledger['counting_since'] or 'no request yet'}; earlier minutes are not covered"
        )
    rate, utilisation, week = headroom["requests_per_minute"], headroom["utilisation"], headroom["week"]
    lines += [
        f"headroom: {headroom['slots_per_process']} slots per process, wait limit {_ms(headroom['wait_limit_ms'])}",
        (
            f"  slot utilisation peak {utilisation['peak']:.0%}, busy answers {headroom['busy_share']:.1%}, "
            f"minutes close to the limit {headroom['hot_minutes']}"
        ),
        (
            f"  slot wait {_p95(headroom['wait'])} (p95), max {_ms(headroom['wait']['max_ms'])}; "
            f"ingest {_p95(headroom['ingest'])} (p95), max {_ms(headroom['ingest']['max_ms'])}"
        ),
        (
            f"  database lock waits: peak {headroom['lock_waits']['peak_waiters']} backend(s) waiting, "
            f"longest {_ms(headroom['lock_waits']['longest_ms'])}, in {headroom['lock_waits']['minutes']} minute(s)"
        ),
        (
            f"  requests per minute: mean {rate['mean']}, peak {rate['peak']}; "
            f"7-day peak {week['requests_per_minute_peak']}, slot utilisation {week['utilisation_peak']:.0%}"
        ),
        (
            f"reports: {freshness['sessions_behind']:,} session(s) received but not yet in the reports; "
            f"they include everything received until {freshness['reports_current_until']}"
        ),
        (
            f"  projection jobs queued {freshness['queued_jobs']}, running {freshness['running_jobs']}, "
            f"overdue {freshness['overdue_seconds']} s, failed in the period {freshness['failed_jobs_in_period']}"
        ),
    ]
    required = coverage["required"]
    if not required["configured"]:
        lines.append(f"coverage: nobody is required to send ({required['setting']} is empty)")
    elif not required["people"]:
        lines.append(f"coverage: the required groups have no members ({required['setting']})")
    else:
        lines.append(
            f"coverage: {required['people']} required people, {required['sent']} sent in the period, "
            f"{required['never_sent']} never sent, {required['quiet']} sent earlier but not in the period"
        )
    senders, nobody = coverage["senders"], coverage["sessions_without_account"]
    lines += [
        f"  {senders['sent']} people sent telemetry in the period, {senders['new_senders']} for the first time",
        (
            f"  {nobody['sessions_in_period']:,} session(s) in the period belong to no account "
            f"({nobody['sessions_total']:,} in all); assign them with `agnes admin telemetry identities --unassigned`"
        ),
    ]
    rejected = coverage["rejected"]
    reasons = ", ".join(f"{row['reason_text']} {row['requests']:,}" for row in rejected.get("by_reason", []))
    lines += [
        f"  requests refused as unauthorized, by reason: {reasons or 'none'}",
        (
            f"  {rejected['identified_requests']:,} of them came with a token the server knows, "
            f"{rejected['anonymous_requests']:,} with none it could read"
        ),
    ]
    for token in rejected["tokens"]:
        who = token["user_email"] or token["user_id"] or "unknown owner"
        name = token["token_name"] or token["token_id"] or "-"
        client = token.get("user_agent") or "no user agent"
        more = token.get("user_agents", 1) - 1
        client += f" and {more} more" if more > 0 else ""
        lines.append(
            f"  ! {who}  token {name}: {token['reason_text']} ({token['requests']:,} requests, client {client})"
        )
    lines.append("what this page cannot see:")
    lines += [f"  - {spot['title']}" for spot in data["blind_spots"]]
    return lines


@app.command("health", rich_help_panel=_SECTION_SESSIONS)
def health(
    window: str = typer.Option("24h", "--window", help="Period to cover: 1h, 24h, 7d or 30d."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a summary."),
):
    """Show whether session telemetry is being refused, kept up with and complete.

    The verdict, the receiver's refused requests, how close it is to its limit, how far the reports are behind and who is covered.
    Missing events are not measured yet, so a good verdict never means nothing was lost.
    """
    if window not in _HEALTH_WINDOWS:
        typer.echo(f"[err] --window must be one of {', '.join(_HEALTH_WINDOWS)}", err=True)
        raise typer.Exit(2)
    resp = api_get("/api/admin/telemetry/health", params={"window": window})
    if resp.status_code == 404:
        typer.echo("[err] telemetry health is not switched on on this server (features.telemetry_health)", err=True)
        raise typer.Exit(1)
    _handle_llm_error(resp, "telemetry health")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    for line in _health_lines(data):
        typer.echo(line)


_WORKER_LOAD_WINDOWS = ("15m", "1h", "6h", "24h")


def _worker_load_lines(data: dict) -> list[str]:
    period = data["period"]
    lines = [f"API worker load, last {data['window']} ({period['since']} to {period['until']}, UTC)", ""]
    lines.append("Routes by CPU time (requests, CPU ms on the event loop + in threads, mean and max wall ms):")
    for route in data["routes"]:
        lines.append(
            f"  {route['method']} {route['route']}: {route['requests']} requests, "
            f"{route['loop_cpu_ms_sum']:.0f} + {route['thread_cpu_ms_sum']:.0f} ms CPU, "
            f"wall mean {route['wall_ms_mean']:.1f} ms, max {route['wall_ms_max']:.0f} ms"
        )
    if not data["routes"]:
        lines.append("  no requests were measured in this period")
    lines.append("")
    lines.append("Server processes:")
    for worker in data["workers"]:
        lines.append(
            f"  {worker['replica']}: loop lag mean {worker['lag_ms_mean']:.1f} ms, max {worker['lag_ms_max']:.0f} ms; "
            f"CPU {worker['process_cpu_ms']:.0f} ms, not attributed {worker['unattributed_cpu_ms']:.0f} ms; "
            f"database pool {worker['pool_waits']} of "
            f"{worker['pool_acquires'] + worker['pool_timeouts']} attempts waited, "
            f"longest {worker['pool_wait_ms_max']:.0f} ms, {worker['pool_timeouts']} timed out, "
            f"up to {worker['pool_in_use_max']} of "
            f"{'unlimited' if worker['pool_capacity'] < 0 else worker['pool_capacity']} connections in use"
        )
    if not data["workers"]:
        lines.append("  no server process reported in this period")
    lines.append("")
    lines.append("source: server")
    return lines


@app.command("worker-load", rich_help_panel=_SECTION_SESSIONS)
def worker_load(
    window: str = typer.Option("1h", "--window", help="Period to cover: 15m, 1h, 6h or 24h."),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum routes."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a summary."),
):
    """Show which routes use the server's CPU and how loaded each process is.

    Per route: requests, wall time and CPU time. Per server process: event-loop lag, CPU not attributed to a route, and waits for a database connection.
    Server-only: the server's own processes record these numbers and they are never pulled locally.
    """
    if window not in _WORKER_LOAD_WINDOWS:
        typer.echo(f"[err] --window must be one of {', '.join(_WORKER_LOAD_WINDOWS)}", err=True)
        raise typer.Exit(2)
    resp = api_get("/api/admin/telemetry/worker-load", params={"window": window, "limit": limit})
    if resp.status_code == 404:
        typer.echo(
            "[err] worker load metrics are not switched on on this server (features.worker_load_metrics)", err=True
        )
        raise typer.Exit(1)
    _handle_llm_error(resp, "worker load")
    data = {**resp.json(), "origin": "server"}
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    for line in _worker_load_lines(data):
        typer.echo(line)


@app.command("identities", rich_help_panel=_SECTION_SESSIONS)
def identities(
    unassigned: bool = typer.Option(False, "--unassigned", help="Only identities without an account."),
    with_unassigned_sessions: bool = typer.Option(
        False,
        "--with-unassigned-sessions",
        help="Only identities with unassigned sessions, most first (needs identity paging on the server).",
    ),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="Rows per page."),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from the cursor a previous page printed."),
    follow: bool = typer.Option(False, "--all", help="Follow the cursor to the last page."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a list."),
):
    """List client identities seen through shared tokens.

    Client identities are server app-state and are never pulled locally, so
    there is no --scope.
    """
    params: dict = {"unassigned": unassigned, "limit": limit}
    if with_unassigned_sessions:
        params["with_unassigned_sessions"] = True
    if cursor:
        params["cursor"] = cursor
    rows: list[dict] = []
    while True:
        resp = api_get(_IDENTITIES_PATH, params=params)
        _identity_error(resp, "telemetry identities")
        body = resp.json()
        if follow and body.get("total") is None:
            typer.echo("[err] --all needs identity paging on the server (features.telemetry_identity_paging)", err=True)
            raise typer.Exit(1)
        rows += body["identities"]
        if not (follow and body.get("next_cursor")):
            break
        params["cursor"] = body["next_cursor"]
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
    else:
        for r in rows:
            counts = f"{r.get('sessions', 0)} sessions"
            if r.get("unassigned_sessions") is not None:
                counts += f", {r['unassigned_sessions']} unassigned"
            typer.echo(f"{r['id']}  {r['kind']:8s} {r['value']}  -> {r.get('user_email') or 'unassigned'}  ({counts})")
            hint = "  ".join(
                f"{label} {r[field]}"
                for label, field in (("user.email", "hint_user_email"), ("agnes.user", "hint_agnes_user"))
                if r.get(field)
            )
            if hint:
                typer.echo(f"    hint: {hint}")
    if body.get("total") is not None:
        more = f"; next page: --cursor {body['next_cursor']}" if body.get("next_cursor") else ""
        typer.echo(f"{len(rows)} shown, {body['total']} match{more}", err=as_json)
    if not as_json:
        typer.echo("source: server")


@app.command("claims", rich_help_panel=_SECTION_SESSIONS)
def claims(
    identity_id: str = typer.Argument(..., help="Identity id, as agnes admin telemetry identities lists it"),
    limit: int = typer.Option(20, "--limit", min=1, max=50, help="Latest stored batches to read."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a list."),
):
    """Show what an identity's stored telemetry says about who sent it.

    Telemetry batches are stored on the server and never pulled locally, so
    there is no --scope. Needs the telemetry_identity_hints switch and a
    Postgres-backed instance.
    """
    resp = api_get(f"{_IDENTITIES_PATH}/{quote(identity_id, safe='')}/claims", params={"limit": limit})
    _identity_error(resp, "telemetry claims")
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    if not data["batches"]:
        state = "past retention" if data["past_retention"] else "none found through its latest sessions"
        typer.echo(
            f"no matching batches: this identity was last seen {data['last_seen_at']} and batches are kept "
            f"{data['retention_days']} days ({state})"
        )
        typer.echo("source: server")
        return
    for batch in data["batches"]:
        sent = (
            "no e-mail sent"
            if batch["no_email"]
            else f"agnes.user {', '.join(batch['agnes_users']) or '-'}  user.email {', '.join(batch['user_emails']) or '-'}"
        )
        typer.echo(
            f"{batch['received_at']}  {batch['signal']}  {sent}  service.name {', '.join(batch['service_names']) or '-'}  "
            f"os.type {', '.join(batch['os_types']) or '-'}"
        )
    typer.echo("source: server")


@app.command("assign", rich_help_panel=_SECTION_SESSIONS)
def assign(
    identity_id: str = typer.Argument(..., help="Identity id from `identities`"),
    user: str = typer.Argument(..., help="Account e-mail or user id"),
):
    """Assign a client identity to an account."""
    resp = api_put(f"{_IDENTITIES_PATH}/{quote(identity_id, safe='')}", json={"user": user})
    _identity_error(resp, "telemetry assign")
    typer.echo(f"assigned; {resp.json()['reowned_sessions']} sessions moved")


@app.command("unassign", rich_help_panel=_SECTION_SESSIONS)
def unassign(identity_id: str = typer.Argument(..., help="Identity id from `identities`")):
    """Remove a client identity's assignment."""
    resp = api_delete(f"{_IDENTITIES_PATH}/{quote(identity_id, safe='')}")
    _identity_error(resp, "telemetry unassign")
    typer.echo("unassigned")
