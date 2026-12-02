"""Admin commands for corporate memory — ``agnes admin memory ...``.

Mounted under the existing ``agnes admin`` Typer group: memory signals,
proposals and items. Output defaults to a compact human-readable form; pass
``--json`` for machine-friendly output.
"""

import json as _json
from typing import Optional

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put, error_detail_object
from cli.commands.admin_memory_notes import notes_app
from cli.lib.numbers import FiniteFloat
from cli.query_hints import open_question_not_found_hint, source_gap_not_found_hint, volatile_count_lines

memory_admin_app = typer.Typer(
    help="Review and maintain corporate memory (admin only).",
    no_args_is_help=True,
)

_SECTION_REVIEW = "Review"
_SECTION_REPORTS = "Reports"

signals_app = typer.Typer(
    help="List memory signals recorded by session analysis (needs transcript access).", no_args_is_help=True
)
memory_admin_app.add_typer(signals_app, name="signals", rich_help_panel=_SECTION_REVIEW)

proposals_app = typer.Typer(help="Review memory proposals.", no_args_is_help=True)
memory_admin_app.add_typer(proposals_app, name="proposals", rich_help_panel=_SECTION_REVIEW)

items_app = typer.Typer(help="Browse and retire memory items.", no_args_is_help=True)
memory_admin_app.add_typer(items_app, name="items", rich_help_panel=_SECTION_REVIEW)

questions_app = typer.Typer(
    help="Answer or dismiss open knowledge questions.", no_args_is_help=True
)
memory_admin_app.add_typer(questions_app, name="questions", rich_help_panel=_SECTION_REVIEW)

gaps_app = typer.Typer(help="Route, merge and resolve source gaps found in conversations.", no_args_is_help=True)
memory_admin_app.add_typer(gaps_app, name="gaps", rich_help_panel=_SECTION_REVIEW)

checks_app = typer.Typer(help="List and re-run memory checks.", no_args_is_help=True)
memory_admin_app.add_typer(checks_app, name="checks", rich_help_panel=_SECTION_REVIEW)

memory_admin_app.add_typer(notes_app, name="notes", rich_help_panel=_SECTION_REVIEW)

autopilot_app = typer.Typer(help="Let Agnes approve or reject memory proposals (Brain autopilot).", no_args_is_help=True)
memory_admin_app.add_typer(autopilot_app, name="autopilot", rich_help_panel=_SECTION_REVIEW)

_AUTOPILOT_BATCH = 20
_AUTOPILOT_TIMEOUT_SECONDS = 600.0
_AUTOPILOT_REJUDGE_LIMIT = 200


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


