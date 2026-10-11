"""Admin commands for corporate memory — ``agnes admin memory ...``.

Mounted under the existing ``agnes admin`` Typer group. API/CLI parity is the
design rule (issue #62): every endpoint exposed by ``app/api/memory.py``'s
admin surface has a CLI counterpart here. Output defaults to a compact
human-readable form; pass ``--json`` for machine-friendly output.
"""

import json as _json
from typing import Optional

import typer

from cli.client import api_get, api_post, api_patch, error_detail_object
from cli.query_hints import volatile_count_lines

memory_admin_app = typer.Typer(
    help="Corporate memory admin operations (requires admin role)",
    no_args_is_help=True,
)

duplicates_app = typer.Typer(
    help="List and resolve duplicate-candidate hints",
    no_args_is_help=True,
)
memory_admin_app.add_typer(duplicates_app, name="duplicates")

signals_app = typer.Typer(help="List memory signals recorded by session analysis", no_args_is_help=True)
memory_admin_app.add_typer(signals_app, name="signals")

proposals_app = typer.Typer(help="Review memory proposals (rebuilt corporate memory)", no_args_is_help=True)
memory_admin_app.add_typer(proposals_app, name="proposals")

items_app = typer.Typer(help="Browse and retire memory items (rebuilt corporate memory)", no_args_is_help=True)
memory_admin_app.add_typer(items_app, name="items")

checks_app = typer.Typer(help="List and re-run memory checks (rebuilt corporate memory)", no_args_is_help=True)
memory_admin_app.add_typer(checks_app, name="checks")


def _plain_excerpt(value: object) -> str:
    """A note's own words, with nothing that can rewrite the admin's terminal.

    The excerpt is analyst-authored text echoed to a TTY. `click.echo` does not
    strip ANSI escapes when stdout is a terminal, so a crafted note could
    repaint or erase the warning line printed about it — the one line whose
    job is to be read. Control characters are dropped; the words are not
    touched. (Adversarial review of #1268.)
    """
    text = str(value or "")
    return "".join(ch for ch in text if ch == "\t" or (ch.isprintable() and ch not in "\r\n"))


def _fail(resp, what: str) -> None:
    """Print a CLI-friendly error and exit non-zero."""
    try:
        body = resp.json()
        detail = body.get("detail") or body.get("error") or resp.text
        msg = detail.get("error") or _json.dumps(detail) if isinstance(detail, dict) else detail
    except Exception:  # noqa: BLE001
        msg = resp.text
    typer.echo(f"Failed to {what}: {msg}", err=True)
    raise typer.Exit(1)


# ----- tree -----


