from __future__ import annotations

import json
import sys

import typer

from cli.client import api_delete, api_get, api_put, error_detail

admin_search_key_app = typer.Typer(
    help="Store the API key for the artifact search models.",
    no_args_is_help=True,
)

_API = "/api/admin/search/api-key"
CHECK_TIMEOUT_S = 45.0
THROUGHPUT_TIMEOUT_S = 300.0


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_search_key_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show whether the search models' API key is stored."""
    resp = api_get(_API)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"search api key: {'set' if body.get('has_value') else 'unset'}")


@admin_search_key_app.command("set")
def set_key(
    value_stdin: bool = typer.Option(False, "--value-stdin", help="Read the key from stdin instead of a prompt"),
):
    """Store or replace the search models' API key.

    The key is read from a hidden prompt or from stdin, never from the
    command line. The embedding and re-ranking models receive it as a
    bearer token on their next call.
    """
    probe = api_get(_API)
    if probe.status_code != 200:
        _fail(probe)
    value = sys.stdin.readline().strip() if value_stdin else typer.prompt("search api key", hide_input=True)
    if not value:
        typer.echo("Error: empty value", err=True)
        raise typer.Exit(1)
    resp = api_put(_API, json={"value": value})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Search API key stored (encrypted in the server vault); the next search uses it.")


@admin_search_key_app.command("clear")
def clear_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt")):
    """Remove the search models' API key."""
    if not yes:
        typer.confirm("Clear the search API key? The search models are then called without one.", abort=True)
    resp = api_delete(_API)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo("Search API key cleared from the vault.")


admin_search_models_app = typer.Typer(
    help="Check the artifact search models.",
    no_args_is_help=True,
)


@admin_search_models_app.command("check")
def check_models(
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
    throughput: bool = typer.Option(
        False, "--throughput", help="Also time eight full-size chunks and estimate the hours to embed the rest"
    ),
):
    """Call the saved embedding and re-ranking models once and say what answered.

    Runs on the server with the saved settings and the stored key, so it
    tests what a search will use. Works before the better_search switch is
    on, which is the point: check, then switch on. Also reports how many
    collection chunks still need a vector of the active model; --throughput
    measures how fast the active model embeds them.
    """
    resp = api_get(
        "/api/admin/search/check",
        params={"throughput": "true"} if throughput else None,
        timeout=THROUGHPUT_TIMEOUT_S if throughput else CHECK_TIMEOUT_S,
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
    else:
        for part in ("embeddings", "reranker"):
            row = body[part]
            took = f" ({row['ms']} ms)" if "ms" in row else ""
            model = f" {row['model']}" if row.get("model") else ""
            typer.echo(f"{part}: {row['state']}{model}{took}")
            typer.echo(f"  {row['detail']}")
            if row.get("hint"):
                typer.echo(f"  {row['hint']}")
            breaker = row.get("breaker") or {}
            if breaker.get("paused"):
                effect = "searches use words only" if part == "embeddings" else "results are not re-ranked"
                typer.echo(
                    f"  paused after {breaker['failures']} failures in a row ({breaker['last_error']}); "
                    f"{effect}, next call in {breaker['retry_in_seconds']} s"
                )
        index = body.get("index")
        if index:
            typer.echo(f"index: {index['state']}")
            typer.echo(f"  {index['detail']}")
        if index and "chunks_total" in index:
            typer.echo(
                f"  chunks: {index['chunks_total']} total, {index['chunks_current_model']} with the active model, "
                f"{index['chunks_to_embed']} to embed"
            )
        if index and "artifacts_to_index" in index:
            count = (
                f"more than {index['artifacts_to_index']}" if index["artifacts_more"] else index["artifacts_to_index"]
            )
            typer.echo(f"  artifacts: {count} waiting for the search index")
        if index and "chunks_per_second" in index:
            rest = f", about {index['estimated_hours']} h for the rest" if "estimated_hours" in index else ""
            typer.echo(f"  speed: {index['chunks_per_second']} chunks/s{rest}")
        typer.echo("ready: yes" if body["ready"] else "ready: no")
    if not body["ready"]:
        raise typer.Exit(1)
