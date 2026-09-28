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


@docs_app.command("api")
def docs_api() -> None:
    """Render the API reference guide in the terminal (mirrors ``/documentation/api``)."""
    md_path = _api_reference_path()
    try:
        md_text = md_path.read_text(encoding="utf-8")
    except OSError:
        typer.echo(
            f"docs/api-reference.md missing (looked at {md_path})", err=True
        )
        raise typer.Exit(code=1)
    Console().print(Markdown(md_text))
