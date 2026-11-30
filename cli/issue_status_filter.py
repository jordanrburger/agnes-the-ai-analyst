"""The status filter the issue list surfaces send, and its one fallback.

`agnes issue list`, `agnes admin issue list` and the stdio MCP
`list_my_issues` all narrow the same way, and all three had to change together
when `awaiting_customer` arrived: the server filters on exact equality, so a
default of `open` hides the one status that asks the reporter to reply. The
token they send instead is `active`, which is not a stored value at all -- it
means every status that is not `resolved`.

Here rather than in one of the command modules because the CLI ships
separately from the instance, so the version tolerance below is a property of
the filter itself, not of whichever command happens to send it. Same placement
and the same reasoning as `cli/issue_render.py` and `cli/query_hints.py`.

The token is spelled here rather than imported from
`src.models.issue_reports.ISSUE_STATUS_ACTIVE`, which is the same string:
importing it would pull SQLAlchemy and `src.db_pg` into the startup path of
every `agnes` invocation, for one word. `tests/test_cli_issue.py` asserts the
two spellings are equal, so the drift the import would have prevented fails a
test instead.
"""

from __future__ import annotations

from typing import Any

#: What every issue list asks for when the caller names no status.
DEFAULT = "active"

#: One spelling of the choice, so the `--status` helps cannot drift.
HELP = "active (not resolved) | open | awaiting_customer | resolved | all"

#: The token an instance too old for `active` understands. Retrying as this
#: loses nothing there: an instance that does not know the token cannot hold
#: the status the token was invented to include, so the two select the same
#: rows on that instance. Without the retry a bare `agnes issue list` -- a
#: command the caller passed no `--status` to -- exits 1 against any instance
#: that has not caught up, and a newer CLI against an older instance is a
#: supported state (`cli/client.py::_check_version_headers` hard-stops only
#: the other way round).
FALLBACK = "open"


def get(fetch: Any, path: str, status: str, limit: int, search: str | None = None) -> Any:
    """GET a list route narrowed by `status`, tolerating an older instance.

    `fetch` is the caller's own `api_get`, passed in rather than imported, so
    the CLI tests keep intercepting at `cli.commands.<module>.api_get`.

    **Only the default is retried.** The fallback exists for a token the
    caller never chose; rewriting an explicit `--status awaiting_customer`
    into `open` would answer a question the instance cannot answer with a
    plausible wrong list and exit 0.
    """
    narrowed = _params(status, limit, search)
    resp = fetch(path, params=narrowed)
    # The `400` is tested here as well as inside `refuses_the_token` so that a
    # successful list never parses its own body twice: the caller parses it
    # once for the rows, and `_body_of` must not run on the happy path.
    if status == DEFAULT and resp.status_code == 400 and refuses_the_token(400, _body_of(resp)):
        resp = fetch(path, params={**narrowed, "status": FALLBACK})
    return resp


def refuses_the_token(status_code: int, body: Any) -> bool:
    """Is this the older instance refusing a status token it never had?

    Public because the stdio MCP server reaches the same refusal through a
    `V2ClientError` rather than a response, so it cannot use `get`.

    Narrow on purpose. A 400 from that route is `invalid_status` or nothing,
    but reading the typed error rather than the bare status keeps a future
    400 for some other reason from being retried into a second confusing
    failure.
    """
    if status_code != 400 or not isinstance(body, dict):
        return False
    detail = body.get("detail")
    return isinstance(detail, dict) and detail.get("error") == "invalid_status"


def _params(status: str, limit: int, search: str | None = None) -> dict[str, Any]:
    """Query parameters for a list route. `all` is the absence of a filter."""
    narrowed: dict[str, Any] = {"limit": limit}
    if search and search.strip():
        narrowed["q"] = search.strip()
    if status != "all":
        narrowed["status"] = status
    return narrowed


def _body_of(resp: Any) -> Any:
    """A response's JSON, or ``None`` when it has none. Never raises."""
    try:
        return resp.json()
    except ValueError:
        return None
