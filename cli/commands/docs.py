"""``agnes docs`` — read in-app documentation from the terminal.

Mirrors the server-rendered ``/documentation/api`` page so analysts can pull
the curated API reference up without leaving the terminal. The same content
is also exposed as the MCP tool ``documentation_api`` (see
``app/api/mcp_http.py``) for agent / Claude Desktop access — three surfaces
in lockstep so a public endpoint is reachable everywhere it can be looked up.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown

docs_app = typer.Typer(help="Read in-app documentation from the terminal.")


def _api_reference_candidates() -> list[Path]:
    """Where docs/api-reference.md can be, in lookup order.

    An installed CLI (the wheel from ``/cli/latest``) has no ``docs/``
    directory, so the wheel force-includes the file as
    ``cli/_docs/api-reference.md`` (pyproject.toml). A source checkout has
    only the original, the same file ``app.web.router.documentation_api``
    renders.
    """
    here = Path(__file__).resolve()
    return [
        here.parent.parent / "_docs" / "api-reference.md",
        here.parent.parent.parent / "docs" / "api-reference.md",
    ]


def _api_reference_path() -> Path:
    candidates = _api_reference_candidates()
    return next((p for p in candidates if p.is_file()), candidates[-1])


_SCOPES = ("auto", "local", "server")


def _bundled_api_reference() -> str:
    md_path = _api_reference_path()
    try:
        return md_path.read_text(encoding="utf-8")
    except OSError:
        typer.echo(f"docs/api-reference.md missing (looked at {md_path})", err=True)
        raise typer.Exit(code=1)


@docs_app.command("api")
def docs_api(
    scope: str = typer.Option(
        "auto",
        "--scope",
        help=(
            "auto (default: the server, falling back to the copy bundled with this CLI when the "
            "server cannot be reached or predates the reference) | server | local (bundled copy)"
        ),
    ),
) -> None:
    """Render the API reference guide in the terminal (mirrors ``/documentation/api``)."""
    from cli.client import AgnesMaintenanceError, AgnesTransportError, api_get, error_detail

    if scope not in _SCOPES:
        typer.echo(f"Invalid --scope {scope!r} — expected one of {_SCOPES}.", err=True)
        raise typer.Exit(1)
    if scope != "local":
        try:
            resp = api_get("/api/documentation/api-reference")
        except AgnesMaintenanceError:
            raise
        except AgnesTransportError as exc:
            if scope == "server":
                raise
            typer.echo(f"[scope] server unreachable ({exc}); showing the bundled copy", err=True)
            resp = None
        if resp is not None and resp.status_code == 200:
            Console().print(Markdown(resp.json().get("markdown", "")))
            typer.echo("source: server")
            return
        if resp is not None and (resp.status_code != 404 or scope == "server"):
            typer.echo(f"Failed: {error_detail(resp)}", err=True)
            raise typer.Exit(code=1)
        if resp is not None:
            typer.echo(f"[scope] the server has no API reference ({error_detail(resp)}); showing the bundled copy", err=True)
    Console().print(Markdown(_bundled_api_reference()))
    typer.echo("source: local (bundled with this CLI)")


# ── The user guide (app/user_docs/ on the server) ────────────────────────
#
# Server-only by construction: the pages ship inside the server image and are
# filtered by which features that instance has on, so there is no local copy
# to scope to (see command-ux.md → "Server-only reads"). Output ends with
# `source: server`.


@docs_app.command("list")
def docs_list(
    words: list[str] = typer.Argument(None, help="Search terms; omit to list every page"),
    limit: int = typer.Option(50, "--limit", help="Max pages"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List (or search) the user documentation on your server.

    Server-only: the pages ship with the server and depend on which features
    it has switched on, so there is nothing local to search.
    """
    import json as json_lib

    from cli.client import api_get, error_detail

    term = " ".join(words or []).strip()
    params: dict[str, object] = {"limit": limit}
    if term:
        params["q"] = term
    resp = api_get("/api/documentation", params=params)
    if resp.status_code == 404:
        typer.echo("This server predates the documentation pages; ask an admin to upgrade it.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    pages = data.get("pages", [])
    if json:
        typer.echo(json_lib.dumps({**data, "source": "server"}, indent=2, default=str))
        return
    if not pages:
        typer.echo(f"No documentation page matches '{term}'." if term else "No documentation pages on this server.")
        if term:
            typer.echo("Try fewer or different words, or `agnes docs list` for every page.")
        typer.echo("source: server")
        return
    section = None
    for p in pages:
        if not term and p.get("section") != section:
            section = p.get("section")
            typer.echo(f"\n{section}")
        typer.echo(f"  {p['slug']:26s} {p.get('title', '')}")
        if term and p.get("snippet"):
            typer.echo(f"  {'':26s} {p['snippet']}")
    typer.echo("\nRead one with: agnes docs show <slug>")
    typer.echo("source: server")


@docs_app.command("show")
def docs_show(
    slug: str = typer.Argument(..., help="Page slug, as `agnes docs list` prints it"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
    raw: bool = typer.Option(False, "--raw", help="Print the Markdown source instead of rendering it"),
) -> None:
    """Show one page of the user documentation."""
    import json as json_lib

    from cli.api_paths import encode_segment
    from cli.client import api_get, error_detail

    resp = api_get(f"/api/documentation/{encode_segment(slug)}")
    if resp.status_code == 404:
        typer.echo(f"No documentation page '{slug}' on this server.", err=True)
        typer.echo("Try: agnes docs list <words>  — to find the page's slug.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    page = resp.json()
    if json:
        typer.echo(json_lib.dumps({**page, "source": "server"}, indent=2, default=str))
        return
    text = f"# {page.get('title', slug)}\n\n{page.get('summary', '')}\n\n{page.get('markdown', '')}"
    if raw:
        typer.echo(text)
    else:
        Console().print(Markdown(text))
    typer.echo(f"\n{page.get('url', '')}\nsource: server")
