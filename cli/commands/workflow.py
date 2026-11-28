from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.lib.user_input import read_user_text_or_stdin, unreadable

workflow_app = typer.Typer(help="Write, check and read workflows.", no_args_is_help=True)

_FILE = typer.Argument(..., metavar="FILE", help="A workflow as YAML or JSON; - reads standard input.")


def _read(file: str) -> str:
    try:
        return read_user_text_or_stdin(file)
    except OSError as exc:
        unreadable(file, exc)


def _body(file: str) -> dict[str, Any]:
    return {"yaml": _read(file)}


def _resolve(ctx: typer.Context, value: str) -> str:
    from cli.commands import artifact

    return artifact._resolve_ref(ctx, value)


_CODE_WORDS = {
    "artifact_not_found": "no workflow with this id that you can open; find it with agnes workflow list. "
    "After a handover only the new owner opens it",
    "not_a_workflow": "this artifact is not a workflow",
    "not_found": "not found, or there is nothing here for you",
}


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("error") == "feature_disabled":
        typer.echo(
            "Workflows are not turned on for this server. An admin enables them in the server settings.", err=True
        )
    elif isinstance(detail, dict):
        message = detail.get("message") or _CODE_WORDS.get(str(detail.get("error"))) or detail.get("error")
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        for issue in detail.get("errors") or []:
            typer.echo(f"  {issue['path']}: {issue['message']} [{issue['code']}]", err=True)
        if detail.get("hint"):
            typer.echo(f"  hint: {detail['hint']}", err=True)
    elif isinstance(detail, list) and all(isinstance(item, dict) for item in detail):
        typer.echo(f"Error: the request was refused (HTTP {resp.status_code}):", err=True)
        for item in detail:
            where = ".".join(str(part) for part in item.get("loc") or [] if part != "body")
            typer.echo(f"  {where or 'request'}: {item.get('msg')}", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {detail or resp.text or ''}", err=True)
    raise typer.Exit(1)


def _read_ops(ops_file: str) -> list[Any]:
    try:
        ops = json.loads(_read(ops_file))
    except json.JSONDecodeError as exc:
        typer.echo(f"Error: {ops_file} is not JSON: {exc}", err=True)
        raise typer.Exit(1) from None
    if not isinstance(ops, list):
        typer.echo(f"Error: {ops_file} holds a JSON list of edit operations.", err=True)
        raise typer.Exit(1)
    return ops


def _issues(label: str, issues: list[dict]) -> None:
    for issue in issues:
        typer.echo(f"  {label} {issue['path']}: {issue['message']} [{issue['code']}]")


@workflow_app.command("dsl", rich_help_panel="Write")
def workflow_dsl(
    instance: bool = typer.Option(False, "--instance", help="Read it for a service workflow (admins)."),
    contract: list[str] | None = typer.Option(
        None, "--contract", help="Only this action's full contract; repeat it for more."
    ),
    brief: bool = typer.Option(False, "--brief", help="Each action as its name, title, effect and description."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the workflow language and the actions a call step may use."""
    params: dict[str, Any] = {}
    if instance:
        params["instance"] = "true"
    if contract:
        params["contract"] = contract
    if brief:
        params["brief"] = "true"
    resp = api_get("/api/workflows/dsl", params=params or None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json or contract:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Workflow language, version {body['dsl_version']}. Actions a call step may use:")
    for action in body["contracts"]:
        if brief:
            typer.echo(f"  {action['name']}  {action['effect']}: {action['description']}")
            continue
        destinations = ", ".join(d["path"] for d in action["destinations"]) or "none"
        typer.echo(f"  {action['name']}  {action['effect']}, retry {action['retry']}, destination: {destinations}")
    typer.echo("One action's full contract: agnes workflow dsl --contract <name>")
    typer.echo("The full JSON Schema: agnes workflow dsl --json")


@workflow_app.command("templates", rich_help_panel="Write")
def workflow_templates(
    department: str | None = typer.Option(None, "--department", help="Only this department's templates."),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the curated workflow templates, by department.

    A template is a starting point the designer adapts to your case.
    """
    resp = api_get("/api/workflows/templates", params={"department": department} if department else None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not body["templates"]:
        typer.echo("No templates.")
        return
    for name in body["departments"]:
        typer.echo(name)
        for template in (t for t in body["templates"] if t["department"] == name):
            needs = "" if template["available"] else f"  (not turned on here: {', '.join(template['missing'])})"
            typer.echo(f"  {template['id']}  {template['title']}{needs}")
    typer.echo("Read one: agnes workflow template <id>")


@workflow_app.command("template", rich_help_panel="Write")
def workflow_template(
    template_id: str = typer.Argument(..., metavar="TEMPLATE"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one workflow template and its definition as YAML.

    Nothing is saved.
    """
    resp = api_get(f"/api/workflows/templates/{quote(template_id, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body['title']} ({body['department']})")
    typer.echo(body["summary"])
    if not body["available"]:
        typer.echo(f"Not turned on here: {', '.join(body['missing'])}")
    typer.echo("")
    typer.echo(body["yaml"].rstrip())


@workflow_app.command("recipients", rich_help_panel="Read")
def workflow_recipients(
    workflow: str = typer.Argument(..., metavar="WORKFLOW"),
    step: str = typer.Option(..., "--step", help="The agnes.recipients step to preview."),
    version: int | None = typer.Option(None, "--version", help="A saved version; default the newest."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Preview who a recipients step would contact now. Nothing is sent.

    Runs the step's query read-only with the owner's data access. The owner only.
    """
    payload: dict = {"step": step, **({"version": version} if version else {})}
    resp = api_post(f"/api/workflows/{quote(workflow, safe='')}/recipients-preview", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    state = "a run now would fail before anyone is contacted" if body["over_cap"] else "within the limit"
    typer.echo(f"Step {body['step']}: {body['count']} people, at most {body['cap']} per run ({state}).")
    for person in body["recipients"]:
        address = person.get("email") or person.get("phone") or ""
        typer.echo(f"  {person['key']}  {person.get('name') or ''}  {address}")
    if body["skipped_count"]:
        typer.echo(f"Skipped {body['skipped_count']} rows:")
        for row in body["skipped"]:
            typer.echo(f"  {row.get('key') or '(no key)'}: {row['reason']}")


@workflow_app.command("validate", rich_help_panel="Write")
def workflow_validate(
    file: str = _FILE,
    instance: bool = typer.Option(False, "--instance", help="Check it as a service workflow (admins)."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Check a workflow without saving it."""
    payload = _body(file)
    if instance:
        payload["instance"] = True
    resp = api_post("/api/workflows/validate", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    elif body["valid"]:
        typer.echo(f"Valid. Digest {body['digest']}")
        _issues("warning", body["warnings"])
    else:
        typer.echo(f"{len(body['errors'])} problem(s):")
        _issues("error", body["errors"])
        _issues("warning", body["warnings"])
    if not body["valid"]:
        raise typer.Exit(1)


@workflow_app.command("edit-preview", rich_help_panel="Write")
def workflow_edit_preview(
    artifact_id: str = typer.Argument(
        ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
    ),
    ops_file: str = typer.Option(
        ..., "--ops", metavar="FILE", help="The edit operations as a JSON list; - reads standard input."
    ),
    version: int | None = typer.Option(
        None, "--version", min=1, help="The version the edits start from; the newest by default."
    ),
    made_on: int | None = typer.Option(
        None,
        "--made-on",
        min=1,
        help="The older version the operations were written against; a case edit whose decision's cases "
        "changed since is skipped.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Preview edits to a workflow without saving them.

    Applies the operations to a saved version and checks the result as saving would. Editors only.

    The operations are a JSON list of objects, each with op and its fields: set {step, field, value} (step null
    for the workflow itself; field a dotted path such as title, input.channel or budget.usd; value null clears
    it), set_binding {name, value}, remove_binding {name}, insert {slot, kind, title, name}, move {step, slot},
    delete {step}, add_case {step, when, at}, remove_case {step, index}, add_branch {step, branch, kind} and
    remove_branch {step, branch}. A slot is {"list": {"owner": a step or null, "part": "do", "case:N" or
    "default"}, "after": a step or null}. Every operation is described in agnes workflow dsl --json, under
    editor.operations. To save the result, run agnes workflow update WORKFLOW --ops FILE --base-version N.
    """
    ops = _read_ops(ops_file)
    payload: dict[str, Any] = {"ops": ops, **({"base_version": version} if version else {})}
    if made_on:
        payload["made_on"] = {"version": made_on, "count": len(ops)}
    resp = api_post(f"/api/workflows/{artifact_id}/edits/preview", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        applied = [o for o in body["ops"] if o["applied"]]
        typer.echo(
            f"Edits to v{body['base_version']} (newest v{body['head_version']}): "
            f"{len(applied)} of {len(body['ops'])} applied. Nothing is saved."
        )
        for result in body["ops"]:
            if not result["applied"]:
                typer.echo(f"  #{result['index']} not applied: {result['reason']}")
            elif result.get("name"):
                typer.echo(f"  #{result['index']} added the step {result['name']}")
        for change in body["changes"]["steps"]:
            typer.echo(f"  {change['change']}: {change['name']}")
        if body["changes"]["other"]:
            typer.echo(f"  workflow keys changed: {', '.join(body['changes']['other'])}")
        if body["valid"]:
            typer.echo("Valid.")
        else:
            typer.echo(f"{len(body['errors'])} problem(s):")
            _issues("error", body["errors"])
        _issues("warning", body["warnings"])
        if body.get("next_runs"):
            typer.echo(f"Next runs (UTC): {', '.join(body['next_runs'])}")
        typer.echo("")
        typer.echo(body["yaml"].rstrip())
    if not body["valid"]:
        raise typer.Exit(1)


@workflow_app.command("import-bpmn", rich_help_panel="Write")
def workflow_import_bpmn(
    file: str = typer.Argument(..., metavar="FILE", help="A BPMN 2.0 file (.bpmn or .xml); - reads standard input."),
    process: str | None = typer.Option(
        None, "--process", help="The process id to convert when the file holds several."
    ),
    draft_out: str | None = typer.Option(None, "--draft-out", help="Write the draft workflow (YAML) to this file."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Turn a BPMN file into a workflow draft; nothing is saved.

    Prints a report of what each element became and which ones were not carried over.
    """
    payload: dict[str, Any] = {"xml": _read(file)}
    if process is not None:
        payload["process"] = process
    resp = api_post("/api/workflows/bpmn-drafts", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if draft_out and body.get("yaml"):
        try:
            Path(draft_out).write_text(body["yaml"], encoding="utf-8")
        except OSError as exc:
            typer.echo(f"Error: cannot write {draft_out}: {exc.strerror or exc}", err=True)
            raise typer.Exit(1) from None
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    report = body["report"]
    summary = report["summary"]
    typer.echo(
        f"Process {report['process']['id']}: {summary.get('mapped', 0)} mapped, {summary.get('approximated', 0)} "
        f"approximated, {summary.get('not_carried', 0)} not carried, {summary.get('ignored', 0)} ignored."
    )
    for element in report["elements"]:
        if element["outcome"] == "mapped" and not element["reason"]:
            continue
        label = element["name"] or element["id"]
        typer.echo(f"  {element['outcome']}: {element['type']} {label!r} [{element['id']}]")
        if element["became"]:
            typer.echo(f"    became: {element['became']}")
        if element["reason"]:
            typer.echo(f"    why: {element['reason']}")
    if report["bindings_to_fill"]:
        typer.echo("Bindings to fill before saving:")
        for binding in report["bindings_to_fill"]:
            lane = f", lane {binding['lane']}" if binding.get("lane") else ""
            typer.echo(f"  {binding['name']} ({binding['kind']}{lane}): used by {', '.join(binding['used_by'])}")
            for hint in binding.get("hints") or []:
                typer.echo(f"    hint from the file: {hint}")
    for note in report["notes"]:
        typer.echo(f"Note: {note}")
    validation = body["validation"]
    typer.echo(
        "The draft is valid." if validation["valid"] else f"The draft has {len(validation['errors'])} problem(s):"
    )
    _issues("error", validation["errors"])
    _issues("warning", validation["warnings"])
    if body.get("yaml") is None:
        typer.echo("No YAML was produced because the draft is not valid; use --json to read it.")
    elif draft_out:
        typer.echo(f"Draft written to {draft_out}. Fill the bindings, then: agnes workflow create {draft_out}")
    else:
        typer.echo("")
        typer.echo(body["yaml"])


@workflow_app.command("list", rich_help_panel="Read")
def workflow_list(
    limit: int = typer.Option(100, "--limit", min=1, max=10000, help="At most this many."),
    query: str | None = typer.Option(None, "--query", help="Only workflows whose title holds every word, any case."),
    active: bool | None = typer.Option(
        None, "--active/--not-active", help="Only workflows with an active version, or only those without one."
    ),
    mine: bool = typer.Option(False, "--mine", help="Only the workflows you own."),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the workflows you can open.

    Server-only: workflows are kept on the server and never pulled locally, so there is no --scope; the
    output ends with source: server.
    """
    params: dict[str, Any] = {"limit": limit}
    if query:
        params["q"] = query
    if active is not None:
        params["active"] = "true" if active else "false"
    if mine:
        params["mine"] = "true"
    resp = api_get("/api/workflows", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows and len(params) > 1:
        typer.echo("No workflow matches; drop --query, --active, --not-active or --mine to see them all.")
    elif not rows:
        typer.echo("No workflows yet. Write one: agnes workflow create FILE")
    for row in rows:
        paused = f", paused ({row['paused_reason']})" if row.get("paused_reason") else ""
        active = f"active v{row['active_version']}" if row.get("active_version") else "not activated"
        typer.echo(f"[{row['artifact_id']}] {row.get('title')}  latest v{row.get('latest_version')}, {active}{paused}")
    if body.get("truncated"):
        typer.echo(f"The list may be incomplete (newest {limit} shown); raise --limit or look a workflow up by id.")
    if body.get("note"):
        typer.echo(body["note"])
    typer.echo("source: server")


@workflow_app.command("show", rich_help_panel="Read")
def workflow_show(
    artifact_id: str = typer.Argument(
        ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
    ),
    version: int | None = typer.Option(None, "--version", min=1, help="A version number; the latest by default."),
    versions_before: int | None = typer.Option(
        None, "--versions-before", min=1, help="Page the version list: only versions below this number."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a workflow and the definition of one version."""
    params = {k: v for k, v in {"version": version, "versions_before": versions_before}.items() if v is not None}
    resp = api_get(f"/api/workflows/{artifact_id}", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    owner = body.get("owner_email") or body.get("owner_name") or body.get("owner_user_id")
    typer.echo(f"{body.get('title')} [{body['artifact_id']}], owner {owner}")
    if body.get("artifact_status") == "trashed":
        typer.echo("In the trash: it does not run. Restore it with agnes artifact restore.")
    active = body.get("active_version")
    typer.echo(f"Active: v{active}" if active else "Active: no version is active")
    if body.get("paused"):
        typer.echo(f"Paused: {body['paused']['reason']}")
    typer.echo("Versions: " + ", ".join(f"v{v['version_number']}" for v in body["versions"]))
    if body.get("versions_next_before"):
        typer.echo(f"More versions: --versions-before {body['versions_next_before']}")
    chosen = body.get("version")
    if chosen:
        typer.echo(f"v{chosen['version_number']} digest {chosen['digest']}")
        if chosen.get("test_refusal"):
            typer.echo(chosen["test_refusal"])
        for drift in chosen["contract_drift"]:
            typer.echo(f"  contract {drift['name']} {drift['code']} since this version was written")
        typer.echo("")
        typer.echo(chosen["yaml"])


@workflow_app.command("create", rich_help_panel="Write")
def workflow_create(
    file: str = _FILE,
    title: str | None = typer.Option(None, "--title", help="The artifact's title; the workflow name by default."),
    instance: bool = typer.Option(
        False,
        "--instance",
        help="Create a service workflow: owned by Agnes, run by admins, it may only start its granted job (admins).",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save a new workflow. Nothing is activated or run."""
    payload = _body(file)
    if title:
        payload["title"] = title
    if instance:
        payload["instance"] = True
    resp = api_post("/api/workflows", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Saved workflow {body['artifact_id']} as v{body['version_number']} ({body['digest']})")
    _issues("warning", body["warnings"])


@workflow_app.command("update", rich_help_panel="Write")
def workflow_update(
    artifact_id: str = typer.Argument(
        ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
    ),
    file: str | None = typer.Argument(
        None, metavar="FILE", help="A workflow as YAML or JSON; - reads standard input. Leave it out with --ops."
    ),
    ops_file: str | None = typer.Option(
        None,
        "--ops",
        metavar="FILE",
        help="Edit operations as a JSON list, applied to --base-version as edit-preview shows; - reads standard input.",
    ),
    base_version: int = typer.Option(..., "--base-version", min=1, help="The version your change starts from."),
    note: str | None = typer.Option(None, "--note", help="What changed."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save a new version of a workflow (Editors).

    Give the whole definition as FILE, or the edits with --ops. With --ops nothing is saved unless every operation
    applies and the result is valid.
    """
    if (file is None) == (ops_file is None):
        typer.echo("Error: give the definition as FILE or the edits with --ops, one of the two.", err=True)
        raise typer.Exit(2)
    payload = _body(file) if file is not None else {"definition": _edited(artifact_id, ops_file, base_version)}
    payload["base_version"] = base_version
    if note:
        payload["note"] = note
    resp = api_post(f"/api/workflows/{artifact_id}/versions", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Saved v{body['version_number']} of {body['artifact_id']} ({body['digest']})")
    _issues("warning", body["warnings"])


def _edited(artifact_id: str, ops_file: str, base_version: int) -> dict[str, Any]:
    payload = {"ops": _read_ops(ops_file), "base_version": base_version}
    resp = api_post(f"/api/workflows/{artifact_id}/edits/preview", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    skipped = [result for result in body["ops"] if not result["applied"]]
    for result in skipped:
        typer.echo(f"  #{result['index']} not applied: {result['reason']}", err=True)
    if not body["valid"]:
        for issue in body["errors"]:
            typer.echo(f"  error {issue['path']}: {issue['message']} [{issue['code']}]", err=True)
    if skipped or not body["valid"]:
        typer.echo("Nothing is saved. Check the edits with agnes workflow edit-preview.", err=True)
        raise typer.Exit(1)
    return body["definition"]


@workflow_app.command("restore", rich_help_panel="Write")
def workflow_restore(
    artifact_id: str = typer.Argument(
        ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
    ),
    version: int = typer.Argument(..., min=1, help="The version whose definition to save again."),
    base_version: int = typer.Option(..., "--base-version", min=1, help="The head version you looked at."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save an older version again as a new one (Editors); activation is unchanged."""
    resp = api_post(f"/api/workflows/{artifact_id}/versions/{version}/restore", json={"base_version": base_version})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Saved v{body['version_number']} of {body['artifact_id']} from v{body['restored_from']}")
    _issues("warning", body["warnings"])


@workflow_app.command("tasks", rich_help_panel="Run and own")
def workflow_tasks(
    as_json: bool = typer.Option(False, "--json"),
    limit: int = typer.Option(100, "--limit"),
    workflow: str | None = typer.Option(
        None, "--workflow", callback=_resolve, help="Only this workflow's tasks: its id, share id, or link."
    ),
):
    """List the workflow steps waiting for your answer.

    Answering is done in the web app, never here.
    """
    query = f"limit={limit}" + (f"&artifact_id={quote(workflow, safe='')}" if workflow else "")
    resp = api_get(f"/api/workflow-tasks?{query}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    items = body["data"]
    if not items:
        typer.echo("No workflow steps are waiting for your answer.")
        return
    for item in items:
        typer.echo(
            f"{item['id']}  step {item['step']}  workflow {item.get('artifact_id') or '-'}  expires {item['expires_at']}"
        )
    typer.echo("Answering needs you in the web app; the command line only lists.")


@workflow_app.command("approvals", rich_help_panel="Run and own")
def workflow_approvals(
    as_json: bool = typer.Option(False, "--json"),
    limit: int = typer.Option(100, "--limit"),
    workflow: str | None = typer.Option(
        None, "--workflow", callback=_resolve, help="Only this workflow's approvals: its id, share id, or link."
    ),
):
    """List the workflow actions waiting for your approval.

    Approving or rejecting is done in the web app, never here.
    """
    query = f"limit={limit}" + (f"&artifact_id={quote(workflow, safe='')}" if workflow else "")
    resp = api_get(f"/api/workflow-approvals?{query}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    items = body["data"]
    if not items:
        typer.echo("No workflow actions are waiting for you.")
        return
    for item in items:
        typer.echo(
            f"{item['id']}  {item.get('contract') or '-'}  step {item.get('step') or '-'}  expires {item['expires_at']}"
        )
        stuck = item.get("approver_unavailable")
        if stuck:
            who = f"The approving agent {stuck['agent_name']}" if stuck.get("agent_name") else "The approving agent"
            typer.echo(
                f"    {who} could not answer because of an error. Try again or hand it to a person in the web app."
            )
    typer.echo("Approving or rejecting needs a person in the web app; the command line only lists.")
