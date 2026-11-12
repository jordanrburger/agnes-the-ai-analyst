"""`agnes search` — unified knowledge search (K2, #797).

One query fans out server-side over document Collections (hybrid
lexical+vector), the corporate-memory knowledge base (fulltext), the
table catalog (lexical cards), business metrics, and the glossary.
Table hits carry a pivot hint — query them with SQL via `agnes query`.
Metric hits link to /semantic-layer?tab=all_metrics; glossary hits show the term
definition inline.
"""

from __future__ import annotations

import json as json_lib

import typer

from cli.edition import is_app_edition, refuse_in_app
from cli.lib.client_session import search_session_params
from cli.v2_client import V2ClientError, api_get_json

#: Canonical scope vocabulary (`.claude/skills/agnes-conventions/references/
#: command-ux.md` → "Scope and origin"): `auto` is the default — everywhere
#: the caller can actually reach — with `server`/`local` as explicit
#: overrides. `--local` remains a frozen legacy shorthand.
_SCOPES = ("auto", "server", "local")


def _open_suffix(hit: dict) -> str:
    """Render a hit's `open` routing (spec §5.9) as a trailing annotation.

    `--scope server` hits carry `open` from the endpoint; `--scope local`
    hits (offline `local_search`) carry none, so this is silent for them
    rather than printing a misleading destination.
    """
    route = hit.get("open")
    if not route:
        return ""
    native = route.get("native")
    if native:
        return f"  [native: {native.get('key')}]"
    path = route.get("path")
    if path:
        return f"  [web: {path}]"
    return ""


#: What "the server could not be reached" means: a transport failure
#: (DNS, connect, timeout, TLS). Any HTTP STATUS is an answer from the
#: server and must not be swallowed by a fallback — a 401 is a credential
#: problem, not an offline one.
def _server_unreachable_types():
    import httpx

    return (httpx.HTTPError,)


_UNREACHABLE = _server_unreachable_types()


def _local_body(query: str, k: int, *, flag_hint: str) -> dict:
    """The offline half: documents `agnes pull` already put in the
    workspace. Labelled `source: local` so every caller — human, `--json`,
    or the MCP tool — can see which half answered."""
    from pathlib import Path as _Path

    from cli.config import get_workspace_root
    from src.search.local import local_search

    ws = get_workspace_root()
    if not ws:
        typer.echo(f"No workspace configured — run `agnes init` (or drop {flag_hint}).", err=True)
        raise typer.Exit(1)
    typer.echo("offline scope: documents only — knowledge + catalog need the server", err=True)
    return {"query": query, "results": local_search(query, workspace=_Path(ws), k=k), "source": "local"}


def search(
    query: str = typer.Argument(..., help="Search query"),
    k: int = typer.Option(10, "--k", "--limit", help="Max results"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
    local: bool = typer.Option(
        False,
        "--local",
        help=(
            "Shorthand for --scope local: search knowledge artifacts pulled by "
            "`agnes pull` (offline; documents only — knowledge rules are already "
            "in .claude/rules/, the table catalog needs the server)"
        ),
    ),
    scope: str | None = typer.Option(
        None,
        "--scope",
        help=(
            "auto (default: the server, falling back to the local index when the server "
            "cannot be reached) | server (documents + knowledge + company decisions + catalog + "
            "metrics + glossary + plugins) | local (offline, documents only)"
        ),
    ),
):
    """One query across documents, the knowledge base, and the data catalog.

    Scope defaults to `auto` — the canonical "everywhere you can actually
    reach" (command-UX playbook): the server answers when it can, because
    only it holds the knowledge base, the catalog, metrics, the glossary and
    plugins; when it cannot be reached, the workspace's own pulled documents
    still answer rather than the command simply failing. The origin is
    always labelled (`sources: … (server)` / `(local)`, plus a `[scope]`
    note on stderr when auto falls back), and `--scope server`/`--scope
    local` pin it explicitly.
    """
    if scope is not None and scope not in _SCOPES:
        typer.echo(f"Invalid --scope {scope!r} — expected one of {_SCOPES}.", err=True)
        raise typer.Exit(1)
    if local and scope == "server":
        typer.echo("--local conflicts with --scope server.", err=True)
        raise typer.Exit(1)
    effective_scope = "local" if local else (scope or "auto")

    if effective_scope == "local":
        if is_app_edition():
            refuse_in_app(["search", "--scope", "local"], as_json=as_json)
        body = _local_body(query, k, flag_hint="--local" if local else "--scope local")
    else:
        try:
            body = api_get_json("/api/knowledge/search", q=query, k=k, **search_session_params())
            # Origin, on the wire as well as in the human output — a `--json`
            # caller must be able to tell which half answered.
            body.setdefault("source", "server")
        except _UNREACHABLE as exc:
            if effective_scope != "auto" or is_app_edition():
                typer.echo(str(exc), err=True)
                raise typer.Exit(1) from None
            # `auto` degrades rather than fails — and says so, never silently
            # (the playbook's "silent partial scope is forbidden").
            from cli.query_hints import scope_line

            typer.echo(scope_line(f"server unreachable ({exc}) — searching local documents only"), err=True)
            body = _local_body(query, k, flag_hint="--scope server")
        except V2ClientError as exc:
            # A real answer from the server (401, 403, 400, …) is not a
            # reachability problem: falling back would hide a credential or
            # query error behind a thinner result set.
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from None

    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json_lib.dumps(mark_knowledge_json(body), indent=2, default=str))
        return
    sources_line = (
        "sources: documents (local)"
        if body.get("source") == "local"
        else "sources: documents + knowledge + company decisions + catalog + metrics + glossary + plugins (server)"
    )
    results = body.get("results", [])
    if not results:
        typer.echo("No matches.")
        typer.echo(sources_line)
        return
    lines = []
    for r in results:
        t = r.get("type")
        if t == "chunk":
            # A name match carries the file's opening text, which does NOT
            # contain the query — without the marker the line reads as a
            # quotation that answers the question. (Devin Review on #1267.)
            how = " (matched by file name)" if r.get("matched_on") == "filename" else ""
            line = (
                f"[{r.get('score')}] doc  {r.get('filename')} #{r.get('ordinal')}{how}: {(r.get('text') or '')[:110]}"
            )
        elif t == "knowledge":
            disputed = " (disputed: a newer statement contradicts it)" if r.get("disputed") else ""
            line = f"[{r.get('score')}] know {r.get('title')}{disputed}: {(r.get('snippet') or '')[:110]}"
        elif t == "decision":
            line = f"[{r.get('score')}] dec  {r.get('title')}: {(r.get('snippet') or '')[:110]}"
        elif t == "metric":
            label = r.get("display_name") or r.get("name") or r.get("id") or "?"
            line = f"[{r.get('score')}] mtrc {label}: {(r.get('description') or '')[:110]}"
        elif t == "glossary":
            line = f"[{r.get('score')}] term {r.get('term')}: {(r.get('definition') or '')[:110]}"
        elif t == "plugin":
            label = r.get("display_name") or r.get("name") or r.get("id") or "?"
            line = f"[{r.get('score')}] plug {label}: {(r.get('description') or '')[:110]}"
        elif t == "table":
            line = f"[{r.get('score')}] tbl  {r.get('name')} — {r.get('pivot_hint')}"
        else:
            label = r.get("title") or r.get("display_name") or r.get("name") or r.get("id") or "?"
            line = f"[{r.get('score')}] {str(t or '?')[:4]:<4} {label}"
        lines.append(line + _open_suffix(r))
    typer.echo(fence_knowledge_text("\n".join(lines)))
    typer.echo(sources_line)
