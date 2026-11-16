from __future__ import annotations

import typer

from cli.client import api_post, error_detail

admin_artifact_guests_app = typer.Typer(
    help="End artifact guest sessions and replace the guest sign-in key.", no_args_is_help=True
)

_API = "/api/admin/artifact-guests"


def _fail(resp, context: str) -> None:
    typer.echo(f"[err] {context}: server returned {resp.status_code}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@admin_artifact_guests_app.command("end-sessions")
def end_sessions():
    """End every artifact guest session and unused sign-in code at once.

    Works whether or not artifact guests are switched on; it is the step to run when turning guests off could
    not end their sessions. Members are not affected. Admin only.
    """
    resp = api_post(f"{_API}/end-sessions")
    if resp.status_code != 200:
        _fail(resp, "artifact-guests end-sessions")
    typer.echo("Every artifact guest session and unused sign-in code has ended.")


@admin_artifact_guests_app.command("rotate-key")
def rotate_key():
    """Replace the key that guest sign-in codes and links are checked with.

    The server makes the new key itself and never shows it. Every guest session and every unused sign-in code
    and link ends; guests sign in again with a new code. Admin only.
    """
    resp = api_post(f"{_API}/challenge-key/rotate")
    if resp.status_code != 200:
        _fail(resp, "artifact-guests rotate-key")
    typer.echo("The guest sign-in key was replaced. Every guest session and unused sign-in code has ended.")
