"""Keboola-specific ingest adapter for linked data apps.

This is the ONLY Keboola-aware code in the linked-app pipeline: it names the
materialized table an MCP source's data-app lister produces and maps its rows to
the transport-neutral ``LinkedAppRecord`` the generic projection consumes
(``src/data_apps/linked_projection.py``). A future entity type gets its own
adapter with the same shape; the projection/registry contract does not change.

Whatever the Keboola MCP tool leaves out is supplemented HERE, never in the
projection — it only needs ``{external_app_id, name, external_url}``. Today the
one gap is the name: the lister's summary rows carry none, so it is derived
from the app's hosted URL (``_name_from_hosted_url``).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

# The table the Universal-MCP materialize path writes for the data-app lister
# tool (one row per Keboola data-app config). Kept as a constant so the sync
# wiring and the tests agree on the name.
MATERIALIZED_TABLE = "keboola_data_apps"


@dataclass(frozen=True)
class LinkedAppRecord:
    """One externally-hosted app, transport-neutral (what the projection needs)."""

    external_app_id: str
    name: str
    description: str
    external_url: str


def source_ref(connection_id: str, external_app_id: str) -> str:
    """Provenance key for one linked app: ``"<connection_id>:<external_app_id>"``."""
    return f"{connection_id}:{external_app_id}"


def source_ref_prefix(connection_id: str) -> str:
    """Prefix that scopes a reconcile to one connection's linked rows."""
    return f"{connection_id}:"


def _sanitize(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "app"


def slug_for(connection_id: str, external_app_id: str) -> str:
    """Deterministic, URL-safe, collision-free slug for a linked app.

    Stable across re-syncs (same inputs → same slug) and unique even if two
    connections share an ``external_app_id`` — a short hash of the full
    ``source_ref`` disambiguates, so an INSERT never trips the ``slug`` UNIQUE
    constraint.
    """
    ref = source_ref(connection_id, external_app_id)
    short = hashlib.sha1(ref.encode()).hexdigest()[:6]
    return f"kbc-{_sanitize(external_app_id)}-{short}"


def _safe_url(value: str) -> str:
    """Keep only http(s) URLs; anything else becomes '' (row gets skipped).

    The materialized table is UNTRUSTED upstream data (same trust class as
    connector output), and the stored ``external_url`` is rendered as a raw
    ``href`` on the web pages and returned verbatim by the API/MCP/CLI
    surfaces — Jinja2 autoescaping does not neutralize a ``javascript:``
    scheme inside an href (review team on #1116; security playbook: validate
    untrusted input).

    This ingest point used to be the only writer of ``external_url`` and the
    check lived here; the operator-facing create path (``POST
    /api/data-apps`` with ``repo_mode='linked'``, #2345) is a second writer,
    so the gate moved to ``src/data_apps/external_url.py`` and both call it.
    """
    from src.data_apps.external_url import safe_external_url

    return safe_external_url(value)


def _name_from_hosted_url(raw: dict[str, Any], url: str) -> str:
    """The app's name as its hosted URL spells it, or ``''``.

    A Keboola data app is served at ``https://<slug>-<data_app_id>.hub.<stack>``
    — the shape seen on live projects, not a documented contract — and its
    lister summary carries no ``name`` column at all, so the host's first
    label (the app's own name, slugified, with the app id on its tail) is the
    only human label on offer. Without it every linked row landed nameless and
    every surface fell back to ``kbc-<configuration_id>-<hash>``.

    Derived only from a host that really is that shape: directly under a
    ``hub`` label, with a first label that ends in the app's id. When the row
    carries a ``data_app_id`` that has to be the id — a host ending in a
    different one is not this app's host, and an id on the end of some other
    host (``sales-7.example.com``) is no proof of anything. When the row
    carries none, ``-<digits>`` is all there is to go on. Either way what is
    left in front must contain a letter. Anything else says nothing about the
    app's name, and inventing one (``analytics.hub…`` → "Analytics",
    ``<id>.hub…`` → the id) would be worse than the slug. The name is lossy by
    construction: the slug is lowercase with its punctuation gone.
    """
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    labels = host.split(".")
    if len(labels) < 3 or labels[1] != "hub":
        return ""
    label = labels[0]
    app_id = str(raw.get("data_app_id") or "").strip()
    stem = ""
    if app_id:
        if label.endswith("-" + app_id):
            stem = label[: -len(app_id) - 1]
    else:
        tail = re.fullmatch(r"(.+)-\d+", label)
        stem = tail.group(1) if tail else ""
    stem = stem.strip("-")
    # `hostname` is lowercased, so a letter test is a-z.
    if not re.search(r"[a-z]", stem):
        return ""
    words = stem.replace("-", " ")
    return words[:1].upper() + words[1:]


def map_row(raw: dict[str, Any], mapping: dict[str, str] | None = None) -> LinkedAppRecord:
    """Map one materialized lister row to a ``LinkedAppRecord``.

    ``mapping`` — ``{"id": col, "url": col, "name": col, "description": col}``,
    the admin's explicit choice of which columns carry what — wins whenever it
    names a key. Anything it leaves out falls back to the alias guesses below.

    The guesses are not a contract: a server naming its columns anything else
    has every row dropped for want of an id, and the projection reports
    "0 new, 0 updated" — which is what the mapping is for. What the guesses DO
    promise is that the upstream this adapter is named after links with no
    configuration: a Keboola lister keys its apps by ``configuration_id`` (the
    id every Keboola data-app tool takes) with ``data_app_id`` as the other
    identity, and carries neither ``id`` nor ``name``. Before those two were
    guesses a project full of apps read as "listed no apps" (#1373 added the
    mapping as the override; the mapping still wins whenever it names a key).
    ``configuration_id`` outranks ``data_app_id`` on purpose — the slug is
    derived from the id, so a re-read must never pick the other one.
    """

    def pick(*keys: str) -> str:
        for k in keys:
            v = raw.get(k)
            if v not in (None, ""):
                return str(v)
        return ""

    def chosen(field: str, *fallback: str) -> str:
        col = (mapping or {}).get(field)
        if col:
            # An explicit choice is authoritative even when it comes back
            # empty: silently falling through to a guess would make the
            # admin's mapping look applied while another column supplied the
            # value.
            return pick(col)
        return pick(*fallback)

    # The order below is an invariant, not a taste: the slug is derived from the id
    # and grants are keyed by slug, so a row that resolved an id under the old
    # aliases must resolve the SAME one now. `configuration_id` and `data_app_id`
    # come last because they only reach rows the OLD aliases could not read. In the
    # zero-configuration path those were skipped, so nothing was linked or granted
    # for them; an instance that mapped `data_app_id` by hand keeps that mapping,
    # and it still wins.
    # (`tests/test_linked_projection.py::test_new_id_guesses_never_outrank_the_old_ones`)
    external_url = _safe_url(chosen("url", "external_url", "url", "app_url", "deployment_url"))
    name = chosen("name", "name", "app_name", "title")
    # A mapped column is authoritative even when empty (see `chosen`), so the
    # derived label steps in only when no column was named for the name.
    if not name and not (mapping or {}).get("name"):
        name = _name_from_hosted_url(raw, external_url)
    return LinkedAppRecord(
        external_app_id=chosen("id", "external_app_id", "id", "app_id", "config_id", "configuration_id", "data_app_id"),
        name=name,
        description=chosen("description", "description", "desc"),
        external_url=external_url,
    )