@signals_app.command("list")
def signals_list(
    kind: Optional[str] = typer.Option(
        None, "--kind", help="user_taught, user_corrected, source_gap or knowledge_missing"
    ),
    limit: int = typer.Option(50, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory signals, newest first. Needs transcript access."""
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


_PROPOSAL_TARGETS = ("memory", "semantic_model", "source_gap", "skill")
_PROPOSAL_ACTIONS = ("create", "update", "retire", "resolve_conflict")
_MIN_COMPARED = 10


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
    status: Optional[str] = typer.Option(None, "--status", help="drafted, evaluating, unverified, verified, rejected, applied or merged"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
    target: Optional[str] = typer.Option(None, "--target", help="memory, semantic_model, source_gap or skill"),
    action: str | None = typer.Option(None, "--action", help="create, update, retire or resolve_conflict"),
):
    """List memory proposals."""
    if target is not None and target not in _PROPOSAL_TARGETS:
        typer.echo(f"Unknown target {target!r} — expected one of {', '.join(_PROPOSAL_TARGETS)}", err=True)
        raise typer.Exit(2)
    if action is not None and action not in _PROPOSAL_ACTIONS:
        typer.echo(f"Unknown action {action!r} — expected one of {', '.join(_PROPOSAL_ACTIONS)}", err=True)
        raise typer.Exit(2)
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    if target:
        params["target_kind"] = target
    if action:
        params["action"] = action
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
    typer.echo(f"Domains: {domains}  Scope: {_plain_excerpt(row.get('scope') or row.get('audience') or 'all')}{hint}")
    _echo_held(row.get("held_for_people"))
    for evidence in row["evidence"]:
        origin = "/".join(_plain_excerpt(evidence.get(k)) for k in ("source", "thread_id") if evidence.get(k)) or "-"
        typer.echo(f'  - {origin}: "{_plain_excerpt(evidence["evidence_quote"])}"')
    skill = row.get("skill")
    if skill:
        target = skill["target"]
        where = "new skill" if target["kind"] == "new" else f"update of {_plain_excerpt(target.get('name'))}"
        typer.echo(f"Skill: {_plain_excerpt(skill['name'])} ({where}), from Topic Finding {_plain_excerpt(skill['finding_id'])}")
        typer.echo(f"Why: {_plain_excerpt(skill['routing_reason'])}")
        applied = skill.get("applied")
        if applied and applied.get("destination") == "store":
            groups = ", ".join(_plain_excerpt(g) for g in applied.get("groups") or []) or "(unchanged)"
            review = _plain_excerpt(applied.get("store_review") or "unknown")
            typer.echo(f"Published to the Store as {_plain_excerpt(applied.get('entity_id'))} for {groups}; review: {review}")
        elif applied:
            typer.echo(f"Hand to the marketplace maintainers: {_plain_excerpt(applied.get('path'))}")
        for line in str(skill["body"]).splitlines():
            typer.echo(f"  {_plain_excerpt(line)}")
    semantic = row.get("semantic")
    if semantic:
        typer.echo(f"Address: {_plain_excerpt(semantic['address'])}  ({_plain_excerpt(semantic['op'])})")
        typer.echo(f"Source text:    {_plain_excerpt(semantic['base_text']) or '(empty)'}")
        typer.echo(f"Effective text: {_plain_excerpt(semantic['current_text']) or '(empty)'}")
        typer.echo(f"Proposed text:  {_plain_excerpt(semantic['new_text'])}")
        typer.echo(f"Probe: {_plain_excerpt(semantic['probe_verdict'])}")


def _agreed_terms(entry: dict) -> str:
    named = _plain_excerpt(entry["named"])
    if entry.get("terms") is None:
        return f"{named} (matched definition not shown: admins with full access see it when the definitions can be read)"
    terms = ", ".join(f"{_plain_excerpt(t['kind'])} {_plain_excerpt(t['name'])}" for t in entry["terms"])
    return f"{named} ({terms or 'no longer matches an agreed definition'})"


def _echo_held(held: dict | None) -> None:
    if not held:
        return
    typer.echo(f"Held for people: {_plain_excerpt(held['explanation'])}")
    for entry in held.get("defined_terms") or []:
        typer.echo(f"Agreed definition: {_agreed_terms(entry)}")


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
    expected: Optional[str] = typer.Option(
        None, "--expected", help="The statement you reviewed; the approval is refused if someone changed it since"
    ),
    as_new_item: bool = typer.Option(
        False, "--as-new-item", help="The item it changes was retired: add the statement as a new item instead"
    ),
    group: list[str] = typer.Option(
        [], "--group", help="Skill proposal: a group the new skill is installed for ('everyone' for all); repeat"
    ),
):
    """Approve a memory proposal, optionally editing it first.

    Approving a skill proposal publishes it; pass --group for a new skill.
    """
    body: dict = {"decision": "approve"}
    if group:
        body["groups"] = list(group)
    if expected is not None:
        body["expected_statement"] = expected
    if as_new_item:
        body["as_new_item"] = True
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


@proposals_app.command("edit")
def proposals_edit(
    proposal_id: str,
    statement: str = typer.Option(..., "--statement", help="The new statement"),
    title: Optional[str] = typer.Option(None, "--title"),
    expected: Optional[str] = typer.Option(
        None, "--expected", help="The statement you started from; defaults to the current one"
    ),
    discard_original: bool = typer.Option(
        False, "--discard-original", help="Also delete the stored original wording"
    ),
):
    """Rewrite a waiting memory proposal's statement and run its checks again."""
    if expected is None:
        shown = api_get(f"/api/memory/proposals/{proposal_id}")
        if shown.status_code != 200:
            _fail(shown, "read memory proposal")
        expected = shown.json()["statement"]
    body: dict = {"statement": statement, "expected_statement": expected}
    if title:
        body["title"] = title
    if discard_original:
        body["discard_original"] = True
    resp = api_put(f"/api/memory/proposals/{proposal_id}/statement", json=body)
    if resp.status_code != 200:
        _fail(resp, "edit memory proposal statement")
    result = resp.json()
    typer.echo(f"{proposal_id}: statement saved; checks {result['checks']}, {result['retired_checks']} retired")


@proposals_app.command("cosign")
def proposals_cosign(
    proposal_id: str = typer.Argument(..., help="A waiting proposal that names a domain you curate and one you don't"),
    domain_id: str = typer.Argument(..., help="The domain you curate that it looks right for"),
):
    """Co-sign a waiting proposal for a domain you curate.

    An admin still decides the proposal; the co-sign shows on it as a note.
    """
    resp = api_put(f"/api/memory/proposals/{proposal_id}/cosign", json={"domain_id": domain_id})
    if resp.status_code != 200:
        _fail(resp, "co-sign memory proposal")
    typer.echo(f"{proposal_id}: co-signed for {domain_id}")


@proposals_app.command("ask-owners")
def proposals_ask_owners(
    proposal_id: str = typer.Argument(..., help="A waiting proposal you may decide as a curator"),
    reason: str = typer.Option(..., "--reason", help="Why the Decision Owners should decide it (280 characters)"),
):
    """Ask the Decision Owners of a proposal's domains to decide it.

    A Decision Owner of every one of its domains may then approve or reject it.
    """
    resp = api_post(f"/api/memory/proposals/{proposal_id}/decision-owners", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp, "ask the Decision Owners")
    typer.echo(f"{proposal_id}: passed to the Decision Owners")


@proposals_app.command("merge")
def proposals_merge(
    keep_id: str = typer.Argument(..., help="The proposal that stays open and keeps both evidence sets"),
    other_id: str = typer.Argument(..., help="The proposal merged into it; it closes as merged"),
    statement: str | None = typer.Option(
        None, "--statement", help="The combined statement; defaults to both statements, the kept one first"
    ),
    title: str | None = typer.Option(None, "--title"),
):
    """Merge a waiting memory proposal into another of the same domain."""
    shown = {}
    for proposal_id in (keep_id, other_id):
        resp = api_get(f"/api/memory/proposals/{proposal_id}")
        if resp.status_code != 200:
            _fail(resp, "read memory proposal")
        shown[proposal_id] = resp.json()["statement"]
    body: dict = {
        "other_id": other_id,
        "statement": statement or f"{shown[keep_id]} {shown[other_id]}".strip(),
        "expected_statement": shown[keep_id],
        "expected_other_statement": shown[other_id],
    }
    if title:
        body["title"] = title
    resp = api_post(f"/api/memory/proposals/{keep_id}/merge", json=body)
    if resp.status_code != 200:
        _fail(resp, "merge memory proposals")
    result = resp.json()
    typer.echo(
        f"{other_id}: merged into {keep_id}; {result['moved_evidence']} evidence moved, "
        f"checks {result['checks']}, {result['retired_checks']} retired"
    )


@proposals_app.command("retarget")
def proposals_retarget(
    proposal_id: str,
    to: str = typer.Option("memory", "--to", help="Only memory is supported"),
    statement: str | None = typer.Option(None, "--statement", help="Defaults to the proposed text"),
    domain: list[str] = typer.Option([], "--domain", help="Domain id; repeat for several"),
):
    """Move an open semantic-layer proposal to memory, keeping its evidence."""
    body: dict = {"to": to, "domain_ids": list(domain)}
    if statement:
        body["statement"] = statement
    resp = api_post(f"/api/memory/proposals/{proposal_id}/retargeting", json=body)
    if resp.status_code != 201:
        _fail(resp, "retarget memory proposal")
    typer.echo(f"{proposal_id}: retargeted -> {resp.json()['id']}")


@proposals_app.command("promote")
def proposals_promote(
    proposal_id: str,
    to: str = typer.Option("memory", "--to", help="memory or semantic_model"),
    statement: str | None = typer.Option(None, "--statement", help="Memory: replaces the gap's rule statement"),
    domain: list[str] = typer.Option([], "--domain", help="Memory: domain id; repeat for several"),
    address: str | None = typer.Option(None, "--address", help="Semantic layer: the address to annotate"),
    op: str | None = typer.Option(None, "--op", help="Semantic layer: append_caveat or replace_text"),
    text: str | None = typer.Option(None, "--text", help="Semantic layer: the proposed text"),
):
    """Promote a source gap into a memory or semantic-layer proposal.

    Promote a source gap into a memory proposal in Review, or a semantic-layer proposal.
    """
    if to not in ("memory", "semantic_model"):
        typer.echo(f"Unknown target {to!r} — expected memory or semantic_model", err=True)
        raise typer.Exit(2)
    body: dict = {"to": to}
    if statement:
        body["statement"] = statement
    if domain:
        body["domain_ids"] = list(domain)
    if to == "semantic_model":
        body.update({"address": address, "op": op, "new_text": text})
    resp = api_post(f"/api/memory/proposals/{proposal_id}/promotion", json=body)
    if resp.status_code != 200:
        _fail(resp, "promote source gap")
    typer.echo(f"{proposal_id}: promoted -> {resp.json()['id']}")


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
    body = resp.json()
    rows = body["items"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        disputed = "  (disputed)" if row.get("disputed") else ""
        typer.echo(f"{row['id']}  {row['status']:<8}  r{row['revision']}  {_plain_excerpt(row['title'])}{disputed}")
    total = body.get("total", len(rows))
    if total > len(rows):
        typer.echo(
            f"Showing the {len(rows)} most recently updated of {total} items; raise --limit to see more.", err=True
        )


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
    if row.get("disputed"):
        typer.echo("disputed: an open proposal contradicts this item and waits for a decision")
    typer.echo(f"Statement: {_plain_excerpt(row['statement'])}")
    for revision in row["revisions"]:
        typer.echo(f"  r{revision['revision']}: {_plain_excerpt(revision['statement'])}")


@items_app.command("usage")
def items_usage(
    item_id: str,
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the conversations that received or retrieved a memory item.

    Show the conversations that received or retrieved a memory item, with their outcome.
    """
    resp = api_get(f"/api/memory/items/{item_id}/usage", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp, "show memory item usage")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    totals = data["totals"]
    typer.echo(
        f"{totals['conversations']} conversations: {totals['delivered']} delivered, {totals['retrieved']} retrieved; "
        f"{totals['succeeded']} of {totals['with_facets']} analysed succeeded"
    )
    for row in data["usage"]:
        outcome = {True: "succeeded", False: "failed", None: "not analysed"}[row.get("task_succeeded")]
        typer.echo(
            f"  {_plain_excerpt(row['source'])}/{_plain_excerpt(row['thread_id'])}  r{row['revision']}  "
            f"{row['kind']:<9}  {outcome}  {row.get('first_seen_at') or '-'}"
        )


@items_app.command("retire")
def items_retire(
    item_id: str,
    note: Optional[str] = typer.Option(None, "--note"),
    expected_revision: Optional[int] = typer.Option(
        None, "--expected-revision", help="Retire only while the item is still at this revision"
    ),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Retire a memory item so it is no longer delivered."""
    if not yes:
        typer.confirm(f"Retire memory item {item_id}?", abort=True)
    body: dict = {"note": note} if note else {}
    if expected_revision is not None:
        body["expected_revision"] = expected_revision
    resp = api_post(f"/api/memory/items/{item_id}/retire", json=body)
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
    if row.get("expected_answer"):
        typer.echo(f"A right answer says: {_plain_excerpt(row['expected_answer'])}")
    if row.get("must_not_say"):
        typer.echo(f"A wrong answer says: {_plain_excerpt(', '.join(row['must_not_say']))}")
    typer.echo(f"Proposal: {row.get('proposal_id') or '-'}  Item: {row.get('item_id') or '-'}")
    latest = row.get("latest")
    if latest:
        typer.echo(f"Verdict: {_plain_excerpt(latest['verdict'])}")
        for answer in latest["answers"]:
            typer.echo(f"{answer['label']}: {_plain_excerpt(answer['outcome'])}")
            if answer.get("answer"):
                typer.echo(f"  {_plain_excerpt(answer['answer'])}")
    for run in row["runs"]:
        typer.echo(
            f"  {run['evaluation_id']}  {run.get('label') or run['arm']}  {_plain_excerpt(run.get('outcome') or '')}  "
            f"${run['cost_usd']:.2f}"
        )


@checks_app.command("run")
def checks_run(proposal: str = typer.Option(..., "--proposal", help="Proposal id")):
    """Queue a memory proposal's checks to run again on the next check tick."""
    from cli.query_hints import memory_proposal_not_found_hint

    resp = api_post(f"/api/memory/proposals/{proposal}/evaluations")
    if resp.status_code != 202:
        _fail_not_found(resp, "queue memory proposal", memory_proposal_not_found_hint())
    typer.echo(f"{proposal}: queued; the next check tick (within 10 minutes) evaluates it")


def _echo_question(row: dict) -> None:
    reopened = " (reopened)" if row.get("reopened") else ""
    wordings = row.get("wordings") or []
    grouped = f"  wordings={len(wordings)}" if len(wordings) > 1 else ""
    domain = row.get("domain")
    owned = f"  domain={_plain_excerpt(domain['name'])}" if domain else ""
    typer.echo(
        f"{row['question_id']}  {row['status']:<9}{reopened}  people={row['distinct_users']}  "
        f"conversations={row['conversations']}{grouped}{owned}  {_plain_excerpt(row['subject'])}"
    )


@questions_app.command("list")
def questions_list(
    include_decided: bool = typer.Option(False, "--all", help="Include answered and dismissed questions"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List open knowledge questions, grouped by paraphrase, most asked first.

    List open knowledge questions, one row per group of paraphrases, most people first.
    """
    params: dict = {"limit": limit, "include_decided": str(include_decided).lower()}
    resp = api_get("/api/memory/open-questions", params=params)
    if resp.status_code != 200:
        _fail(resp, "list open knowledge questions")
    body = resp.json()
    rows = body["questions"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        _echo_question(row)
    total = body.get("total")
    if total is not None:
        typer.echo(f"showing {len(rows)} of {total}")


@questions_app.command("curated")
def questions_curated(
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the open knowledge questions in the domains you curate, read-only."""
    resp = api_get("/api/memory/curated-questions", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp, "list curated open knowledge questions")
    rows = resp.json()["questions"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        _echo_question(row)


@questions_app.command("show")
def questions_show(question_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one open knowledge question with its history and conversations.

    Show one open knowledge question: its history across prompt versions, Topics, paraphrases and conversations.

    Server-only: open knowledge questions are corporate memory app-state on the server, never pulled locally.
    """
    resp = api_get(f"/api/memory/open-questions/{question_id}")
    if resp.status_code != 200:
        _fail_not_found(resp, "show open knowledge question", open_question_not_found_hint())
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    question = body["question"]
    _echo_question(question)
    versions = ", ".join(f"v{version}={n}" for version, n in sorted(question["versions"].items()))
    typer.echo(f"  signals by prompt version: {versions or 'none'}")
    for topic in question["topics"]:
        typer.echo(
            f"  topic {_plain_excerpt(topic['topic_id'])}  conversations={topic['conversations']}  "
            f"{_plain_excerpt(topic['topic_name'])}"
        )
    for wording in question["wordings"][1:]:
        typer.echo(
            f"  wording {wording['question_id']}  people={wording['distinct_users']}  "
            f"conversations={wording['conversations']}  {_plain_excerpt(wording['subject'])}"
        )
    owners = ", ".join(o["name"] for o in question["domain"]["owners"]) if question["domain"] else ""
    if question["domain"]:
        typer.echo(
            f"  domain: {_plain_excerpt(question['domain']['name'])}  owners: {_plain_excerpt(owners) or 'admins'}"
        )
    typer.echo(f"  first asked: {question['first_seen_at'] or '-'}  last asked: {question['last_seen_at'] or '-'}")
    askers = body.get("askers")
    if askers:
        for person in askers["named"]:
            typer.echo(
                f"  asked by {_plain_excerpt(person['name'])}  times={person['times']}  "
                f"first={person['first_asked_at']}  last={person['last_asked_at']}"
            )
        if askers["others"]:
            typer.echo(f"  and {askers['others']} more you cannot see")
    for row in body["conversations"]:
        typer.echo(
            f"  {_plain_excerpt(row['source'])}/{_plain_excerpt(row['thread_id'])}  v{row['prompt_version']}  "
            f"{_plain_excerpt(row['conversation_end'])}"
        )
    if len(body["conversations"]) < question["conversations"]:
        typer.echo(f"  showing the {len(body['conversations'])} most recent of {question['conversations']} conversations")
    typer.echo("source: server")


@questions_app.command("answer")
def questions_answer(question_id: str, answer: str = typer.Option(..., "--answer")):
    """Answer an open knowledge question.

    Answer an open knowledge question; the answer goes to review as a proposal after the next improvement run.
    """
    resp = api_post(f"/api/memory/open-questions/{question_id}/answer", json={"answer": answer})
    if resp.status_code != 200:
        _fail(resp, "answer open knowledge question")
    _echo_question(resp.json())


@questions_app.command("draft")
def questions_draft(question_id: str, as_json: bool = typer.Option(False, "--json")):
    """Ask Agnes to draft an answer to an open knowledge question.

    Draft an answer with a suggested destination (memory, decision or metric) and why; nothing is stored. Makes
    one model call. Needs deciding in place (memory_question_decide) on.
    """
    resp = api_post(f"/api/memory/open-questions/{question_id}/draft", json={})
    if resp.status_code != 200:
        _fail_not_found(resp, "draft an answer", open_question_not_found_hint())
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    if body["answer"] is None:
        typer.echo(f"no draft: {body['failure']}")
        return
    typer.echo(_plain_excerpt(body["answer"]))
    typer.echo(f"suggested destination: {body['destination'] or 'none'}  {_plain_excerpt(body['reason'] or '')}")


@questions_app.command("decide")
def questions_decide(
    question_id: str,
    target: str = typer.Option(..., "--target", help="memory, decision or metric"),
    text: str = typer.Option(..., "--text", help="The approved answer"),
    title: Optional[str] = typer.Option(None, "--title", help="Decision title; defaults to the question"),
    metric: Optional[str] = typer.Option(None, "--metric", help="Metric address, for --target metric"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Decide an open knowledge question in one step and tell the people who asked.

    Send the approved answer to company memory (through review), record it as a company decision in your name
    that closes the question, or propose it as a note on an existing metric. Needs deciding in place
    (memory_question_decide) on.
    """
    payload: dict = {"target": target, "text": text}
    if title:
        payload["title"] = title
    if metric:
        payload["metric_address"] = metric
    resp = api_post(f"/api/memory/open-questions/{question_id}/resolution", json=payload)
    if resp.status_code != 200:
        _fail_not_found(resp, "decide open knowledge question", open_question_not_found_hint())
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    _echo_question(body["question"])
    made = body["decision_id"] or body["proposal_id"]
    typer.echo(f"  {body['target']}{f' {made}' if made else ''}  people told: {body['notified']}")


@questions_app.command("dismiss")
def questions_dismiss(question_id: str, note: str | None = typer.Option(None, "--note")):
    """Dismiss an open knowledge question."""
    resp = api_put(f"/api/memory/open-questions/{question_id}/dismissal", json={"note": note} if note else {})
    if resp.status_code != 200:
        _fail(resp, "dismiss open knowledge question")
    _echo_question(resp.json())


@questions_app.command("reopen")
def questions_reopen(question_id: str):
    """Reopen an answered or dismissed open knowledge question."""
    resp = api_delete(f"/api/memory/open-questions/{question_id}/dismissal")
    if resp.status_code != 204:
        _fail(resp, "reopen open knowledge question")
    typer.echo(f"{question_id}: reopened")


@questions_app.command("merge")
def questions_merge(question_ids: list[str] = typer.Argument(..., help="Two or more question ids")):
    """Merge the groups of the given open knowledge questions into one group."""
    resp = api_post("/api/memory/open-questions/merge", json={"question_ids": question_ids})
    if resp.status_code != 200:
        _fail_not_found(resp, "merge open knowledge questions", open_question_not_found_hint())
    _echo_question(resp.json())


@questions_app.command("split")
def questions_split(question_id: str, undo: bool = typer.Option(False, "--undo", help="Let it group again")):
    """Split an open knowledge question out of its group, or undo the split.

    Split an open knowledge question out of its group, or with --undo let it group with its paraphrases again.
    """
    path = f"/api/memory/open-questions/{question_id}/split"
    if undo:
        resp = api_delete(path)
        if resp.status_code != 204:
            _fail_not_found(resp, "undo the split of open knowledge question", open_question_not_found_hint())
        typer.echo(f"{question_id}: may group with its paraphrases again")
        return
    resp = api_put(path, json={})
    if resp.status_code != 200:
        _fail_not_found(resp, "split open knowledge question", open_question_not_found_hint())
    _echo_question(resp.json())


@questions_app.command("confirm-domains")
def questions_confirm_domains(question_ids: list[str] = typer.Argument(..., help="Question ids")):
    """Confirm the suggested domain of each listed open knowledge question.

    Confirm the suggested domain of each listed open knowledge question, so the domain's curators see it.
    """
    resp = api_post("/api/memory/open-questions/domain-confirmations", json={"question_ids": question_ids})
    if resp.status_code != 200:
        _fail_not_found(resp, "confirm open knowledge question domains", open_question_not_found_hint())
    typer.echo(f"confirmed: {resp.json()['confirmed']}")


@questions_app.command("domain")
def questions_domain(
    question_id: str,
    domain_id: str | None = typer.Argument(None, help="Domain id; omit with --clear"),
    clear: bool = typer.Option(False, "--clear", help="Remove the group's domain"),
):
    """Set the owning domain of an open knowledge question's group, or clear it."""
    if not clear and not domain_id:
        typer.echo("Give a domain id, or --clear to remove the domain.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"/api/memory/open-questions/{question_id}/domain", json={"domain_id": None if clear else domain_id})
    if resp.status_code != 200:
        _fail_not_found(resp, "set open knowledge question domain", open_question_not_found_hint())
    _echo_question(resp.json())


def _echo_gap(row: dict) -> None:
    domain = row.get("domain")
    suggested = " (suggested)" if row.get("domain_suggested") else ""
    owned = f"  domain={_plain_excerpt(domain['name'])}{suggested}" if domain else ""
    linked = f"  questions={len(row['linked_questions'])}" if row.get("linked_questions") else ""
    similar = f"  similar={len(row['suggested_merges'])}" if row.get("suggested_merges") else ""
    typer.echo(
        f"{row['gap_id']}  {row['status']:<9}  {row.get('gap_kind') or '-':<9}  people={row['people']}  "
        f"conversations={row['conversations']}{owned}{linked}{similar}  {_plain_excerpt(row['title'])}"
    )


@gaps_app.command("list")
def gaps_list(
    status: str = typer.Option("open", "--status", help="open, resolved or dismissed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List source gaps found in conversations, most people first.

    List source gaps with their domain, the open questions they answer and similar gaps to merge.

    Server-only: source gaps are corporate memory app-state on the server, never pulled locally.
    """
    resp = api_get("/api/memory/source-gaps", params={"status": status})
    if resp.status_code != 200:
        _fail(resp, "list source gaps")
    rows = resp.json()["gaps"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        _echo_gap(row)
    typer.echo("source: server")


@gaps_app.command("domain")
def gaps_domain(
    gap_id: str,
    domain_id: str | None = typer.Argument(None, help="Domain id; omit with --clear"),
    clear: bool = typer.Option(False, "--clear", help="Remove the gap's domain"),
):
    """Set the domain of an open source gap, or clear it."""
    if not clear and not domain_id:
        typer.echo("Give a domain id, or --clear to remove the domain.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"/api/memory/source-gaps/{gap_id}/domain", json={"domain_id": None if clear else domain_id})
    if resp.status_code != 200:
        _fail_not_found(resp, "set source gap domain", source_gap_not_found_hint())
    _echo_gap(resp.json())


@gaps_app.command("confirm-domains")
def gaps_confirm_domains(gap_ids: list[str] = typer.Argument(..., help="Gap ids")):
    """Confirm the suggested domain of each listed open source gap."""
    resp = api_post("/api/memory/source-gaps/domain-confirmations", json={"gap_ids": gap_ids})
    if resp.status_code != 200:
        _fail_not_found(resp, "confirm source gap domains", source_gap_not_found_hint())
    typer.echo(f"confirmed: {resp.json()['confirmed']}")


@gaps_app.command("merge")
def gaps_merge(gap_ids: list[str] = typer.Argument(..., help="Two or more gap ids")):
    """Merge open source gaps that describe the same gap into one, keeping every count."""
    resp = api_post("/api/memory/source-gaps/merge", json={"gap_ids": gap_ids})
    if resp.status_code != 200:
        _fail_not_found(resp, "merge source gaps", source_gap_not_found_hint())
    _echo_gap(resp.json())


@gaps_app.command("resolve")
def gaps_resolve(gap_id: str, note: str | None = typer.Option(None, "--note")):
    """Resolve an open source gap that needed a fix at the source."""
    body: dict = {"decision": "approve"}
    if note:
        body["note"] = note
    resp = api_patch(f"/api/memory/proposals/{gap_id}", json=body)
    if resp.status_code != 200:
        _fail_not_found(resp, "resolve source gap", source_gap_not_found_hint())
    typer.echo(f"{gap_id}: resolved")


@gaps_app.command("dismiss")
def gaps_dismiss(gap_id: str, note: str | None = typer.Option(None, "--note")):
    """Dismiss an open source gap."""
    body: dict = {"decision": "reject"}
    if note:
        body["note"] = note
    resp = api_patch(f"/api/memory/proposals/{gap_id}", json=body)
    if resp.status_code != 200:
        _fail_not_found(resp, "dismiss source gap", source_gap_not_found_hint())
    typer.echo(f"{gap_id}: dismissed")


def _percent(value) -> str:
    return "—" if value is None else f"{value * 100:.0f}%"


@memory_admin_app.command("pipeline", rich_help_panel=_SECTION_REPORTS)
def memory_pipeline(
    days: int = typer.Option(7, "--days", min=1, max=90),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the health of the corporate memory loop.

    Show corporate memory's loop health: runs per stage, cost, signal volume and reviewer judgement.
    """
    resp = api_get("/api/memory/pipeline", params={"days": days})
    if resp.status_code != 200:
        _fail(resp, "read the memory pipeline")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    for stage in body["stages"]:
        last = stage["recent"][0] if stage["recent"] else {}
        typer.echo(
            f"{stage['kind']:<28} last={last.get('status') or '—'}  finished={last.get('finished_at') or '—'}  "
            f"queued={stage['counts'].get('queued', 0)}  running={stage['counts'].get('running', 0)}"
        )
    typer.echo(
        f"checks today: ${body['check_spent_today_usd']:.2f} of ${body['check_budget_usd']:.2f}  "
        f"budget={body.get('check_budget_state', '—')}  resets={body.get('check_budget_resets_at', '—')}  "
        f"waiting={body.get('checks_waiting', 0)}"
    )
    outside_groups = body.get("authors_outside_listed_groups", 0)
    if outside_groups:
        typer.echo(f"open proposals from people in no listed group: {outside_groups}")
    offers = body.get("question_offers")
    if offers:
        typer.echo(
            f"questions offered in chat: {offers['asked']}  answered={offers['answered']}  "
            f"not_me={offers['not_me']}  unanswered={offers['unanswered']}"
        )
    cards = body.get("decision_offers")
    if cards:
        hours = cards.get("median_hours_to_settled")
        typer.echo(
            f"decision cards: {cards['shown']}  settled={cards['settled']}  disagreed={cards['disagreed']}  "
            f"asked={cards['asked']}  not_sure={cards['not_sure']}  not_me={cards['not_me']}  "
            f"stopped={cards['stopped']}  open={cards['open']}  "
            f"median_to_settled={'—' if hours is None else f'{hours:.1f}h'}"
        )
    embeddings = body["embeddings"]
    typer.echo("embeddings: on" if embeddings["available"] else f"embeddings: {embeddings['fallback']} fallback")
    for kind, count in sorted(body["signals"]["by_kind"].items()):
        typer.echo(f"signals {kind}: {count}")
    captures = body["captures"]
    typer.echo(
        f"signal references: found={captures['refs']} = stored={captures['stored']}  "
        f"questions={captures['questions']}  dropped={sum(captures['dropped'].values())}  "
        f"pending={captures['pending']}  abandoned={captures['abandoned']}  "
        f"before-outcome-tracking={captures['untracked']}"
    )
    for reason, count in sorted(captures["dropped"].items()):
        typer.echo(f"dropped {reason}: {count}")
    typer.echo(
        f"captures waiting for a retry: {captures['pending_conversations']}  "
        f"abandoned: {captures['abandoned_conversations']}"
    )
    reread = body.get("reread_evidence")
    if reread:
        typer.echo(f"evidence after conversation re-reads: kept={reread['kept']}  withdrawn={reread['withdrawn']}")
    unbacked = body["unbacked_evidence"]
    typer.echo(f"open memory proposals with evidence no stored signal backs: {unbacked['count']}")
    if unbacked.get("kept_by_quote"):
        typer.echo(f"memory proposals with evidence kept because its quote is still in the conversation: {unbacked['kept_by_quote']}")
    for proposal in unbacked["proposals"]:
        typer.echo(f"  {proposal['id']}  {proposal['status']:<10}  {proposal['subject']}")
    for row in body["judgement"]:
        automatic = (
            f"  of which automatic: approved={row.get('approved_auto', 0)}  closed={row.get('rejected_auto', 0)}"
            if body.get("honest_numbers")
            else ""
        )
        typer.echo(
            f"judged {row['signal_kind']}: as-is={row['approved_as_is']}  edited={row['approved_edited']}  "
            f"rejected={row['rejected']}  open={row['open']}{automatic}"
        )
    typer.echo(f"kai notes: active={body['kai']['active']}  withdrawn={body['kai']['withdrawn']}")
    fast = body.get("fast_path")
    if fast is not None:
        typer.echo(
            f"fast path ({'on' if fast.get('enabled') else 'off'}): scored={fast.get('conversations_scored', 0)} conversations  "
            f"flagged={fast.get('conversations_flagged', 0)}  caught={fast.get('caught', 0)} of "
            f"{fast.get('conversations_with_learning', 0)} with a correction  precision={_percent(fast.get('precision'))}"
        )
        comparison = fast.get("comparison") or {}
        typer.echo(
            f"  early vs full analysis: both={comparison.get('both', 0)}  fast-only={comparison.get('fast_only', 0)}  "
            f"full-only={comparison.get('normal_only', 0)}  no later analysis={comparison.get('no_later_analysis', 0)}"
        )
        typer.echo(
            f"  minutes to analysis={fast.get('median_minutes_to_analysis')}  to proposal={fast.get('median_minutes_to_proposal')}  "
            f"cost=${fast.get('cost_usd', 0):.2f}"
        )
        for row in fast.get("what_if") or []:
            typer.echo(
                f"  catch target {row['catch_target']:.2f}: analysed early={_percent(row.get('conversations_analysed_early'))}  "
                f"caught={_percent(row.get('catch_rate'))}"
            )
    asks = body.get("question_asks")
    if asks is not None:
        typer.echo(
            f"question asks, last 7 days: asked={asks.get('asked', 0)}  answered={asks.get('answered', 0)}  "
            f"not-me={asks.get('not_me', 0)}  dismissed={asks.get('dismissed', 0)}  expired={asks.get('expired', 0)}"
        )


def _succeeded(body: dict, total: int, rate: float | None) -> str:
    if not body.get("honest_numbers") or total >= _MIN_COMPARED:
        return _percent(rate)
    return f"{round((rate or 0) * total)} of {total}"


@memory_admin_app.command("improvements", rich_help_panel=_SECTION_REPORTS)
def memory_improvements(
    since: Optional[str] = typer.Option(None, "--since", help="Start, ISO date or time; default a week before --until"),
    until: Optional[str] = typer.Option(None, "--until", help="End, exclusive, ISO date or time; default now"),
    markdown: bool = typer.Option(False, "--markdown", help="Print the summary as Markdown for release notes"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the decisions made, items approved and questions closed in a period.

    Show the company decisions, approved company-wide memory and semantic proposals, and the open questions
    answered or decided in a period, a week by default. Needs deciding in place (memory_question_decide) on.

    Server-only: decisions, proposals and open questions are corporate memory app-state on the server, never pulled
    locally.
    """
    params = {key: value for key, value in (("since", since), ("until", until)) if value}
    resp = api_get("/api/memory/improvements", params=params)
    if resp.status_code != 200:
        _fail(resp, "read what was improved")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    if markdown:
        typer.echo(body["markdown"])
        return
    typer.echo(f"from {body['since']} to {body['until']}")
    typer.echo(
        f"decisions: {len(body['decisions'])}  items approved: {len(body['items'])}  "
        f"questions closed: {len(body['questions']) + body['questions_not_listed']}"
    )
    for q in body["questions"]:
        again = " (reopened since)" if q.get("reopened") else ""
        typer.echo(f"  question  people={q['people']}  {q['status']}{again}  {_plain_excerpt(q['subject'])}")
    for row in body["decisions"]:
        retired = " (retired since)" if row.get("status") == "retired" else ""
        typer.echo(f"  decision  {row['decision_id']}{retired}  {_plain_excerpt(row['title'])}")
    for row in body["items"]:
        typer.echo(f"  {row['target_kind']}  {_plain_excerpt(row['statement'] or row['subject'])}")
    typer.echo("source: server")


@memory_admin_app.command("impact", rich_help_panel=_SECTION_REPORTS)
def memory_impact(
    days: int = typer.Option(14, "--days", min=1, max=90),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show what corporate memory produced and how conversations an item reached went.

    Show proposals, verification, delivery and success rates, per corpus and per Conversation Category and
    Topic. Success with and without an item is not a measure of effect: who an item reaches isn't random.
    """
    resp = api_get("/api/memory/impact", params={"days": days})
    if resp.status_code != 200:
        _fail(resp, "read memory impact")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    comparison = body["comparison"]
    typer.echo(f"proposals created: {body['proposals_created']}  open: {body['proposals_open']}")
    typer.echo(f"share approved: {_percent(body['share_approved'])}")
    typer.echo(f"share verified: {_percent(body['share_verified'])}")
    typer.echo(f"items delivered: {body['items_delivered']}")
    if body.get("honest_numbers"):
        typer.echo(
            f"decided automatically: approved={body['proposals_applied_auto']}  "
            f"closed={body['proposals_rejected_auto']}"
        )
        typer.echo(f"items that reached a conversation: {body['items_reached']}")
    for corpus in body["corpora"]:
        if not corpus["attributable"]:
            typer.echo(f"{corpus['corpus']} conversations: {corpus['conversations']}  not attributable yet")
            continue
        typer.echo(
            f"{corpus['corpus']} conversations an item reached: {corpus['conversations_attributed']}"
            f" of {corpus['conversations']}  succeeded: "
            f"{_succeeded(body, corpus['conversations_attributed'], corpus['attributed_success_rate'])}"
        )
    typer.echo(
        f"conversations an item reached: {body['conversations_attributed']}  "
        f"succeeded: {_succeeded(body, body['conversations_attributed'], body['attributed_success_rate'])}"
    )
    typer.echo(
        f"compared with ({comparison['basis']}): {comparison['unattributed_conversations']}  "
        "succeeded: "
        f"{_succeeded(body, comparison['unattributed_conversations'], comparison['unattributed_success_rate'])}"
    )
    typer.echo("not a measure of effect: who an item reaches isn't random, so these groups can differ in other ways")
    for level, rows in (("theme", body["themes"]), ("category", body["categories"]), ("topic", body["topics"])):
        for row in rows[:10]:
            if body.get("honest_numbers") and not row.get("comparable", True):
                typer.echo(
                    f"  {level} {_plain_excerpt(row['name'] or row['node_id'][:8])}: {row['attributed']} reached by an "
                    f"item, {row['attributed_succeeded']} succeeded; {row['unattributed']} reached by none, "
                    f"{row['unattributed_succeeded']} succeeded; too few to compare"
                )
                continue
            typer.echo(
                f"  {level} {_plain_excerpt(row['name'] or row['node_id'][:8])}: {row['attributed']} reached by an item,"
                f" {_percent(row['attributed_success_rate'])} succeeded; {row['unattributed']} reached by none,"
                f" {_percent(row['unattributed_success_rate'])} succeeded"
                + ("  [did worse with an item]" if row.get("worse_with_items") else "")
            )


def _count(value) -> str:
    return "—" if value is None else str(value)


@memory_admin_app.command("use-report", rich_help_panel=_SECTION_REPORTS)
def memory_use_report(
    days: int = typer.Option(30, "--days", min=1, max=90),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show whether approved memory items are loaded, searched for and cited.

    Per active item: conversations it was loaded into, searched for and cited in, the context it cost, and
    candidate misses, conversations where it may have applied but was neither loaded nor cited. Candidates are
    not confirmed. Searched and cited are told apart only in chat.

    Server-only: memory usage, conversation analysis and chat answers are app-state on the server, never pulled
    locally, so there is nothing to scope.
    """
    resp = api_get("/api/memory/use-report", params={"days": days})
    if resp.status_code != 200:
        _fail_not_found(resp, "read the memory use report", "Turn on the memory_use_report switch.")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    totals = body["totals"]
    for corpus in body["corpora"]:
        separable = "" if corpus["kind_separable"] else "  (searched and cited not separable)"
        typer.echo(
            f"{corpus['source']} conversations: {corpus['conversations_with_facets']}  "
            f"reached by an item: {corpus['conversations_reached']}{separable}"
        )
    typer.echo(
        f"conversations loaded: {totals['conversations_loaded']}  retrieved: {totals['conversations_retrieved']}  "
        f"searched: {_count(totals['conversations_searched'])}  cited: {_count(totals['conversations_cited'])}"
    )
    typer.echo(f"loaded but never cited: {_percent(totals['loaded_never_cited_share'])}")
    typer.echo(
        f"context loaded: {totals['context_tokens_loaded']} tokens  budget per conversation: {totals['budget_tokens']}"
    )
    typer.echo(f"candidate misses ({totals['candidate_misses_label']}): {_count(totals['candidate_misses'])}")
    if not body["transcript_derived"]:
        typer.echo("searched, cited and candidate counts need transcript access")
    for item in body["items"]:
        misses = item["candidate_misses"]
        missed = (
            "—"
            if misses is None
            else f"{misses['either']} (same topic {misses['same_topic']}, terms {misses['entity_terms']})"
        )
        typer.echo(
            f"  {item['item_id']} {_plain_excerpt(item['title'])}: loaded {item['loaded']}  "
            f"searched {_count(item['searched'])}  cited {_count(item['cited'])}  "
            f"analyst retrieved {item['retrieved_unsplit']}  tokens {item['context_tokens']}  "
            f"succeeded when loaded {_percent(item['success_rate_when_loaded'])}  candidate misses {missed}"
        )
    typer.echo("source: server")


@memory_admin_app.command("use-judge", rich_help_panel=_SECTION_REPORTS)
def memory_use_judge(
    max_usd: float = typer.Option(
        ..., "--max-usd", parser=FiniteFloat(minimum=0.01, maximum=50), help="Stop before passing this spend, from 0.01 to 50 US dollars"
    ),
    days: int = typer.Option(30, "--days", min=1, max=90),
    confirm: bool = typer.Option(False, "--confirm", help="Start the paid run; without it this is a dry run"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Price or start a paid check of whether memory items applied and were used.

    Without --confirm it is a dry run: it counts the model calls and their cost ceiling and calls nothing. With
    --confirm it queues one run that stops before passing --max-usd; read it with use-judge-result.

    Server-only: the run is a server job over memory usage, conversation analysis and chat answers, which are
    app-state on the server and never pulled locally, so there is nothing to scope.
    """
    resp = api_post("/api/memory/use-report/judge", json={"days": days, "max_usd": max_usd, "confirm": confirm})
    if resp.status_code not in (200, 202):
        _fail_not_found(resp, "price the memory use judge", "Turn on the memory_use_judge switch.")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    estimate = body["estimate"]
    typer.echo(
        f"model: {estimate['model'] or 'unresolved'}  conversations: {estimate['conversations']}  "
        f"calls: {estimate['calls']}  item pairs: {estimate['pairs']}"
    )
    typer.echo(
        f"cost ceiling: ${estimate['estimated_usd_ceiling']:.2f}  cap: ${estimate['max_usd']:.2f}"
        + ("" if estimate["fits_cap"] else "  (the run would stop at the cap)")
    )
    if not body["started"]:
        typer.echo("dry run: nothing was called. Add --confirm to start the run.")
    else:
        typer.echo(f"started: job {body['job_id']}" + ("  (already queued today)" if body["deduped"] else ""))
    typer.echo("source: server")


@memory_admin_app.command("use-judge-result", rich_help_panel=_SECTION_REPORTS)
def memory_use_judge_result(
    job_id: str = typer.Argument(..., help="The job id use-judge printed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the per-item counts of one memory use judge run.

    Server-only: a judge run and its result are a server job's app-state, never pulled locally.
    """
    resp = api_get(f"/api/memory/use-report/judge/{job_id}")
    if resp.status_code != 200:
        _fail_not_found(resp, "read the memory use judge run", "Check the job id use-judge printed.")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    typer.echo(f"status: {body['status']}" + (f"  error: {body['error']}" if body.get("error") else ""))
    result = body.get("result")
    if not result:
        typer.echo("source: server")
        return
    typer.echo(
        f"model: {result['model'] or 'unresolved'}  calls: {result['calls_made']} of {result['calls_planned']}  "
        f"failed: {result['calls_failed']}  spent: ${result['spent_usd']:.2f} of ${result['max_usd']:.2f}"
        + (f"  priced by estimate: {result['calls_priced_by_estimate']}" if result.get("calls_priced_by_estimate") else "")
        + (f"  stopped: {result['stopped']}" if result.get("stopped") else "")
    )
    for item in result["items"]:
        typer.echo(
            f"  {item['item_id']} {_plain_excerpt(item['title'])}: loaded and judged {item['judged_loaded']}, "
            f"applied {item['applied_when_loaded']}, used {item['used_when_loaded']}; candidates judged "
            f"{item['judged_candidates']}, confirmed misses {item['confirmed_misses']}; unanswered {item['unanswered']}"
        )
    typer.echo("source: server")


@autopilot_app.command("run")
def autopilot_run(
    limit: int = typer.Option(0, "--limit", help="Judge at most this many proposals; 0 judges every open one"),
    rejected: bool = typer.Option(False, "--rejected", help="Judge again the proposals Agnes rejected"),
    as_json: bool = typer.Option(False, "--json", help="Print the raw results"),
):
    """Let Agnes judge the open memory proposals now.

    Agnes stores or rejects each one. Conflicts stay with people, unless more people independently back one
    newer version than the stored item and every other version and no person has settled it: then that version
    is applied and the others are closed. Source gaps that carry a contradiction are turned into contradictions
    first.
    """
    totals = {"approved": 0, "rejected": 0, "held": 0, "skipped": 0, "error": 0}
    results: list[dict] = []
    converted: list[str] = []
    merged: list[dict] = []
    held: set[str] = set()
    left = limit
    while True:
        batch = min(_AUTOPILOT_BATCH, left) if limit else _AUTOPILOT_BATCH
        if rejected:
            batch = limit or _AUTOPILOT_REJUDGE_LIMIT
        resp = api_post(
            "/api/memory/autopilot/runs",
            json={"limit": batch, "rejected": rejected},
            timeout=_AUTOPILOT_TIMEOUT_SECONDS,
        )
        if resp.status_code == 404:
            typer.echo("Failed to run the autopilot: brain_autopilot is off on this instance.", err=True)
            raise typer.Exit(1)
        if resp.status_code != 200:
            _fail(resp, "run the autopilot")
        run = resp.json()
        converted.extend((run.get("repaired") or {}).get("converted") or [])
        merged.extend((run.get("repaired") or {}).get("merged") or [])
        results.extend(r for r in run["results"] if r["outcome"] != "held" or r["proposal_id"] not in held)
        newly_held = {r["proposal_id"] for r in run["results"] if r["outcome"] == "held"} - held
        held.update(newly_held)
        for key in ("approved", "rejected", "skipped", "error"):
            totals[key] += int(run.get(key) or 0)
        totals["held"] = len(held)
        judged = int(run["approved"]) + int(run["rejected"]) + int(run["error"])
        used = run.get("budget_used")
        if limit:
            left -= int(used) if used is not None else judged
        if rejected or not run["remaining"] or not (judged or newly_held) or (limit and left <= 0):
            break
    if as_json:
        _echo_json(
            {
                **totals,
                "remaining": run["remaining"],
                "repaired": {"converted": converted, "merged": merged},
                "results": results,
            }
        )
        return
    for gap_id in converted:
        typer.echo(f"{gap_id}: source gap turned into a contradiction")
    for row in merged:
        typer.echo(f"{row['source_gap_id']}: source gap merged into contradiction {row['into']}")
    for row in results:
        if row["outcome"] in ("approved", "rejected", "error"):
            trimmed = ", trimmed" if row.get("trimmed") else ""
            typer.echo(
                f"{row['proposal_id']}: {row['outcome']}{trimmed} ({row['seconds']}s) {_plain_excerpt(row['reason'])}"
            )
    typer.echo(
        f"approved {totals['approved']}, rejected {totals['rejected']}, held for people {totals['held']}, "
        f"errors {totals['error']}, not reached {run['remaining']}"
    )


_KEPT_NARROW_REASONS = {
    "sensitive_domain": "in a sensitive domain",
    "secret": "holds a secret",
    "private_source": "from a private conversation",
    "deleted_domain": "linked to a deleted domain",
}


@autopilot_app.command("widen")
def autopilot_widen(
    dry_run: bool = typer.Option(False, "--dry-run", help="List what would reach everyone without changing it"),
    as_json: bool = typer.Option(False, "--json", help="Print the raw results"),
):
    """Widen company memory kept for a group so it reaches everyone.

    Needs Brain autopilot and corporate_memory_v2.autopilot_reach set to everyone. Items and open proposals in a
    sensitive domain, holding a secret or from a private conversation keep their reach. Safe to run again.
    """
    resp = api_post("/api/memory/autopilot/widenings", json={"dry_run": dry_run}, timeout=_AUTOPILOT_TIMEOUT_SECONDS)
    if resp.status_code == 404:
        typer.echo("Failed to widen memory: brain_autopilot is off on this instance.", err=True)
        raise typer.Exit(1)
    if resp.status_code == 409:
        typer.echo(
            "Failed to widen memory: corporate_memory_v2.autopilot_reach is not everyone on this instance.", err=True
        )
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp, "widen memory")
    body = resp.json()
    if as_json:
        _echo_json(body)
        return
    verb = "would reach" if body["dry_run"] else "now reaches"
    for row in body["items"]:
        typer.echo(f"{row['id']}: item {verb} everyone (was {row['from_scope']}) {_plain_excerpt(row['title'] or '')}")
    for row in body["proposals"]:
        typer.echo(f"{row['id']}: open proposal {verb} everyone {_plain_excerpt(row['title'] or '')}")
    for row in body["kept"]:
        reason = _KEPT_NARROW_REASONS.get(row["reason"], row["reason"])
        typer.echo(f"{row['id']}: {row['kind']} kept for its group, {reason}")
    prefix = "would widen" if body["dry_run"] else "widened"
    typer.echo(
        f"{prefix} {body['widened_items']} items and {body['widened_proposals']} open proposals, "
        f"kept {body['kept_narrow']} for their group"
    )
