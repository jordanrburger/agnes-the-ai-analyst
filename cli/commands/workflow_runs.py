from __future__ import annotations

import json
import sys
import uuid
from typing import Any

import typer

from cli.client import api_get, api_post
from cli.commands.workflow import _fail, _resolve, workflow_app
from cli.lib.user_input import read_user_text, unreadable

form_app = typer.Typer(help="Start a workflow from its form.", no_args_is_help=True)
workflow_app.add_typer(form_app, name="form", rich_help_panel="Run and own")

_WORKFLOW = typer.Argument(
    ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
)


def _read_input(text: str) -> dict[str, Any]:
    if text == "-":
        raw = sys.stdin.read()
    elif text.startswith("@"):
        try:
            raw = read_user_text(text[1:])
        except OSError as exc:
            unreadable(text[1:], exc)
    else:
        raw = text
    try:
        value = json.loads(raw)
    except ValueError as exc:
        typer.echo(f"The input is not valid JSON: {exc}", err=True)
        raise typer.Exit(2) from exc
    if not isinstance(value, dict):
        typer.echo("The input must be a JSON object.", err=True)
        raise typer.Exit(2)
    return value


def _started(body: dict[str, Any], what: str) -> str:
    if body.get("created") is False:
        return f"Already started with this key: {what} {body['id']} ({body['state']})"
    return f"Started {what} {body['id']} ({body['state']})"


def _show(body: dict[str, Any], as_json: bool, line: str) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        typer.echo(line)