@memory_admin_app.command("tree")
def tree(
    axis: str = typer.Option("domain", "--axis", help="domain | category | tag | audience"),
    status_filter: Optional[str] = typer.Option(None, "--status", help="Filter by status"),
    source_type: Optional[str] = typer.Option(None, "--source-type", help="Filter by source_type"),
    audience: Optional[str] = typer.Option(None, "--audience", help="Filter by audience value"),
    q: Optional[str] = typer.Option(None, "-q", "--query", help="Substring filter on title/content"),
    has_duplicate: bool = typer.Option(
        False, "--has-duplicate", help="Only items with unresolved duplicate-candidates"
    ),
    per_page: int = typer.Option(50, "--per-page", help="Groups per page"),
    page: int = typer.Option(1, "--page"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Group knowledge items by ``axis`` and apply chip filters."""
    params: dict = {"axis": axis, "page": page, "per_page": per_page}
    if status_filter:
        params["status_filter"] = status_filter
    if source_type:
        params["source_type"] = source_type
    if audience:
        params["audience"] = audience
    if q:
        params["q"] = q
    if has_duplicate:
        params["has_duplicate"] = "true"
    resp = api_get("/api/memory/tree", params=params)
    if resp.status_code != 200:
        _fail(resp, "list tree")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(f"axis={data['axis']}  groups={data['total_groups']}  items={data['total_items']}")
    for g in data.get("groups", []):
        typer.echo(f"  [{g['count']:>4}] {g['label']}")
        for item in g.get("items", [])[:5]:
            typer.echo(f"        - {item.get('title', '(untitled)')}  (id={item.get('id', '')[:12]})")
        if g["count"] > 5:
            typer.echo(f"        ... +{g['count'] - 5} more")


# ----- edit -----


@memory_admin_app.command("edit")
def edit(
    item_id: str = typer.Argument(..., help="Knowledge item id"),
    title: Optional[str] = typer.Option(None, "--title"),
    content: Optional[str] = typer.Option(None, "--content"),
    category: Optional[str] = typer.Option(None, "--category"),
    domain: Optional[str] = typer.Option(None, "--domain"),
    audience: Optional[str] = typer.Option(None, "--audience"),
    add_tag: list[str] = typer.Option([], "--add-tag", help="Tag to add (repeatable)"),
    remove_tag: list[str] = typer.Option([], "--remove-tag", help="Tag to remove (repeatable)"),
    set_tags: Optional[str] = typer.Option(
        None, "--set-tags", help="Comma-separated replacement set (overrides add/remove)"
    ),
    follow_up: list[str] = typer.Option(
        [], "--follow-up", help='Replace follow-ups (repeatable): "<prompt> @ <ref>, <ref>"'
    ),
    clear_follow_ups: bool = typer.Option(False, "--clear-follow-ups", help="Remove every follow-up"),
):
    """Patch a knowledge item — partial update.

    Follow-ups (``--follow-up``, repeatable) are the prompts the web chat
    offers as a memory chip under an answer that cites one of the refs;
    ``--clear-follow-ups`` removes them all. Postgres-only on the server.
    """
    body: dict = {}
    if title is not None:
        body["title"] = title
    if content is not None:
        body["content"] = content
    if category is not None:
        body["category"] = category
    if domain is not None:
        body["domain"] = domain
    if audience is not None:
        body["audience"] = audience

    # ``--set-tags`` is a hard replacement and goes through the PATCH path
    # alongside the other full-replacement fields.
    if set_tags is not None:
        body["tags"] = [t.strip() for t in set_tags.split(",") if t.strip()]

    # Follow-ups: the same `prompt @ ref, ref` line grammar as the admin
    # modal, parsed locally so a bad ref fails before any request.
    if clear_follow_ups:
        body["follow_ups"] = []
    elif follow_up:
        from src.next_actions import parse_follow_up_line

        try:
            body["follow_ups"] = [parse_follow_up_line(line) for line in follow_up]
        except ValueError as exc:
            typer.echo(f"--follow-up: {exc}", err=True)
            raise typer.Exit(2) from None

    nothing_to_do = not body and not add_tag and not remove_tag and set_tags is None
    if nothing_to_do:
        typer.echo(
            "Nothing to update — pass at least one --title/--content/--category/--domain/--audience/"
            "--add-tag/--remove-tag/--set-tags/--follow-up/--clear-follow-ups option.",
            err=True,
        )
        raise typer.Exit(2)

    updated_fields: list[str] = []
    if body:
        resp = api_patch(f"/api/memory/admin/{item_id}", json=body)
        if resp.status_code != 200:
            _fail(resp, "patch item")
        updated_fields.extend(resp.json().get("updated", []))

    # ``--add-tag`` / ``--remove-tag`` route through the bulk-update endpoint
    # so the merge-with-existing-tags step happens server-side. The previous
    # client-side GET-then-PATCH had a silent-data-loss bug when the item id
    # lived past page 1 of /api/memory: existing tags came back empty and got
    # overwritten by the partial set. The bulk-update endpoint accepts a
    # single-id array and supports tags_add / tags_remove natively.
    if (add_tag or remove_tag) and set_tags is None:
        updates: dict = {}
        if add_tag:
            updates["tags_add"] = list(add_tag)
        if remove_tag:
            updates["tags_remove"] = list(remove_tag)
        bulk_resp = api_post(
            "/api/memory/admin/bulk-update",
            json={"item_ids": [item_id], "updates": updates},
        )
        if bulk_resp.status_code != 200:
            _fail(bulk_resp, "update tags")
        body_b = bulk_resp.json()
        if item_id in (body_b.get("not_found") or []):
            typer.echo(f"Item not found: {item_id}", err=True)
            raise typer.Exit(1)
        if item_id in (body_b.get("errors") or {}):
            typer.echo(f"Failed to update tags: {body_b['errors'][item_id]}", err=True)
            raise typer.Exit(1)
        updated_fields.append("tags")

    typer.echo(f"Updated {item_id}: {', '.join(updated_fields)}")


# ----- bulk-edit -----


@memory_admin_app.command("bulk-edit")
def bulk_edit(
    ids: str = typer.Option(..., "--ids", help="Comma-separated knowledge item ids"),
    category: Optional[str] = typer.Option(None, "--category"),
    domain: Optional[str] = typer.Option(None, "--domain"),
    audience: Optional[str] = typer.Option(None, "--audience"),
    add_tag: list[str] = typer.Option([], "--add-tag"),
    remove_tag: list[str] = typer.Option([], "--remove-tag"),
):
    """Apply the same updates to many items in one call."""
    item_ids = [s.strip() for s in ids.split(",") if s.strip()]
    if not item_ids:
        typer.echo("No --ids provided.", err=True)
        raise typer.Exit(2)
    updates: dict = {}
    if category is not None:
        updates["category"] = category
    if domain is not None:
        updates["domain"] = domain
    if audience is not None:
        updates["audience"] = audience
    if add_tag:
        updates["tags_add"] = list(add_tag)
    if remove_tag:
        updates["tags_remove"] = list(remove_tag)
    if not updates:
        typer.echo("Nothing to update — pass at least one mutation option.", err=True)
        raise typer.Exit(2)
    resp = api_post(
        "/api/memory/admin/bulk-update",
        json={"item_ids": item_ids, "updates": updates},
    )
    if resp.status_code != 200:
        _fail(resp, "bulk-update")
    body = resp.json()
    typer.echo(
        f"Updated: {len(body.get('updated', []))}  "
        f"Not found: {len(body.get('not_found', []))}  "
        f"Errors: {len(body.get('errors', {}))}"
    )
    for item_id, msg in (body.get("errors") or {}).items():
        typer.echo(f"  ! {item_id}: {msg}")


# ----- lifecycle moderation (approve / reject / revoke / require) -----


def _echo_delivery_warnings(data: dict) -> None:
    """Report items whose text an agent will read as an instruction.

    Approve and mandate put an item into ``.claude/rules/`` on every analyst's
    laptop, where Claude Code loads it as a project rule rather than as
    reference material. A batch of ids on the command line is the path where
    nobody read the content first, so the consequence is stated here rather
    than only on the review page. Advisory — the action already happened and
    the exit code is unaffected.
    """
    by_item = data.get("delivery_warnings") or {}
    if not by_item:
        return
    typer.echo("", err=True)
    typer.echo(
        f"warning: {len(by_item)} item(s) carry text an agent will read as an instruction:",
        err=True,
    )
    # Group by excerpt, not by finding: one sentence commonly trips several
    # patterns at once ("type /exit and rerun claude … recaps disabled in
    # /config" matches all three), and printing it once per kind made a single
    # flagged sentence look like three separate problems. Seen on a live run.
    for item_id, findings in by_item.items():
        kinds_by_excerpt: dict[str, list[str]] = {}
        for f in findings:
            excerpt = _plain_excerpt(f.get("excerpt"))
            kind = str(f.get("kind") or "")
            kinds = kinds_by_excerpt.setdefault(excerpt, [])
            if kind not in kinds:
                kinds.append(kind)
        for excerpt, kinds in kinds_by_excerpt.items():
            typer.echo(f"  {item_id} [{', '.join(kinds)}] {excerpt}", err=True)
    notice = data.get("delivery_notice")
    if notice:
        typer.echo(f"{notice}", err=True)
    typer.echo(
        "Edit the wording or revoke the item if that is not what you intended "
        "(`agnes admin memory edit <id> --content …`, `agnes admin memory revoke <id>`).",
        err=True,
    )


def _moderate(
    action: str,
    item_ids: list[str],
    *,
    label: Optional[str] = None,
    reason: Optional[str] = None,
    audience: Optional[str] = None,
    as_json: bool = False,
    lookup_hint: str = "`agnes admin memory tree`",
) -> None:
    """Drive ``POST /api/memory/admin/batch`` for a governance action.

    Status transitions deliberately do NOT ride the generic ``edit`` /
    ``bulk-edit`` paths — the API allowlist excludes ``status`` so every
    lifecycle change goes through the dedicated governance endpoints and
    their ``corporate_memory.<action>`` audit rows.

    ``lookup_hint`` is the "not found" recovery suggestion — approve/reject
    act on the pending queue so they point at ``--status pending``; revoke/
    require act on already-approved items where that filter would never
    surface the id, so they keep the unfiltered listing.
    """
    label = label or action
    body: dict = {"item_ids": item_ids, "action": action}
    if reason is not None:
        body["reason"] = reason
    if audience is not None:
        body["audience"] = audience
    resp = api_post("/api/memory/admin/batch", json=body)
    if resp.status_code != 200:
        _fail(resp, label)
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
    else:
        for item_id in data.get("success") or []:
            typer.echo(f"{label}: {item_id}")
        _echo_delivery_warnings(data)
    not_found = data.get("not_found") or []
    if not_found:
        typer.echo(
            f"Not found: {', '.join(not_found)} — list ids with {lookup_hint}.",
            err=True,
        )
        raise typer.Exit(1)


@memory_admin_app.command("approve")
def approve(
    item_ids: list[str] = typer.Argument(..., help="Knowledge item id(s)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Approve item(s) — status → approved."""
    _moderate(
        "approve",
        list(item_ids),
        as_json=as_json,
        lookup_hint="`agnes admin memory tree --status pending`",
    )


@memory_admin_app.command("reject")
def reject(
    item_ids: list[str] = typer.Argument(..., help="Knowledge item id(s)"),
    reason: Optional[str] = typer.Option(None, "--reason", help="Recorded in the audit row"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Reject item(s) — status → rejected."""
    _moderate(
        "reject",
        list(item_ids),
        reason=reason,
        as_json=as_json,
        lookup_hint="`agnes admin memory tree --status pending`",
    )


@memory_admin_app.command("revoke")
def revoke(
    item_ids: list[str] = typer.Argument(..., help="Knowledge item id(s)"),
    reason: Optional[str] = typer.Option(None, "--reason", help="Recorded in the audit row"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Revoke previously-approved item(s) — status → revoked."""
    _moderate("revoke", list(item_ids), reason=reason, as_json=as_json)


@memory_admin_app.command("require")
def require(
    item_ids: list[str] = typer.Argument(..., help="Knowledge item id(s)"),
    audience: Optional[str] = typer.Option(None, "--audience", help="Audience to set alongside the flag"),
    reason: Optional[str] = typer.Option(None, "--reason", help="Recorded in the audit row"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mark item(s) as required reading (``is_required`` = TRUE)."""
    # The batch endpoint spells this action ``mandate`` (pre-v49 name); the
    # CLI surfaces the v49 "required tier" vocabulary.
    _moderate("mandate", list(item_ids), label="require", reason=reason, audience=audience, as_json=as_json)


@memory_admin_app.command("unrequire")
def unrequire(
    item_ids: list[str] = typer.Argument(..., help="Knowledge item id(s)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Demote item(s) from required reading (``is_required`` = FALSE)."""
    # No batch analogue exists server-side — mark-unmandatory is per-item.
    results: dict = {"success": [], "not_found": []}
    for item_id in item_ids:
        resp = api_post(f"/api/memory/items/{item_id}/mark-unmandatory")
        if resp.status_code == 200:
            results["success"].append(item_id)
        elif resp.status_code == 404:
            results["not_found"].append(item_id)
        else:
            # The per-item fan-out has no server-side rollback: items that
            # already returned 200 are demoted for good. Surface the partial
            # results before aborting so the user isn't misled into thinking
            # nothing changed (Devin Review on #1091) — mirrors _moderate,
            # which reports success and not_found together from its atomic
            # batch response. Under --json keep stdout parseable: emit the
            # same results dict as the completion path (incl. not_found);
            # the warning and _fail detail go to stderr either way.
            if as_json:
                typer.echo(_json.dumps(results, indent=2))
            else:
                for done_id in results["success"]:
                    typer.echo(f"unrequire: {done_id}")
            if results["success"]:
                typer.echo(
                    "warn: the items reported as demoted above were applied before the error — "
                    "re-running is safe (idempotent).",
                    err=True,
                )
            _fail(resp, "unrequire")
    if as_json:
        typer.echo(_json.dumps(results, indent=2))
    else:
        for item_id in results["success"]:
            typer.echo(f"unrequire: {item_id}")
    if results["not_found"]:
        typer.echo(
            f"Not found: {', '.join(results['not_found'])} — list ids with `agnes admin memory tree`.",
            err=True,
        )
        raise typer.Exit(1)


# ----- stats -----


@memory_admin_app.command("stats")
def stats(as_json: bool = typer.Option(False, "--json")):
    """Knowledge-base aggregations including the new by_tag / by_audience."""
    resp = api_get("/api/memory/stats")
    if resp.status_code != 200:
        _fail(resp, "load stats")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(f"Total: {data.get('total', 0)}")
    typer.echo("By status:")
    for k, v in (data.get("by_status") or {}).items():
        typer.echo(f"  {k:>12}: {v}")
    typer.echo("By domain:")
    for k, v in (data.get("by_domain") or {}).items():
        typer.echo(f"  {k:>12}: {v}")
    typer.echo("By source_type:")
    for k, v in (data.get("by_source_type") or {}).items():
        typer.echo(f"  {k:>20}: {v}")
    typer.echo("By tag (top 10):")
    for k, v in list((data.get("by_tag") or {}).items())[:10]:
        typer.echo(f"  {k:>20}: {v}")
    typer.echo("By audience:")
    for k, v in (data.get("by_audience") or {}).items():
        typer.echo(f"  {k:>20}: {v}")


# ----- duplicates -----


@duplicates_app.command("list")
def duplicates_list(
    resolved: Optional[bool] = typer.Option(
        None,
        "--resolved/--unresolved",
        help="Filter by resolution state (omit both flags to fetch all)",
    ),
    limit: int = typer.Option(100, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List duplicate-candidate relations."""
    params: dict = {"limit": limit}
    # Only forward ``resolved`` when the user passed --resolved/--unresolved
    # explicitly. Omitting it lets the API return both states (the API treats
    # ``resolved=None`` as "no filter"). The API's own default is False, so
    # the no-flag CLI invocation now matches the bare ``GET`` against the API.
    if resolved is not None:
        params["resolved"] = "true" if resolved else "false"
    resp = api_get("/api/memory/admin/duplicate-candidates", params=params)
    if resp.status_code != 200:
        _fail(resp, "list duplicates")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    relations = data.get("relations", [])
    typer.echo(f"Duplicate candidates: {len(relations)}")
    for r in relations:
        a = r.get("item_a") or {}
        b = r.get("item_b") or {}
        score = r.get("score")
        score_str = f"{score:.2f}" if isinstance(score, (int, float)) else "?"
        typer.echo(
            f"  [{score_str}] {r['item_a_id'][:12]}={a.get('title', '?')[:60]!r} "
            f"<-> {r['item_b_id'][:12]}={b.get('title', '?')[:60]!r}"
        )


@duplicates_app.command("resolve")
def duplicates_resolve(
    item_a_id: str = typer.Argument(...),
    item_b_id: str = typer.Argument(...),
    as_: str = typer.Option(..., "--as", help="duplicate | different | dismissed"),
):
    """Resolve a duplicate-candidate pair."""
    resp = api_post(
        "/api/memory/admin/duplicate-candidates/resolve",
        params={"item_a_id": item_a_id, "item_b_id": item_b_id},
        json={"resolution": as_},
    )
    if resp.status_code != 200:
        _fail(resp, "resolve duplicate")
    typer.echo(f"Resolved {item_a_id} <-> {item_b_id} as '{as_}'.")


@signals_app.command("list")
def signals_list(
    kind: Optional[str] = typer.Option(
        None, "--kind", help="user_taught, user_corrected, source_gap or knowledge_missing"
    ),
    limit: int = typer.Option(50, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory signals, newest first."""
    params: dict = {"limit": limit}
    if kind:
        params["kind"] = kind
    resp = api_get("/api/memory/signals", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory signals")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    for signal in data.get("signals") or []:
        origin = signal.get("origin")
        origin_label = "explicit" if origin == "explicit_capture" else _plain_excerpt(origin or "session_analysis")
        unconfirmed = " (unconfirmed)" if signal.get("confirmed_by_user") is False else ""
        typer.echo(
            f"[{signal.get('signal_kind')}] {origin_label}{unconfirmed} {_plain_excerpt(signal.get('subject'))}"
            f" - {_plain_excerpt(signal.get('statement'))}"
            f" ({_plain_excerpt(signal.get('source'))}/{_plain_excerpt(signal.get('thread_id'))})"
        )
    counts = ", ".join(f"{k}: {v}" for k, v in (data.get("counts") or {}).items())
    typer.echo(f"Totals: {counts or 'none'}")


_PROPOSAL_TARGETS = ("memory", "semantic_model")


def _fail_volatile_count(resp) -> None:
    detail = error_detail_object(resp)
    if isinstance(detail, dict) and detail.get("error") == "volatile_count":
        for line in volatile_count_lines(detail.get("counts") or []):
            typer.echo(line, err=True)
        raise typer.Exit(1)


def _fail_verification_note(resp) -> None:
    detail = error_detail_object(resp)
    if isinstance(detail, dict) and detail.get("error") == "verification_note_required":
        typer.echo("Approving this finding needs a note on how it was verified: pass --note.", err=True)
        raise typer.Exit(1)


def _echo_json(payload) -> None:
    typer.echo(_json.dumps(payload, indent=2, default=str))


@proposals_app.command("list")
def proposals_list(
    status: Optional[str] = typer.Option(None, "--status", help="drafted, evaluating, unverified, verified, rejected or applied"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
    target: Optional[str] = typer.Option(None, "--target", help="memory or semantic_model"),
):
    """List memory proposals."""
    if target is not None and target not in _PROPOSAL_TARGETS:
        typer.echo(f"Unknown target {target!r} — expected one of {', '.join(_PROPOSAL_TARGETS)}", err=True)
        raise typer.Exit(2)
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    if target:
        params["target_kind"] = target
    resp = api_get("/api/memory/proposals", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory proposals")
    rows = resp.json()["proposals"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        semantic = row.get("semantic")
        label = _plain_excerpt(semantic["address"] if semantic else row["title"])
        typer.echo(
            f"{row['id']}  {row['status']:<10}  {row['action']:<16}  "
            f"users={row['support_distinct_users']}  {label}"
        )


@proposals_app.command("show")
def proposals_show(proposal_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one memory proposal with its evidence."""
    resp = api_get(f"/api/memory/proposals/{proposal_id}")
    if resp.status_code != 200:
        _fail(resp, "show memory proposal")
    row = resp.json()
    if as_json:
        _echo_json(row)
        return
    typer.echo(f"{row['id']}  {row['action']}  {row['status']}")
    typer.echo(f"Statement: {_plain_excerpt(row['statement'])}")
    domains = ", ".join(_plain_excerpt(d) for d in row["domain_ids"]) or "(none)"
    hint = f" (hint: {_plain_excerpt(row['audience_hint'])})" if row.get("audience_hint") else ""
    typer.echo(f"Domains: {domains}  Audience: {_plain_excerpt(row['audience'])}{hint}")
    for evidence in row["evidence"]:
        origin = "/".join(_plain_excerpt(evidence.get(k)) for k in ("source", "thread_id") if evidence.get(k)) or "-"
        typer.echo(f'  - {origin}: "{_plain_excerpt(evidence["evidence_quote"])}"')
    semantic = row.get("semantic")
    if semantic:
        typer.echo(f"Address: {_plain_excerpt(semantic['address'])}  ({_plain_excerpt(semantic['op'])})")
        typer.echo(f"Source text:    {_plain_excerpt(semantic['base_text']) or '(empty)'}")
        typer.echo(f"Effective text: {_plain_excerpt(semantic['current_text']) or '(empty)'}")
        typer.echo(f"Proposed text:  {_plain_excerpt(semantic['new_text'])}")
        typer.echo(f"Probe: {_plain_excerpt(semantic['probe_verdict'])}")


def _decide(proposal_id: str, body: dict, yes: bool, verb: str) -> None:
    if not yes:
        typer.confirm(f"{verb} memory proposal {proposal_id}?", abort=True)
    resp = api_patch(f"/api/memory/proposals/{proposal_id}", json=body)
    if resp.status_code != 200:
        _fail_volatile_count(resp)
        _fail_verification_note(resp)
        _fail(resp, f"{verb.lower()} memory proposal")
    result = resp.json()
    item = result.get("item")
    annotation = result.get("annotation")
    target = item or annotation
    typer.echo(f"{proposal_id}: {result['proposal']['status']}" + (f" -> {target['id']}" if target else ""))


@proposals_app.command("approve")
def proposals_approve(
    proposal_id: str,
    statement: Optional[str] = typer.Option(None, "--statement"),
    title: Optional[str] = typer.Option(None, "--title"),
    domain: list[str] = typer.Option([], "--domain", help="Domain id; repeat for several"),
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
    text: Optional[str] = typer.Option(None, "--text", help="Edited text for a semantic proposal"),
):
    """Approve a memory proposal, optionally editing it first."""
    body: dict = {"decision": "approve"}
    if text:
        body["new_text"] = text
    if statement:
        body["statement"] = statement
    if title:
        body["title"] = title
    if domain:
        body["domain_ids"] = list(domain)
    if note:
        body["note"] = note
    _decide(proposal_id, body, yes, "Approve")


@proposals_app.command("reject")
def proposals_reject(
    proposal_id: str,
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Reject a memory proposal."""
    body: dict = {"decision": "reject"}
    if note:
        body["note"] = note
    _decide(proposal_id, body, yes, "Reject")


@items_app.command("list")
def items_list(
    status: Optional[str] = typer.Option(None, "--status", help="active or retired"),
    domain: Optional[str] = typer.Option(None, "--domain", help="Domain id"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory items."""
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    if domain:
        params["domain_id"] = domain
    resp = api_get("/api/memory/items", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory items")
    rows = resp.json()["items"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        typer.echo(f"{row['id']}  {row['status']:<8}  r{row['revision']}  {_plain_excerpt(row['title'])}")


@items_app.command("show")
def items_show(item_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one memory item with its revisions."""
    resp = api_get(f"/api/memory/items/{item_id}")
    if resp.status_code != 200:
        _fail(resp, "show memory item")
    row = resp.json()
    if as_json:
        _echo_json(row)
        return
    typer.echo(f"{row['id']}  {row['status']}  revision {row['revision']}  ({row['provenance']})")
    typer.echo(f"Statement: {_plain_excerpt(row['statement'])}")
    for revision in row["revisions"]:
        typer.echo(f"  r{revision['revision']}: {_plain_excerpt(revision['statement'])}")


@items_app.command("retire")
def items_retire(
    item_id: str,
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Retire a memory item so it is no longer delivered."""
    if not yes:
        typer.confirm(f"Retire memory item {item_id}?", abort=True)
    resp = api_post(f"/api/memory/items/{item_id}/retire", json={"note": note} if note else {})
    if resp.status_code != 200:
        _fail(resp, "retire memory item")
    typer.echo(f"{item_id}: {resp.json()['status']}")


def _fail_not_found(resp, what: str, hint: str) -> None:
    if resp.status_code == 404:
        typer.echo(f"Failed to {what}: not found. {hint}", err=True)
        raise typer.Exit(1)
    _fail(resp, what)


@checks_app.command("list")
def checks_list(
    proposal: Optional[str] = typer.Option(None, "--proposal", help="Proposal id"),
    item: Optional[str] = typer.Option(None, "--item", help="Memory item id"),
    status: str = typer.Option("active", "--status", help="active, superseded or retired"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory checks, oldest first."""
    params: dict = {"limit": limit, "status": status}
    if proposal:
        params["proposal_id"] = proposal
    if item:
        params["item_id"] = item
    resp = api_get("/api/memory/checks", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory checks")
    rows = resp.json()["checks"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        target = row.get("item_id") or row.get("proposal_id") or "-"
        typer.echo(f"{row['id']}  {row['status']:<10}  {_plain_excerpt(target)}  {_plain_excerpt(row['title'])}")


@checks_app.command("show")
def checks_show(check_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one memory check with its latest runs."""
    from cli.query_hints import memory_check_not_found_hint

    resp = api_get(f"/api/memory/checks/{check_id}")
    if resp.status_code != 200:
        _fail_not_found(resp, "show memory check", memory_check_not_found_hint())
    row = resp.json()
    if as_json:
        _echo_json(row)
        return
    typer.echo(f"{row['id']}  {row['status']}  {_plain_excerpt(row['title'])}")
    typer.echo(f"Question: {_plain_excerpt(row['question'])}")
    typer.echo(f"Proposal: {row.get('proposal_id') or '-'}  Item: {row.get('item_id') or '-'}")
    for run in row["runs"]:
        typer.echo(
            f"  {run['evaluation_id']}  {run['arm']:<9}  {run['role']:<10}  {run.get('verdict') or 'open':<6}  "
            f"{run['passes']}/{run['attempts']}  ${run['cost_usd']:.2f}"
        )


@checks_app.command("run")
def checks_run(proposal: str = typer.Option(..., "--proposal", help="Proposal id")):
    """Queue a memory proposal's checks to run again on the next check tick."""
    from cli.query_hints import memory_proposal_not_found_hint

    resp = api_post(f"/api/memory/proposals/{proposal}/evaluations")
    if resp.status_code != 202:
        _fail_not_found(resp, "queue memory proposal", memory_proposal_not_found_hint())
    typer.echo(f"{proposal}: queued; the next check tick (within 10 minutes) evaluates it")
