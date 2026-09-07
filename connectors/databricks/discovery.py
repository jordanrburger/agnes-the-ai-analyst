"""Connectivity probe for a ``source_type='databricks'`` connection.

TCRD-277: nothing in the product ever contacted a Databricks workspace before
reporting a source as added — ``_saveDatabricksAndContinue``
(``app/web/static/js/admin/data_sources_page.js``) validated the host
*string* client-side, saved ``config`` + token, and declared victory. A
typo'd host, a deleted warehouse and a revoked token were all
indistinguishable from success at the only moment the admin was still
looking at the form.

Mirrors ``connectors/snowflake/discovery.py``'s ``probe_connection`` shape
(row-first credential resolution, the same host-allowlist gate, ``None`` for
"nothing to probe") but Databricks needs a warehouse-aware TWO-stage probe
instead of Snowflake's one-shot ``SELECT 1``:

1. ``GET /api/2.0/sql/warehouses/{id}`` (``DatabricksStatementClient.
   get_warehouse``) — no compute, no auto-start, answers instantly. It
   separates transport failure, auth rejection, a wrong warehouse id, and
   the warehouse's own lifecycle ``state``.
2. ``SELECT 1`` via ``execute_rows`` — ONLY when stage 1 reports ``RUNNING``.
   Submitting a statement to a warehouse that is ``STOPPED`` auto-starts it
   (a cold start runs minutes), so probing that way would hang the wizard on
   exactly the case the ticket calls out as "not an error, a state with a
   wait", and would bill a warehouse start for a form validation.

``STARTING``/``STOPPED`` are therefore PASSES with ``wait=True`` — a stopped
warehouse is a state with a wait, not a misconfiguration, and blocking
registration on it would be a second dishonesty in the opposite direction.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from connectors.databricks.client import (
    DatabricksApiError,
    DatabricksStatementClient,
    validate_workspace_host,
)
from connectors.databricks.semantic_layer import resolve_databricks_settings
from src.orchestrator_security import is_attach_host_allowed

logger = logging.getLogger(__name__)

# Warehouse states that mean "not ready yet, but not broken" — the probe
# passes and names the implied wait instead of blocking on it (see the
# module docstring and the ticket's failure-mode table).
_WAIT_STATES = frozenset({"STARTING", "STOPPED"})
# States that mean the warehouse cannot serve a query right now, full stop.
_UNUSABLE_STATES = frozenset({"DELETED", "STOPPING"})

# Ceiling on stage 2's `SELECT 1` — deliberately short: it only ever runs
# against a warehouse stage 1 just reported RUNNING, so a slow answer here
# is itself signal, not a cold start to wait out. Kept well inside the
# endpoint's own `_DATABRICKS_PROBE_TIMEOUT_S` (app/api/admin_source_
# connections.py) so the two stages together still land inside that ceiling
# in the common case.
_STATEMENT_PROBE_TIMEOUT_S = 10.0


class RemoteAttachHostNotAllowed(ValueError):
    """The resolved Databricks host is outside
    ``AGNES_REMOTE_ATTACH_HOST_ALLOWLIST`` — an operator misconfiguration,
    raised BEFORE any request is sent, so no credential left the process.

    Mirrors ``connectors.snowflake.discovery.RemoteAttachHostNotAllowed``:
    its own type (not a bare ``ValueError``) because the message names the
    env var to fix and is shown to the admin verbatim, where every other
    failure is classified into one generic sentence first.
    """


@dataclass
class ProbeResult:
    """The probe's answer — enough for the caller to render every row of
    the failure-mode table without re-deriving it.

    ``ok``: whether the connection can be relied on to run a query — TRUE
    for a `RUNNING` warehouse that answered `SELECT 1` and for `STARTING`/
    `STOPPED` (a wait, not a failure).
    ``state``: the warehouse's own lifecycle state, upper-cased.
    ``warehouse_name``: echoed back so the admin can confirm WHICH warehouse
    answered — a green check that doesn't say so cannot rule out the one
    failure worth ruling out.
    ``wait``: TRUE only for `STARTING`/`STOPPED` — the caller's cue to show
    a non-blocking "first query will wait" note rather than treating the
    pass as fully warmed up.
    ``error``: set only when ``ok`` is False; a human sentence, never raw
    driver/API text.
    """

    ok: bool
    state: str
    warehouse_name: str = ""
    wait: bool = False
    error: Optional[str] = None


def probe_connection(
    connection: Optional[dict[str, Any]] = None,
    *,
    client_factory: Optional[Callable[..., DatabricksStatementClient]] = None,
) -> Optional[ProbeResult]:
    """Probe one ``source_connections`` row (or the instance default when
    ``connection`` is ``None``) — see the module docstring for the two-stage
    design.

    ``None`` when the connection is not configured enough to probe (missing
    host/warehouse_id, or no resolvable credential) — the same "nothing to
    talk to" contract ``connectors.snowflake.discovery.probe_connection``
    uses, which the caller turns into a setup hint rather than an error.

    Raises :class:`RemoteAttachHostNotAllowed` when the resolved host is
    outside ``AGNES_REMOTE_ATTACH_HOST_ALLOWLIST``. Raises
    :class:`~connectors.databricks.client.DatabricksApiError` (carrying
    ``.status``/``.code``) when stage 1 (the warehouse GET) fails — the
    caller classifies it (transport failure, 401/403, 404, ...) since the
    classification is response-shape work, not probe-logic work. A stage 2
    (`SELECT 1`) failure is classified HERE instead, into ``ProbeResult.
    error`` — it means the warehouse answered fine and rejected the query
    for some other reason, which is not the same class of failure stage 1's
    exceptions represent.

    ``client_factory`` is a test seam mirroring ``connectors.snowflake.
    discovery.probe_connection``'s ``attach_fn`` — defaults to the real
    :class:`~connectors.databricks.client.DatabricksStatementClient`.
    """
    settings = resolve_databricks_settings(connection)
    if settings is None:
        return None

    host = validate_workspace_host(settings["host"])
    if not is_attach_host_allowed(host):
        raise RemoteAttachHostNotAllowed(
            f"Databricks host {host!r} is not in AGNES_REMOTE_ATTACH_HOST_ALLOWLIST; "
            "refusing to send credential while testing the connection"
        )

    make_client = client_factory or DatabricksStatementClient
    client = make_client(host=host, token=settings["token"], warehouse_id=settings["warehouse_id"])

    warehouse = client.get_warehouse()
    state = str(warehouse.get("state") or "").upper()
    name = str(warehouse.get("name") or "")

    if state in _UNUSABLE_STATES:
        return ProbeResult(
            ok=False,
            state=state,
            warehouse_name=name,
            error=f"warehouse is {state.lower()} — pick another",
        )
    if state in _WAIT_STATES:
        return ProbeResult(ok=True, state=state, warehouse_name=name, wait=True)
    if state != "RUNNING":
        # An undocumented/unknown state — fail closed rather than claim a
        # warehouse this client has never seen a spelling for is reachable.
        return ProbeResult(
            ok=False,
            state=state or "UNKNOWN",
            warehouse_name=name,
            error=f"warehouse is in an unexpected state ({state or 'unknown'})",
        )

    try:
        client.execute_rows("SELECT 1", timeout_s=_STATEMENT_PROBE_TIMEOUT_S)
    except DatabricksApiError as exc:
        logger.warning("databricks probe: warehouse %s is RUNNING but SELECT 1 failed: %s", name or "?", exc)
        return ProbeResult(
            ok=False,
            state=state,
            warehouse_name=name,
            error="warehouse is running but the query was rejected — see server log for detail",
        )
    return ProbeResult(ok=True, state=state, warehouse_name=name)