@workflow_app.command("run", rich_help_panel="Run and own")
def workflow_run(
    artifact_id: str = _WORKFLOW,
    key: str | None = typer.Option(None, "--key", help="The same key again returns the same run."),
    expect_activation: str | None = typer.Option(
        None, "--expect-activation", help="Refuse if the active activation is another one."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Start a live run of the active version (the owner)."""
    payload = {"idempotency_key": key} if key else {}
    if expect_activation is not None:
        payload["expected_activation_id"] = expect_activation
    resp = api_post(f"/api/workflows/{artifact_id}/runs", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    _show(body, as_json, _started(body, "run"))


@workflow_app.command("test-run", rich_help_panel="Run and own")
def workflow_test_run(
    artifact_id: str = _WORKFLOW,
    from_step: str | None = typer.Option(None, "--from-step", help="Start at this step; needs --seed-run."),
    seed_run: str | None = typer.Option(None, "--seed-run", help="A saved run whose outputs seed earlier steps."),
    replay: str | None = typer.Option(
        None, "--replay", help="An earlier run: the active version runs over its input and event context."
    ),
    expect_activation: str | None = typer.Option(
        None,
        "--expect-activation",
        help="Refuse if the active activation is another one (not with --from-step or --version).",
    ),
    key: str | None = typer.Option(None, "--key", help="The same key again returns the same run."),
    input_text: str | None = typer.Option(
        None, "--input", help="For a workflow that starts from a form: the answers as JSON, @FILE or - for stdin."
    ),
    version: int | None = typer.Option(
        None,
        "--version",
        min=1,
        help="Test this saved version instead of the active one. An Editor may test only a version the owner saved "
        "or one that was activated.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Start a test run: reads run live, writes are simulated."""
    payload: dict[str, Any] = {
        k: v
        for k, v in {
            "from_step": from_step,
            "seed_run_id": seed_run,
            "idempotency_key": key,
            "replay_run_id": replay,
            "version": version,
        }.items()
        if v
    }
    if expect_activation is not None:
        payload["expected_activation_id"] = expect_activation
    if input_text is not None:
        payload["input"] = _read_input(input_text)
    resp = api_post(f"/api/workflows/{artifact_id}/test-runs", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    _show(body, as_json, _started(body, "test run"))


def _filter_params(since: str | None, until: str | None, status: list[str] | None, mode: str | None) -> list[tuple]:
    pairs = [("since", since), ("until", until), ("mode", mode)]
    return [(k, v) for k, v in pairs if v] + [("status", g) for g in (status or [])]


_SINCE = typer.Option(
    None, "--since", help="Runs created at or after this timezone-aware time, e.g. 2026-10-01T00:00:00Z."
)
_UNTIL = typer.Option(None, "--until", help="Runs created before this timezone-aware time (default: now).")
_STATUS = typer.Option(None, "--status", help="running, needs_you, failed, stopped or finished. Repeat to combine.")
_MODE = typer.Option(None, "--mode", help="live or test; default both.")


@workflow_app.command("runs", rich_help_panel="Read")
def workflow_runs(
    artifact_id: str = _WORKFLOW,
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    before: str | None = typer.Option(None, "--before", help="A run id: only runs older than it."),
    since: str | None = _SINCE,
    until: str | None = _UNTIL,
    status: list[str] | None = _STATUS,
    mode: str | None = _MODE,
    as_json: bool = typer.Option(False, "--json"),
):
    """List a workflow's runs, newest first."""
    params = [("limit", limit), *([("before", before)] if before else []), *_filter_params(since, until, status, mode)]
    resp = api_get(f"/api/workflows/{artifact_id}/runs", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for run in body["data"]:
        version = run.get("definition_version")
        shown = f"  version {version}" if version is not None else ""
        typer.echo(f"{run['id']}  {run['mode']}  {run['state']}  {run['trigger_kind']}  {run['created_at']}{shown}")
    if not body["data"]:
        typer.echo("No runs yet.")


@workflow_app.command("runs-summary", rich_help_panel="Read")
def workflow_runs_summary(
    artifact_id: str = _WORKFLOW,
    since: str | None = _SINCE,
    until: str | None = _UNTIL,
    status: list[str] | None = _STATUS,
    mode: str | None = _MODE,
    as_json: bool = typer.Option(False, "--json"),
):
    """Summarize a workflow's runs: how many, steps run and cost.

    Counts the runs created in a period (default: the last 30 days), their executed steps and their cost.
    """
    resp = api_get(f"/api/workflows/{artifact_id}/runs/summary", params=_filter_params(since, until, status, mode))
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    pending = "" if body.get("cost_final", True) else " (not final: steps still running or not known yet)"
    average = body["average_usd"] if body["average_usd"] is not None else "-"
    typer.echo(f"Runs {body['runs']}  Steps executed {body['steps_executed']}")
    typer.echo(f"Total cost ${body['total_usd']}{pending}  Average per run ${average}")
    typer.echo(f"From {body['since']} to {body['until']}")


@workflow_app.command("run-show", rich_help_panel="Read")
def workflow_run_show(run_id: str = typer.Argument(..., metavar="RUN"), as_json: bool = typer.Option(False, "--json")):
    """Show a run: steps, attempts, receipts and the paths it exercised."""
    resp = api_get(f"/api/workflow-runs/{run_id}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    run = body["run"]
    typer.echo(f"{run['id']}  {run['mode']}  {run['state']}" + (f"  {run['error']}" if run.get("error") else ""))
    for step in body["steps"]:
        state = step["state"]
        if state == "failed" and (step.get("decision") or {}).get("cancelled") is True:
            state = "cancelled"
        typer.echo(f"  {step['step_path']}  {state}  attempts {step['attempts']}")
    for inv in body["invocations"]:
        hint = (
            f"  settle it: agnes workflow reconcile {inv['run_id']} {inv['id']} --sent|--not-sent"
            if inv.get("can_reconcile")
            else ""
        )
        typer.echo(
            f"  action {inv['contract_name']}  {inv['state']}  attempts {len(inv['attempts'])}  id {inv['id']}{hint}"
        )
    if body.get("reduced"):
        return
    paths = body["paths"]
    typer.echo(f"Exercised: {', '.join(paths['exercised']) or 'none'}")
    if paths["not_exercised"]:
        typer.echo(f"Not exercised: {', '.join(paths['not_exercised'])}")
    if paths["simulated_writes"]:
        typer.echo(f"Simulated writes: {', '.join(paths['simulated_writes'])}")


@workflow_app.command("cancel", rich_help_panel="Run and own")
def workflow_cancel(run_id: str = typer.Argument(..., metavar="RUN"), as_json: bool = typer.Option(False, "--json")):
    """Stop a run and every run nested in it."""
    resp = api_post(f"/api/workflow-runs/{run_id}/cancel", json={})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    _show(body, as_json, "Already finished." if body["already_finished"] else f"Cancelling run {body['run_id']}")


@workflow_app.command("rerun", rich_help_panel="Run and own")
def workflow_rerun(run_id: str = typer.Argument(..., metavar="RUN"), as_json: bool = typer.Option(False, "--json")):
    """Run a failed live run again from its failed step.

    The owner or an active deputy, once per run. The new run takes over every step that succeeded, without running
    or approving it again, and runs the rest.
    """
    resp = api_post(f"/api/workflow-runs/{run_id}/rerun", json={})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    taken = [step["step_path"] for step in body.get("takes_over") or []]
    line = f"Started run {body['id']} ({body['state']}), running {run_id} again from its failed step"
    if taken:
        line += f"; takes over {len(taken)} {'step' if len(taken) == 1 else 'steps'}: {', '.join(taken)}"
    _show(body, as_json, line)


@workflow_app.command("reconcile", rich_help_panel="Run and own")
def workflow_reconcile(
    run_id: str = typer.Argument(..., metavar="RUN"),
    invocation_id: str = typer.Argument(..., metavar="ACTION", help="The action's id from `workflow run-show`."),
    sent: bool = typer.Option(False, "--sent", help="The outside service did take it."),
    not_sent: bool = typer.Option(False, "--not-sent", help="Nothing was sent."),
    note: str | None = typer.Option(None, "--note", help="What you checked, kept with the receipt."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Say whether an action of unknown outcome was sent.

    Check the outside service first. The workflow's owner, an active deputy, or the person whose connection made the send can settle it; the run then carries on.
    """
    if sent == not_sent:
        typer.echo("Give exactly one of --sent or --not-sent.", err=True)
        raise typer.Exit(2)
    payload: dict[str, Any] = {"outcome": "accepted" if sent else "not_sent"}
    if note:
        payload["note"] = note
    resp = api_post(f"/api/workflow-runs/{run_id}/invocations/{invocation_id}/reconcile", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    done = "Already settled" if body["already_decided"] else "Settled"
    _show(body, as_json, f"{done}: the action is {body['state']}; the run carries on.")


@form_app.command("show")
def form_show(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Show the form that starts a workflow.

    Lists its fields and the activation it belongs to.
    """
    resp = api_get(f"/api/workflows/{artifact_id}/form")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body.get('title') or body['artifact_id']}: {body.get('goal') or ''}")
    required = set(body["fields"].get("required") or [])
    for name, spec in body["fields"]["properties"].items():
        kind = "one of " + ", ".join(spec["enum"]) if "enum" in spec else spec["type"]
        typer.echo(f"  {name}  {kind}  {'required' if name in required else 'optional'}")
    if not body["can_submit"]:
        typer.echo("The workflow is paused: it cannot be submitted now.")


@form_app.command("submit")
def form_submit(
    artifact_id: str = _WORKFLOW,
    input_text: str = typer.Option(..., "--input", help="The answers as JSON, @FILE or - for stdin."),
    key: str | None = typer.Option(None, "--key", help="Send the same key and input again to get the same run."),
    activation: str | None = typer.Option(
        None, "--activation", help="The form's activation id; read from the server when omitted."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Submit the form and start a run.

    Prints the key first, so a lost answer can be retried safely with --key.
    """
    answers = _read_input(input_text)
    if activation is None:
        shown = api_get(f"/api/workflows/{artifact_id}/form")
        if shown.status_code != 200:
            _fail(shown)
        activation = shown.json()["activation_id"]
    idempotency_key = key or uuid.uuid4().hex
    typer.echo(f"Submitting with key {idempotency_key} on activation {activation}.", err=True)
    typer.echo(f"If the answer is lost, send the same again with --key {idempotency_key}.", err=True)
    resp = api_post(
        f"/api/workflows/{artifact_id}/form-runs",
        json={"activation_id": activation, "input": answers, "idempotency_key": idempotency_key},
    )
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    verb = "Started" if body["created"] else "Already started"
    _show(
        {**body, "idempotency_key": idempotency_key},
        as_json,
        f"{verb} run {body['run_id']} ({body['state']}); key {idempotency_key}",
    )


@form_app.command("list")
def form_list(
    artifact_id: str = _WORKFLOW,
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your submissions of the form as receipts (the owner sees everyone's)."""
    resp = api_get(f"/api/workflows/{artifact_id}/form-runs", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    for receipt in body["data"]:
        typer.echo(f"{receipt['run_id']}  {receipt['state']}  {receipt['submitted_at']}")
    if not body["data"]:
        typer.echo("No submissions yet.")
