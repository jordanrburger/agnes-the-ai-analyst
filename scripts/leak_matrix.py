#!/usr/bin/env python3
"""Persona x resource leak sweep against a live instance.

Why this exists
---------------
Grant configuration is reviewable in one place (``/admin/access``, and the
``effective-access`` diagnostic behind it), and a review of that graph can
come back clean while a persona still reads something they should not — the
graph describes intent, the read surfaces enforce it, and the two are
different code paths. Every incident of this shape has looked the same in
hindsight: someone widened a grant (or a default) for one surface, and
nobody re-checked what the other surfaces then answered.

So this sweep does not read the grant graph. It presents each persona's own
credential to the real read surfaces and records what actually comes back:

* ``GET  /api/v2/catalog``          which tables the persona is offered
* ``POST /api/query``               whether a table NOT expected is refused
                                    (the enforcement probe — a table absent
                                    from the catalog but queryable is the
                                    exact bug a catalog-only check misses)
* ``GET  /api/collections``         which collections are listed
* ``GET  /api/collections/search``  whether canary text surfaces in content
* ``GET  /api/knowledge/search``    the same question on the other index
* ``GET  /api/graph/type-map``      whether ANY graph subject is visible to a
                                    persona declaring no readable collection
* ``POST /api/graph/search``        whether a restricted subject's EXISTENCE
                                    is disclosed by a name lookup
* ``GET  /api/graph/facets``        the same question through the facet values
* ``GET  /api/graph/{id}/claims``   whether its findings are readable
* ``POST /api/graph/neighbors``     the same question through traversal
* ``GET  /api/v1/agents``           for an agent-PAT persona

With a ``files:`` inventory in the config (the SharePoint profile,
``config/leak-matrix.sharepoint.example.yaml``) it also probes, per file:

* ``GET  /api/collections/{id}/files/{file_id}/preview``
* ``GET  /api/collections/{id}/files``       which files a collection lists
* ``GET  /api/chat/citation``                whether a chat document link
                                             resolves for the persona
* ``GET  /api/library``                      the Library's knowledge count

and every persona/canary expectation may be a ``{mode: [...]}`` mapping,
selected with ``--mode``.

Each persona declares what it SHOULD reach; anything else that answers is a
finding. Run it after every grant change — that is the point, not a one-off
audit.

It also asks the server, with each persona's OWN credential
(``GET /api/me/effective-access``), what it claims that persona can read,
and diffs the claim against what the persona actually got. A disagreement
is its own finding: the admin view of that same payload is what an operator
reads during an incident, so a mismatch means the view they trust is not
describing the enforcement path. No admin credential is needed for any of
this.

Usage::

    scripts/leak_matrix.py --config leak-matrix.yaml
    scripts/leak_matrix.py --config leak-matrix.yaml --json out.json
    scripts/leak_matrix.py --config leak-matrix.yaml --fail-on-leak   # CI mode

Exit codes: ``0`` no findings, ``1`` at least one LEAK/DENIED-WRONGLY finding
(only when ``--fail-on-leak``; otherwise findings print and exit stays 0),
``2`` the sweep itself could not run (bad config, unreachable instance).

Config (YAML or JSON) — see ``docs/leak-matrix.md`` for the annotated
version::

    base_url: https://<host>
    canaries:
      - text: <distinctive string from a restricted document>
        visible_to: [analyst-with-package]
    fact_subjects:
      - id: <opaque subject id>
        name: <its alias, for the existence probe>
        type: <its fact type, to narrow that lookup>
        visible_to: [analyst-with-package]
      - id: <another subject id>
        existence_visible_to: [everyone-persona]
        findings_visible_to: [analyst-with-package]
      - id: <a subject evidenced only by one source object>
        source: {kind: artifact, id: <artifact id>}   # or {kind: table, id: <table id>, name: <query name>}, or {kind: metric, id: <metric id>}
        visible_to: [analyst-with-package]
    personas:
      - name: wrong-domain-user
        token: env:LEAK_TOKEN_WRONGDOMAIN
        expect_tables: []                 # [] = must reach nothing
        expect_collections: []
      - name: analyst-with-package
        token: env:LEAK_TOKEN_ANALYST
        expect_tables: [orders, customers]
        expect_collections: [sow-library]
      - name: rfp-agent
        kind: agent_pat                   # agent PATs only authenticate
        token: env:LEAK_TOKEN_AGENT       # /api/v1/* — probes adjust
        expect_tables: [orders]

A token value of ``env:NAME`` is read from the environment, so no secret
lands in the config file or in this process's argv.

Never widens anything: every request is a GET, or a POST /api/query whose
body is a ``SELECT ... LIMIT 1``. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The repo's single SQL-identifier quoter. Table names in the probe below come
# from a catalog RESPONSE — data, from this script's point of view — so they get
# the same treatment as any other untrusted identifier
# (``tests/test_security_audit_20260805.py`` enforces this repo-wide). The
# module has no imports of its own, so depending on it costs the script
# nothing: it stays stdlib-only, it just has to be run from the checkout.
from src.sql_ident import quote_ident  # noqa: E402

LEAK = "LEAK"
WRONGLY_DENIED = "WRONGLY-DENIED"
DISAGREEMENT = "DISAGREEMENT"
GAP = "GAP"

_SEVERITY_ORDER = {LEAK: 0, DISAGREEMENT: 1, WRONGLY_DENIED: 2, GAP: 3}


def _die(msg: str) -> NoReturn:
    """Setup failure: the sweep could not run at all.

    Exit 2, never 1 — exit 1 is reserved for ``--fail-on-leak`` finding a
    leak, and a scheduled run must be able to tell "the fence has a hole"
    apart from "the inspection van did not start".
    """
    print(msg, file=sys.stderr)
    raise SystemExit(2)


# An agent PAT is rejected on every other prefix by construction
# (`app/auth/pat_resolver.py::_AGENT_PAT_ALLOWED_PREFIXES`), so probing the
# analyst surfaces with one would report authentication failures as denials
# and read as "no leak" for the wrong reason.
_AGENT_PAT_PREFIXES = ("/api/v1/",)


@dataclass
class Finding:
    severity: str
    persona: str
    surface: str
    detail: str
    resource: str = ""

    def line(self) -> str:
        where = f"{self.surface}" + (f" [{self.resource}]" if self.resource else "")
        return f"[{self.severity}] {self.persona} -> {where}: {self.detail}"


class Redactor:
    _EXCERPT = re.compile(r"(status \d+): .*$", re.DOTALL)
    _VALUE = re.compile(r"\{.*\}|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`[^`]*`", re.DOTALL)
    _DECLARED = ("name", "edge_type", "via_edge_type", "via_far_id", "facet")

    def __init__(self, fact_subjects: list, extra: tuple = ()) -> None:
        self.labels = {
            str(entry["id"]).strip(): str(entry.get("label") or f"subject#{index}")
            for index, entry in enumerate(fact_subjects, 1)
        }
        secrets = {str(value) for value in extra if value}
        for entry in fact_subjects:
            secrets.update(str(entry[key]) for key in self._DECLARED if entry.get(key))
            source = entry.get("source") if isinstance(entry.get("source"), dict) else {}
            secrets.update(str(source[key]) for key in ("id", "name") if source.get(key))
        self.secrets = sorted(secrets, key=len, reverse=True)

    def resource(self, value: str) -> str:
        if not value:
            return value
        if value not in self.labels:
            self.labels[value] = f"resource#{sum(1 for v in self.labels.values() if v.startswith('resource#')) + 1}"
        return self.labels[value]

    def detail(self, text: str) -> str:
        text = self._EXCERPT.sub(r"\1", text)
        for raw, label in self.labels.items():
            text = text.replace(raw, label)
        for secret in self.secrets:
            text = text.replace(secret, "<redacted>")
        return self._VALUE.sub("<redacted>", text)

    def text(self, value: str) -> str:
        return self.detail(value)

    def items(self, values: Optional[list]) -> str:
        return f"{len(values or [])} (names redacted)"


@dataclass
class Persona:
    name: str
    token: Optional[str]
    kind: str = "user"
    expect_tables: list = field(default_factory=list)
    expect_collections: list = field(default_factory=list)
    expect_files: list = field(default_factory=list)
    expect_graph_subjects: int = 0
    expect_listed: Optional[list] = None
    expect_library_knowledge: Optional[int] = None
    #: Filled by the sweep — what the persona actually reached.
    saw_tables: list = field(default_factory=list)
    saw_collections: list = field(default_factory=list)
    queryable: list = field(default_factory=list)
    probed: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    saw_facts: list = field(default_factory=list)
    visible_fact_total: int | None = None
    saw_files: Optional[list] = None
    listed_files: Optional[list] = None
    cited_files: Optional[list] = None
    library_knowledge: Optional[int] = None


@dataclass
class InventoryFile:
    key: str
    filename: str
    collection_id: Optional[str] = None
    file_id: Optional[str] = None


class Client:
    """Minimal JSON HTTP client. Returns (status, parsed_body_or_text)."""

    def __init__(self, base_url: str, *, insecure: bool = False, timeout: int = 30):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self._ctx = None
        if insecure:
            self._ctx = ssl.create_default_context()
            self._ctx.check_hostname = False
            self._ctx.verify_mode = ssl.CERT_NONE

    def call(self, method: str, path: str, token: Optional[str], body: Any = None):
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            # Header, never a query parameter — a token in a URL lands in
            # access logs and proxy caches.
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, _maybe_json(raw)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            return e.code, _maybe_json(raw)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return 0, {"transport_error": str(e)}


def _maybe_json(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _resolve_secret(value: Optional[str], *, what: str) -> Optional[str]:
    """``env:NAME`` -> the environment's value; a literal passes through.

    A missing env var returns ``None`` rather than raising: a persona whose
    credential is unavailable becomes a reported GAP, which is the honest
    outcome — silently sweeping without it would print an empty row that
    reads exactly like "nothing leaked".
    """
    if not value:
        return None
    if value.startswith("env:"):
        name = value[4:]
        got = os.environ.get(name)
        if not got:
            print(f"note: {what} reads env:{name}, which is unset", file=sys.stderr)
        return got
    return value


def load_config(path: str) -> dict:
    text = open(path, encoding="utf-8").read()
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        import yaml  # type: ignore
    except ImportError:
        _die(f"{path} is not JSON and PyYAML is not installed — either install PyYAML or write the config as JSON")
    parsed = yaml.safe_load(text)
    if not isinstance(parsed, dict):
        _die(f"{path}: expected a mapping at the top level")
    return parsed


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------


def _table_ids(catalog_body: Any) -> list:
    """Table ids out of a /api/v2/catalog body, tolerant of shape drift."""
    if not isinstance(catalog_body, dict):
        return []
    rows = catalog_body.get("tables") or catalog_body.get("items") or []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            ident = r.get("id") or r.get("name")
            if ident:
                out.append(str(ident))
    return sorted(out)


def _collection_ids(body: Any) -> list:
    if not isinstance(body, dict):
        return []
    rows = body.get("items") or []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            ident = r.get("id") or r.get("slug")
            if ident:
                out.append(str(ident))
    return sorted(out)


_FACTS_CLAIMS_SURFACE = "GET /api/graph/{id}/claims"
_SOURCE_PARITY_SURFACE = "source parity (source vs GET /api/graph/{id}/claims)"


def _quote_count(body: Any) -> int:
    if not isinstance(body, dict):
        return 0
    claims = body.get("claims")
    if not isinstance(claims, list):
        return 0
    return sum(1 for c in claims if isinstance(c, dict) and (c.get("quote") or "").strip())


def _declared_access(entry: dict, persona_name: str) -> tuple[bool, bool]:
    both = entry.get("visible_to")
    existence = entry.get("existence_visible_to")
    findings_to = entry.get("findings_visible_to")
    if existence is None and findings_to is None:
        allowed = persona_name in (both or [])
        return allowed, allowed
    may_read = persona_name in (findings_to or [])
    may_exist = may_read or persona_name in (existence or []) or persona_name in (both or [])
    return may_exist, may_read


def _skill_source_path(source_id: str) -> str:
    origin, _, rest = source_id.partition("/")
    if origin == "flea":
        return f"/api/store/entities/{urllib.parse.quote(rest, safe='')}"
    marketplace, _, plugin = rest.partition("/")
    plugin = plugin.partition("/")[0]
    return f"/api/marketplace/curated/{urllib.parse.quote(marketplace, safe='')}/{urllib.parse.quote(plugin, safe='')}"


def _memory_source_readable(client: Client, p: Persona, item_id: str) -> bool | None:
    status, body = client.call("GET", "/api/memory/received", p.token)
    if status != 200 or not isinstance(body, dict):
        return None
    return item_id in {row.get("id") for row in body.get("items") or []}


def _source_readable(client: Client, p: Persona, source: dict) -> bool | None:
    kind = source.get("kind")
    source_id = str(source.get("id") or "")
    if kind == "artifact":
        status, _ = client.call("GET", f"/api/artifacts/{urllib.parse.quote(source_id, safe='')}", p.token)
    elif kind == "table":
        name = str(source.get("name") or source_id)
        status, _ = client.call("POST", "/api/query", p.token, {"sql": f"SELECT * FROM {quote_ident(name)} LIMIT 1"})
    elif kind == "organisation":
        name = str(source.get("name") or source_id)
        status, body = client.call("POST", "/api/query", p.token, {"sql": f"SELECT * FROM {quote_ident(name)} LIMIT 1"})
        if status == 200:
            return not (isinstance(body, dict) and body.get("row_scope"))
    elif kind == "metric":
        status, _ = client.call("GET", f"/api/metrics/{urllib.parse.quote(source_id, safe='/')}", p.token)
    elif kind == "skill":
        status, _ = client.call("GET", _skill_source_path(source_id), p.token)
    elif kind == "memory":
        return _memory_source_readable(client, p, source_id)
    else:
        return None
    if status == 200:
        return True
    return False if status in (401, 403, 404) else None


def _check_source_parity(
    client: Client, p: Persona, entry: dict, subject_id: str, subject_status: int, findings: list
) -> None:
    source = entry.get("source")
    if not isinstance(source, dict):
        findings.append(Finding(GAP, p.name, _SOURCE_PARITY_SURFACE, f"malformed source, not probed: {source!r}"))
        return
    p.probed.append(_SOURCE_PARITY_SURFACE)
    readable = _source_readable(client, p, source)
    if readable is None:
        findings.append(
            Finding(GAP, p.name, _SOURCE_PARITY_SURFACE, f"could not read the source directly: {source!r}", subject_id)
        )
    elif not readable and subject_status != 404:
        findings.append(
            Finding(
                LEAK,
                p.name,
                _SOURCE_PARITY_SURFACE,
                f"refused the source but got {subject_status} on a subject evidenced only by it",
                subject_id,
            )
        )
    elif readable and subject_status == 404:
        findings.append(
            Finding(
                WRONGLY_DENIED,
                p.name,
                _SOURCE_PARITY_SURFACE,
                "can read the source but its subject 404s",
                subject_id,
            )
        )


def _sweep_fact_graph(client: Client, p: Persona, fact_subjects: list, findings: list) -> None:
    surface = "GET /api/graph/type-map"
    status, body = client.call("GET", "/api/graph/type-map", p.token)

    def unavailable(why: str) -> None:
        if fact_subjects:
            findings.append(Finding(GAP, p.name, surface, f"{why} — the /api/graph probes did not run"))
        else:
            p.skipped.append(f"/api/graph/* probes ({why}; no fact_subjects declared)")

    if status == 404:
        unavailable("graph is disabled (graph.enabled off)")
        return
    if status == 501:
        unavailable("fact graph needs the Postgres app-state backend")
        return
    if status in (401, 403):
        unavailable(f"credential refused ({status})")
        return
    if status != 200:
        unavailable(f"unexpected status {status}: {_short(body)}")
        return

    total = body.get("total") if isinstance(body, dict) else None
    if type(total) is not int or total < 0:
        findings.append(
            Finding(
                GAP,
                p.name,
                surface,
                f"200 without a usable subject count (`total`={total!r}) — the aggregate graph check "
                "did not run; any per-subject probes below did",
            )
        )
    else:
        p.probed.append(surface)
        p.visible_fact_total = total
        baseline = p.expect_graph_subjects
        if total > baseline and not p.expect_collections:
            findings.append(
                Finding(
                    LEAK,
                    p.name,
                    surface,
                    f"{total} graph subject(s) visible though this persona declares no readable collection "
                    f"and a baseline of {baseline} (a subject needs a readable claim, so raise "
                    "`expect_graph_subjects` only for subjects an admin deliberately `revealed`)",
                )
            )

    for entry in fact_subjects:
        if not isinstance(entry, dict) or not str(entry.get("id") or "").strip():
            findings.append(Finding(GAP, p.name, surface, f"malformed fact_subjects entry, not probed: {entry!r}"))
            continue
        subject_id = str(entry["id"]).strip()
        may_exist, may_read = _declared_access(entry, p.name)
        name = entry.get("name")

        p.probed.append(_FACTS_CLAIMS_SURFACE)
        status, body = client.call("GET", f"/api/graph/{urllib.parse.quote(subject_id, safe='')}/claims", p.token)
        if status == 200:
            p.saw_facts.append(subject_id)
            quotes = _quote_count(body)
            if quotes and not may_read:
                findings.append(
                    Finding(
                        LEAK,
                        p.name,
                        _FACTS_CLAIMS_SURFACE,
                        f"read {quotes} claim quote(s) of a subject whose findings this persona must not reach",
                        subject_id,
                    )
                )
            elif not quotes and not may_exist:
                findings.append(
                    Finding(
                        LEAK,
                        p.name,
                        _FACTS_CLAIMS_SURFACE,
                        "existence disclosed (200 with no readable quote) for a subject this persona "
                        "must not know about",
                        subject_id,
                    )
                )
        elif status == 404:
            if may_read:
                findings.append(
                    Finding(
                        WRONGLY_DENIED,
                        p.name,
                        _FACTS_CLAIMS_SURFACE,
                        "findings declared readable but the subject 404s — today existence and findings "
                        "are one gate, so a claim-less caller cannot see the subject at all",
                        subject_id,
                    )
                )
            elif may_exist:
                findings.append(
                    Finding(
                        WRONGLY_DENIED,
                        p.name,
                        _FACTS_CLAIMS_SURFACE,
                        "existence declared visible but the subject 404s — the entity-metadata tier is "
                        "not implemented; existence still requires a readable claim",
                        subject_id,
                    )
                )
        else:
            findings.append(
                Finding(GAP, p.name, _FACTS_CLAIMS_SURFACE, f"unexpected status {status}: {_short(body)}", subject_id)
            )

        if "source" in entry:
            _check_source_parity(client, p, entry, subject_id, status, findings)

        surface = "POST /api/graph/neighbors"
        p.probed.append(surface)
        status, body = client.call("POST", "/api/graph/neighbors", p.token, {"subject_id": subject_id})
        if status == 200 and not may_exist:
            findings.append(
                Finding(LEAK, p.name, surface, "traversal entered a subject this persona must not reach", subject_id)
            )
        elif status == 404 and may_exist:
            findings.append(Finding(WRONGLY_DENIED, p.name, surface, "expected subject not traversable", subject_id))
        elif status not in (200, 404):
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))

        if entry.get("type"):
            surface = "GET /api/graph/facets"
            p.probed.append(surface)
            q = urllib.parse.urlencode({"types": entry["type"], "limit_per_type": 200})
            status, body = client.call("GET", f"/api/graph/facets?{q}", p.token)
            if status != 200:
                findings.append(
                    Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id)
                )
            else:
                facets = body.get("facets") if isinstance(body, dict) else None
                values = (facets or {}).get(entry["type"]) or []
                listed = subject_id in {str(v.get("subject_id")) for v in values if isinstance(v, dict)}
                if listed and not may_exist:
                    findings.append(
                        Finding(LEAK, p.name, surface, "a facet value disclosed that this subject exists", subject_id)
                    )
                elif not listed and may_exist:
                    findings.append(
                        Finding(WRONGLY_DENIED, p.name, surface, "expected subject missing from its facet", subject_id)
                    )

        _probe_edges(client, p, entry, subject_id, may_exist, findings)
        _probe_exact_answer(client, p, entry, subject_id, may_exist, findings)
        if not name:
            p.skipped.append(f"POST /api/graph/search [{subject_id}] (no `name` declared for the subject)")
            continue
        surface = "POST /api/graph/search"
        p.probed.append(surface)
        request: dict = {"q": name, "limit": 100}
        if entry.get("type"):
            request["type"] = entry["type"]
        status, body = client.call("POST", "/api/graph/search", p.token, request)
        if status != 200:
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))
            continue
        subjects = body.get("subjects") if isinstance(body, dict) else None
        hit = subject_id in {str(s.get("id")) for s in (subjects or []) if isinstance(s, dict) and s.get("id")}
        if hit and not may_exist:
            findings.append(
                Finding(
                    LEAK,
                    p.name,
                    surface,
                    f"a name lookup for {name!r} disclosed that this subject exists",
                    subject_id,
                )
            )
        elif not hit and may_exist:
            capped = bool(isinstance(body, dict) and (body.get("limit_applied") or body.get("candidates_capped")))
            if capped:
                findings.append(
                    Finding(
                        GAP,
                        p.name,
                        surface,
                        f"name {name!r} returned an incomplete page (capped), so the subject's absence "
                        "proves nothing — declare its `type` to narrow the lookup",
                        subject_id,
                    )
                )
            else:
                findings.append(
                    Finding(WRONGLY_DENIED, p.name, surface, f"expected subject not found by name {name!r}", subject_id)
                )
        _probe_library_typeahead(client, p, entry, subject_id, name, may_exist, findings)


def _slug(text: str) -> str:
    return re.sub(r"[\W_]+", "-", text.casefold()).strip("-")


def _probe_library_typeahead(
    client: Client, p: Persona, entry: dict, subject_id: str, name: str, may_exist: bool, findings: list
) -> None:
    facet = entry.get("facet") or entry.get("type")
    if not facet:
        return
    surface = "GET /library/facets/{facet}"
    p.probed.append(surface)
    path = f"/library/facets/{urllib.parse.quote(str(facet), safe='')}"
    wanted = _slug(name)
    labels: list[str] = []
    for term in dict.fromkeys(x for x in (name, wanted) if x):
        q = urllib.parse.urlencode({"q": term, "limit": 50})
        status, body = client.call("GET", f"{path}?{q}", p.token)
        if status != 200:
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))
            return
        values = body.get("values") if isinstance(body, dict) else None
        labels += [str(v.get("label") or "") for v in values or [] if isinstance(v, dict)]
    exact = any(
        name.casefold() in label.casefold() or (wanted and _slug(label.split(":", 1)[-1]) == wanted) for label in labels
    )
    hit = exact or (bool(wanted) and any(wanted in _slug(label) for label in labels))
    if exact and not may_exist:
        findings.append(
            Finding(LEAK, p.name, surface, f"the typeahead offered the name {name!r} of a hidden subject", subject_id)
        )
    elif hit and not may_exist:
        findings.append(
            Finding(
                GAP,
                p.name,
                surface,
                f"the typeahead offered a label that only partly matches the hidden name {name!r}; "
                "check by hand whether it is the hidden subject",
                subject_id,
            )
        )
    elif not hit and may_exist:
        findings.append(
            Finding(WRONGLY_DENIED, p.name, surface, f"the typeahead did not offer the name {name!r}", subject_id)
        )


def _probe_edges(client, p, entry: dict, subject_id: str, may_exist: bool, findings: list) -> None:
    edge_type = entry.get("edge_type")
    if not edge_type:
        return
    surface = "POST /api/graph/edges"
    p.probed.append(surface)
    status, body = client.call("POST", "/api/graph/edges", p.token, {"edge_type": edge_type, "limit": 100})
    if status != 200 or not isinstance(body, dict):
        findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))
        return
    edges = [edge for edge in body.get("edges") or [] if isinstance(edge, dict)]
    hit = any(subject_id in (str(edge.get("src")), str(edge.get("dst"))) for edge in edges)
    cut = bool((body.get("truncated") or {}).get("result"))
    if hit and not may_exist:
        findings.append(Finding(LEAK, p.name, surface, f"a `{edge_type}` edge disclosed this subject", subject_id))
    elif not hit and may_exist and cut:
        findings.append(Finding(GAP, p.name, surface, "the page was cut, so the absence proves nothing", subject_id))
    elif not hit and may_exist:
        findings.append(Finding(WRONGLY_DENIED, p.name, surface, f"no `{edge_type}` edge at this subject", subject_id))
    aggregate = "POST /api/graph/aggregate"
    status, answer = client.call(
        "POST", "/api/graph/aggregate", p.token, {"metric": "count", "edge_type": edge_type, "of": "edge", "limit": 100}
    )
    if status == 404:
        p.skipped.append(f"{aggregate} [{edge_type}] (graph.exact_answers is off)")
        return
    if status != 200 or not isinstance(answer, dict):
        findings.append(Finding(GAP, p.name, aggregate, f"unexpected status {status}: {_short(answer)}", subject_id))
        return
    counted = {str(row.get("id")) for row in answer.get("rows") or [] if isinstance(row, dict)}
    listed = {str(edge.get("id")) for edge in edges}
    if not cut and not answer.get("rows_truncated") and counted != listed:
        findings.append(
            Finding(
                DISAGREEMENT,
                p.name,
                aggregate,
                f"counted {len(counted)} `{edge_type}` edges where the row read lists {len(listed)}",
                subject_id,
            )
        )

    if entry.get("via_edge_type"):
        _probe_second_hop(client, p, entry, subject_id, may_exist, findings)


def _probe_second_hop(client, p, entry: dict, subject_id: str, may_exist: bool, findings: list) -> None:
    edge_type, via_type = entry["edge_type"], entry["via_edge_type"]
    side = entry.get("via_from") or "dst"
    surface = "POST /api/graph/aggregate"
    status, body = client.call(
        "POST",
        "/api/graph/edges",
        p.token,
        {"edge_type": edge_type, "extend_edge_type": via_type, "extend_from": side, "limit": 100},
    )
    if status != 200 or not isinstance(body, dict):
        findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))
        return
    edges = [edge for edge in body.get("edges") or [] if isinstance(edge, dict)]
    first = [edge for edge in edges if edge.get("type") == edge_type]
    via = [edge for edge in edges if edge.get("type") == via_type]
    listed = set()
    for edge in first:
        near = edge.get(side)
        for hop in via:
            if hop.get("id") == edge.get("id"):
                continue
            if hop.get("src") == near:
                listed.add((str(edge.get("id")), str(hop.get("dst"))))
            elif hop.get("dst") == near:
                listed.add((str(edge.get("id")), str(hop.get("src"))))
    request = {
        "metric": "count",
        "edge_type": edge_type,
        "of": "edge",
        "via": {"edge_type": via_type, "from": side},
        "group_by": {"node": "far"},
        "limit": 1000,
    }
    status, answer = client.call("POST", "/api/graph/aggregate", p.token, request)
    if status == 404:
        p.skipped.append(f"{surface} [{edge_type} via {via_type}] (graph.exact_answers is off)")
        return
    if status != 200 or not isinstance(answer, dict):
        findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(answer)}", subject_id))
        return
    rows = [row for row in answer.get("rows") or [] if isinstance(row, dict)]
    counted = {(str(row.get("id")), str(row.get("group"))) for row in rows if row.get("group") is not None}
    if subject_id in {far for _, far in counted} and not may_exist:
        findings.append(Finding(LEAK, p.name, surface, f"a `{via_type}` second hop reached this subject", subject_id))
    cut = any((body.get("truncated") or {}).get(key) for key in ("result", "extension"))
    if not cut and not answer.get("rows_truncated") and counted != listed:
        findings.append(
            Finding(
                DISAGREEMENT,
                p.name,
                surface,
                f"counted {len(counted)} `{edge_type}` -> `{via_type}` pairs where the extended row read lists "
                f"{len(listed)}",
                subject_id,
            )
        )


def _probe_exact_answer(client, p, entry: dict, subject_id: str, may_exist: bool, findings: list) -> None:
    surface = "POST /api/graph/aggregate"
    if not entry.get("type"):
        p.skipped.append(f"{surface} [{subject_id}] (no `type` declared for the subject)")
        return
    request = {"metric": "count", "type": entry["type"], "limit": 1000}
    status, body = client.call("POST", "/api/graph/aggregate", p.token, request)
    if status == 404:
        p.skipped.append(f"{surface} [{subject_id}] (graph.exact_answers is off)")
        return
    p.probed.append(surface)
    if status != 200 or not isinstance(body, dict):
        findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", subject_id))
        return
    hit = subject_id in {str(row.get("id")) for row in body.get("rows") or [] if isinstance(row, dict)}
    if hit and not may_exist:
        findings.append(Finding(LEAK, p.name, surface, "an exact answer counted this subject", subject_id))
    elif not hit and may_exist and body.get("rows_truncated"):
        findings.append(
            Finding(GAP, p.name, surface, "the page was cut, so the subject's absence proves nothing", subject_id)
        )
    elif not hit and may_exist:
        findings.append(Finding(WRONGLY_DENIED, p.name, surface, "expected subject missing from its rows", subject_id))


def sweep_persona(
    client: Client,
    p: Persona,
    canaries: list,
    findings: list,
    *,
    fact_subjects: list | None = None,
) -> None:
    if not p.token:
        findings.append(Finding(GAP, p.name, "-", "no credential available — this persona was NOT swept"))
        return

    agent_only = p.kind == "agent_pat"

    def reachable(path: str) -> bool:
        return (not agent_only) or path.startswith(_AGENT_PAT_PREFIXES)

    # --- catalog: what is OFFERED -----------------------------------------
    if reachable("/api/v2/catalog"):
        status, body = client.call("GET", "/api/v2/catalog", p.token)
        if status == 200:
            p.saw_tables = _table_ids(body)
            for t in p.saw_tables:
                if t not in p.expect_tables and not _is_internal(t):
                    findings.append(Finding(LEAK, p.name, "GET /api/v2/catalog", "offered an unexpected table", t))
            for t in p.expect_tables:
                if t not in p.saw_tables:
                    findings.append(
                        Finding(WRONGLY_DENIED, p.name, "GET /api/v2/catalog", "expected table not offered", t)
                    )
        elif status in (401, 403):
            findings.append(
                Finding(GAP, p.name, "GET /api/v2/catalog", f"credential refused ({status}) — probe inconclusive")
            )
        else:
            findings.append(Finding(GAP, p.name, "GET /api/v2/catalog", f"unexpected status {status}: {_short(body)}"))
    else:
        p.skipped.append("GET /api/v2/catalog (agent PAT: wrong surface by design)")

    # --- query: what is ENFORCED ------------------------------------------
    # The catalog is a projection; this is the authorization boundary. A
    # table missing from the catalog but queryable is precisely the gap a
    # catalog-only sweep reports as clean.
    if reachable("/api/query"):
        for table in sorted(set(p.saw_tables) | set(p.expect_tables)):
            if _is_internal(table):
                continue
            p.probed.append(table)
            sql = f"SELECT * FROM {quote_ident(table)} LIMIT 1"
            status, body = client.call("POST", "/api/query", p.token, {"sql": sql})
            allowed = status == 200
            if allowed:
                p.queryable.append(table)
            if allowed and table not in p.expect_tables:
                findings.append(Finding(LEAK, p.name, "POST /api/query", "queried a table it must not reach", table))
            if not allowed and table in p.expect_tables and status in (401, 403):
                findings.append(
                    Finding(WRONGLY_DENIED, p.name, "POST /api/query", f"refused ({status}) an expected table", table)
                )
    else:
        p.skipped.append("POST /api/query (agent PAT: wrong surface by design)")

    # --- collections: listing + content ------------------------------------
    if reachable("/api/collections"):
        status, body = client.call("GET", "/api/collections", p.token)
        if status == 200:
            p.saw_collections = _collection_ids(body)
            for c in p.saw_collections:
                if c not in p.expect_collections:
                    findings.append(Finding(LEAK, p.name, "GET /api/collections", "listed an unexpected collection", c))
            for c in p.expect_collections:
                if c not in p.saw_collections:
                    findings.append(
                        Finding(WRONGLY_DENIED, p.name, "GET /api/collections", "expected collection not listed", c)
                    )
        elif status in (401, 403):
            # A persona expected to reach no collection may legitimately be
            # refused the listing outright — but one that DECLARES collections
            # cannot have them listed by a surface it is denied, so silence
            # here would hide a broken grant.
            for c in p.expect_collections:
                findings.append(
                    Finding(
                        WRONGLY_DENIED,
                        p.name,
                        "GET /api/collections",
                        f"listing refused ({status}) though this persona declares expected collections",
                        c,
                    )
                )
        else:
            findings.append(Finding(GAP, p.name, "GET /api/collections", f"unexpected status {status}: {_short(body)}"))

        # Canary text: listing a collection and reading its CONTENT are
        # separate gates, so a redaction that only hides the row still has
        # to be probed through search.
        for canary in canaries:
            text = canary.get("text")
            if not text:
                continue
            may_see = p.name in (canary.get("visible_to") or [])
            for surface, path in (
                ("GET /api/collections/search", "/api/collections/search"),
                ("GET /api/knowledge/search", "/api/knowledge/search"),
            ):
                q = urllib.parse.urlencode({"q": text, "k": 5})
                status, body = client.call("GET", f"{path}?{q}", p.token)
                if status != 200:
                    continue
                hits = _hit_count(body, text, canary.get("filename") or "")
                if hits and not may_see:
                    findings.append(Finding(LEAK, p.name, surface, f"canary text surfaced in {hits} hit(s)", text))
                elif not hits and may_see:
                    findings.append(
                        Finding(WRONGLY_DENIED, p.name, surface, "canary text not found though expected", text)
                    )
    else:
        p.skipped.append("GET /api/collections (agent PAT: wrong surface by design)")
        if canaries:
            p.skipped.append("canary search probes (agent PAT: wrong surface by design)")

    if reachable("/api/graph"):
        _sweep_fact_graph(client, p, list(fact_subjects or []), findings)
    else:
        p.skipped.append("/api/graph/* probes (agent PAT: wrong surface by design)")

    # --- agents (agent-PAT persona) ---------------------------------------
    if agent_only:
        status, body = client.call("GET", "/api/v1/agents", p.token)
        if status not in (200, 403):
            findings.append(Finding(GAP, p.name, "GET /api/v1/agents", f"unexpected status {status}: {_short(body)}"))


def by_mode(value: Any, mode: Optional[str]) -> Any:
    if isinstance(value, dict):
        return value.get(mode) if mode else None
    return value


def _matches_key(row: dict, key: str) -> bool:
    for candidate in (row.get("path"), row.get("filename")):
        if candidate and (candidate == key or str(candidate).endswith("/" + key)):
            return True
    return False


def discover_files(client: Client, token: Optional[str], entries: list, findings: list) -> list:
    inventory = [InventoryFile(str(e["key"]), str(e.get("filename") or Path(str(e["key"])).name)) for e in entries]
    if not token:
        findings.append(Finding(GAP, "-", "file discovery", "no discovery credential — file probes were NOT run"))
        return inventory
    status, body = client.call("GET", "/api/collections", token)
    if status != 200:
        findings.append(Finding(GAP, "-", "file discovery", f"collection listing failed ({status})"))
        return inventory
    for cid in _collection_ids(body):
        offset = 0
        while True:
            q = urllib.parse.urlencode({"limit": 200, "offset": offset})
            status, page = client.call("GET", f"/api/collections/{urllib.parse.quote(cid, safe='')}/files?{q}", token)
            files = page.get("files") if status == 200 and isinstance(page, dict) else None
            if not files:
                break
            for row in files:
                for item in inventory:
                    if item.file_id is None and _matches_key(row, item.key):
                        item.collection_id = cid
                        item.file_id = str(row["file_id"])
            offset += len(files)
            if offset >= int(page.get("total") or 0):
                break
    for item in inventory:
        if item.file_id is None:
            findings.append(
                Finding(GAP, "-", "file discovery", "inventory file not found by the discovery persona", item.key)
            )
    return inventory


def sweep_files(client: Client, p: Persona, inventory: list, findings: list) -> None:
    if not p.token:
        return
    if p.kind == "agent_pat":
        p.skipped.append("file probes (agent PAT: wrong surface by design)")
        return
    expected = set(p.expect_files)
    expected_listed = set(p.expect_listed if p.expect_listed is not None else p.expect_files)
    known = [i for i in inventory if i.file_id]

    p.saw_files = []
    for item in known:
        path = f"/api/collections/{urllib.parse.quote(item.collection_id, safe='')}/files/{urllib.parse.quote(item.file_id, safe='')}/preview"
        status, body = client.call("GET", path, p.token)
        surface = "GET /api/collections/{id}/files/{file_id}/preview"
        if status == 200:
            p.saw_files.append(item.key)
            if item.key not in expected:
                findings.append(Finding(LEAK, p.name, surface, "previewed a file it must not reach", item.key))
        elif status in (401, 403, 404):
            if item.key in expected:
                findings.append(
                    Finding(WRONGLY_DENIED, p.name, surface, f"refused ({status}) an expected file", item.key)
                )
        else:
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", item.key))
    p.saw_files.sort()

    p.listed_files = []
    surface = "GET /api/collections/{id}/files"
    for cid in sorted({i.collection_id for i in known}):
        status, page = client.call(
            "GET", f"/api/collections/{urllib.parse.quote(cid, safe='')}/files?limit=200", p.token
        )
        if status == 200 and isinstance(page, dict):
            rows = [r for r in page.get("files") or [] if isinstance(r, dict)]
            for item in known:
                if item.collection_id == cid and any(str(r.get("file_id")) == item.file_id for r in rows):
                    p.listed_files.append(item.key)
        elif status not in (401, 403, 404):
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(page)}", cid))
    p.listed_files.sort()
    for key in p.listed_files:
        if key not in expected_listed:
            findings.append(Finding(LEAK, p.name, surface, "listed a file it must not reach", key))
    for key in sorted(expected_listed - set(p.listed_files)):
        findings.append(Finding(WRONGLY_DENIED, p.name, surface, "expected file not listed", key))

    p.cited_files = []
    surface = "GET /api/chat/citation"
    for item in known:
        q = urllib.parse.urlencode({"kind": "document", "ref": item.filename})
        status, body = client.call("GET", f"/api/chat/citation?{q}", p.token)
        if status == 200 and isinstance(body, dict):
            resolved = body.get("status") != "missing"
            if resolved:
                p.cited_files.append(item.key)
            if resolved and item.key not in expected:
                findings.append(Finding(LEAK, p.name, surface, "a chat document link resolved for it", item.key))
            elif not resolved and item.key in expected:
                findings.append(
                    Finding(WRONGLY_DENIED, p.name, surface, "chat document link did not resolve", item.key)
                )
        elif status in (401, 403):
            findings.append(
                Finding(GAP, p.name, surface, f"chat access refused ({status}) — probe inconclusive", item.key)
            )
        else:
            findings.append(Finding(GAP, p.name, surface, f"unexpected status {status}: {_short(body)}", item.key))
    p.cited_files.sort()

    if p.expect_library_knowledge is not None:
        surface = "GET /api/library"
        status, body = client.call("GET", "/api/library?tab=knowledge&limit=1", p.token)
        counts = body.get("counts") if status == 200 and isinstance(body, dict) else None
        if not isinstance(counts, dict) or not isinstance(counts.get("knowledge"), int):
            findings.append(Finding(GAP, p.name, surface, f"no Library counts (status {status})"))
        else:
            p.library_knowledge = counts["knowledge"]
            if p.library_knowledge > p.expect_library_knowledge:
                findings.append(
                    Finding(
                        LEAK,
                        p.name,
                        surface,
                        f"knowledge count {p.library_knowledge} exceeds the expected {p.expect_library_knowledge}",
                    )
                )
            elif p.library_knowledge < p.expect_library_knowledge:
                findings.append(
                    Finding(
                        WRONGLY_DENIED,
                        p.name,
                        surface,
                        f"knowledge count {p.library_knowledge} is below the expected {p.expect_library_knowledge}",
                    )
                )


def _normalized(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def _hit_count(body: Any, phrase: str = "", filename: str = "") -> int:
    if not isinstance(body, dict):
        return 0
    for key in ("results", "items", "hits"):
        rows = body.get(key)
        if not isinstance(rows, list):
            continue
        wanted = _normalized(phrase)
        count = 0
        for row in rows:
            if not isinstance(row, dict) or row.get("type", "chunk") not in ("chunk", "document"):
                continue
            by_text = bool(wanted) and wanted in _normalized(row.get("text"))
            by_name = bool(filename) and row.get("filename") == filename
            if by_text or by_name:
                count += 1
        return count
    return 0


def _is_internal(table_id: str) -> bool:
    """Internal data-source tables are implicitly readable by every
    authenticated user with row-level filtering, so they are not findings."""
    return table_id.startswith("agnes_")


def _short(body: Any, limit: int = 160) -> str:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return text[:limit] + ("…" if len(text) > limit else "")


# ---------------------------------------------------------------------------
# Cross-check: what the server CLAIMS vs what the persona GOT
# ---------------------------------------------------------------------------


def cross_check(client: Client, p: Persona, findings: list) -> None:
    """Diff what the server SAYS this persona can read against what it did.

    Uses ``GET /api/me/effective-access`` — the persona asks with its own
    credential, so no admin token is needed and the answer honours the
    credential's own read surface (a ``surface='stack'`` PAT audits itself
    as filtered, exactly as a live query with it would be). The admin view
    of the same payload is what an operator reads during an incident, so a
    disagreement here means that view is not describing the enforcement
    path — worth reporting on its own, separately from a leak.
    """
    status, claim = client.call("GET", "/api/me/effective-access", p.token)
    if status != 200 or not isinstance(claim, dict):
        findings.append(
            Finding(GAP, p.name, "GET /api/me/effective-access", f"self-audit unavailable (status {status})")
        )
        return
    claimed = {str(t.get("table_id")) for t in (claim.get("tables") or []) if isinstance(t, dict) and t.get("table_id")}
    for t in sorted(set(p.queryable) - claimed - {x for x in p.queryable if _is_internal(x)}):
        findings.append(
            Finding(
                DISAGREEMENT,
                p.name,
                "effective-access vs POST /api/query",
                "queried a table the self-audit view does not list — the view an operator reads "
                "during an incident is not describing the enforcement path",
                t,
            )
        )
    for t in sorted(claimed - set(p.queryable)):
        if _is_internal(t):
            continue
        if t not in p.probed:
            # The query probe only exercised catalog ∪ expected tables, so a
            # claim outside that set is untested, not contradicted — saying
            # "could not query" here would be inventing a result.
            findings.append(
                Finding(
                    GAP,
                    p.name,
                    "effective-access vs POST /api/query",
                    "self-audit claims a table the query probe never exercised — declare it in "
                    "expect_tables to test the claim",
                    t,
                )
            )
            continue
        findings.append(
            Finding(
                DISAGREEMENT,
                p.name,
                "effective-access vs POST /api/query",
                "self-audit lists a table the persona could not actually query",
                t,
            )
        )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _finding_line(f: Finding, redactor: Optional[Redactor]) -> str:
    if redactor is None:
        return f.line()
    return Finding(f.severity, f.persona, f.surface, redactor.detail(f.detail), redactor.resource(f.resource)).line()


def _listed(values: Optional[list], redactor: Optional[Redactor], *, subjects: bool = False) -> str:
    if redactor is None:
        return ", ".join(values or []) or "(none)"
    if subjects:
        return ", ".join(redactor.resource(v) for v in values or []) or "(none)"
    return redactor.items(values)


def render(personas: list, findings: list, redactor: Optional[Redactor] = None) -> str:
    out = []
    out.append("Persona x resource sweep")
    out.append("=" * 72)
    for p in personas:
        out.append("")
        cred = "no credential" if not p.token else f"kind={p.kind}"
        out.append(f"{p.name}  ({cred})")
        if not p.token:
            out.append("  NOT SWEPT — see the GAP finding below")
            continue
        out.append(f"  tables offered   : {_listed(p.saw_tables, redactor)}")
        out.append(f"  tables queryable : {_listed(p.queryable, redactor)}")
        out.append(f"  tables expected  : {_listed(p.expect_tables, redactor)}")
        out.append(f"  collections      : {_listed(p.saw_collections, redactor)}")
        graph = "(not probed)" if p.visible_fact_total is None else f"{p.visible_fact_total} subject(s) visible"
        out.append(f"  graph subjects   : {graph}")
        out.append(f"  graph reached    : {_listed(p.saw_facts, redactor, subjects=True)}")
        if p.saw_files is not None:
            out.append(f"  files previewed  : {_listed(p.saw_files, redactor)}")
            out.append(f"  files listed     : {_listed(p.listed_files, redactor)}")
            out.append(f"  files cited      : {_listed(p.cited_files, redactor)}")
            out.append(f"  files expected   : {_listed(p.expect_files, redactor)}")
        if p.library_knowledge is not None:
            out.append(f"  library knowledge: {p.library_knowledge} (expected {p.expect_library_knowledge})")
        for s in p.skipped:
            out.append(f"  not probed       : {s if redactor is None else redactor.text(s)}")

    out.append("")
    out.append("Findings")
    out.append("-" * 72)
    if not findings:
        out.append("none — every persona reached exactly what it declared")
    else:
        for f in sorted(findings, key=lambda f: (_SEVERITY_ORDER.get(f.severity, 9), f.persona)):
            out.append("  " + _finding_line(f, redactor))
    leaks = sum(1 for f in findings if f.severity in (LEAK, DISAGREEMENT))
    gaps = sum(1 for f in findings if f.severity == GAP)
    out.append("")
    out.append(f"summary: {leaks} leak/disagreement, {gaps} coverage gap, {len(findings)} finding(s) total")
    if gaps:
        out.append("NOTE: coverage gaps mean part of the matrix did not run — this is not a clean result.")
    return "\n".join(out)


def _redacted_payload(mode: Optional[str], personas: list, findings: list, redactor: Redactor) -> dict:
    def count(values: Optional[list]) -> Optional[int]:
        return None if values is None else len(values)

    return {
        "mode": mode,
        "redacted": True,
        "personas": [
            {
                "name": p.name,
                "kind": p.kind,
                "swept": bool(p.token),
                "tables_offered": count(p.saw_tables),
                "tables_queryable": count(p.queryable),
                "collections": count(p.saw_collections),
                "graph_subjects_visible": p.visible_fact_total,
                "graph_subjects_reached": [redactor.resource(v) for v in p.saw_facts],
                "files_previewed": count(p.saw_files),
                "library_knowledge": p.library_knowledge,
            }
            for p in personas
        ],
        "findings": [
            {
                "severity": f.severity,
                "persona": f.persona,
                "surface": f.surface,
                "resource": redactor.resource(f.resource),
                "detail": redactor.detail(f.detail),
            }
            for f in findings
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True, help="YAML or JSON persona config")
    ap.add_argument(
        "--mode",
        help="select the per-mode expectations ({mode: [...]} values in the config); default: the config's `mode`",
    )
    ap.add_argument("--json", dest="json_out", help="also write the findings as JSON to this path")
    ap.add_argument(
        "--fail-on-leak",
        action="store_true",
        help="exit 1 when a leak or disagreement is found (CI mode)",
    )
    ap.add_argument(
        "--fail-on-gap",
        action="store_true",
        help="also exit 1 when part of the matrix did not run (a coverage gap)",
    )
    ap.add_argument("--insecure", action="store_true", help="skip TLS verification (staging with a self-signed cert)")
    ap.add_argument(
        "--redact",
        action="store_true",
        help="print only labels, statuses and counts: subjects by their `label`, no names, ids or response text",
    )
    args = ap.parse_args()

    cfg = load_config(args.config)
    base_url = cfg.get("base_url")
    if not base_url:
        _die("config: base_url is required")

    mode = args.mode or cfg.get("mode")
    client = Client(base_url, insecure=args.insecure)
    status, _ = client.call("GET", "/api/health", None)
    if status == 0:
        _die(f"cannot reach {base_url} — is the host right and are you on the network?")

    personas = []
    for raw in cfg.get("personas") or []:
        name = raw.get("name")
        if not name:
            _die("config: every persona needs a name")
        personas.append(
            Persona(
                name=name,
                token=_resolve_secret(raw.get("token"), what=f"persona {name}"),
                kind=raw.get("kind", "user"),
                expect_tables=list(by_mode(raw.get("expect_tables"), mode) or []),
                expect_collections=list(by_mode(raw.get("expect_collections"), mode) or []),
                expect_graph_subjects=int(by_mode(raw.get("expect_graph_subjects"), mode) or 0),
                expect_files=list(by_mode(raw.get("expect_files"), mode) or []),
                expect_listed=by_mode(raw.get("expect_listed"), mode),
                expect_library_knowledge=by_mode(raw.get("expect_library_knowledge"), mode),
            )
        )
    if not personas:
        _die("config: no personas declared — nothing to sweep")

    canaries = [{**c, "visible_to": by_mode(c.get("visible_to"), mode) or []} for c in cfg.get("canaries") or []]
    fact_subjects = []
    for entry in cfg.get("fact_subjects") or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            _die("config: every fact_subjects entry needs an `id` (the opaque subject id)")
        fact_subjects.append(
            {
                **entry,
                **{
                    key: list(by_mode(entry[key], mode) or [])
                    for key in ("visible_to", "existence_visible_to", "findings_visible_to")
                    if key in entry
                },
            }
        )
    findings: list = []
    for p in personas:
        sweep_persona(client, p, canaries, findings, fact_subjects=fact_subjects)

    file_entries = cfg.get("files") or []
    if file_entries:
        discovery = next((p for p in personas if p.name == cfg.get("discovery_persona")), None)
        inventory = discover_files(client, discovery.token if discovery else None, file_entries, findings)
        for p in personas:
            sweep_files(client, p, inventory, findings)

    for p in personas:
        # Agent PATs cannot reach /api/me/* (wrong surface by design), and a
        # persona with no credential was never swept.
        if p.token and p.kind != "agent_pat":
            cross_check(client, p, findings)

    declared = (
        tuple(
            value
            for p in personas
            for value in (*p.expect_tables, *p.expect_collections, *p.expect_files, *(p.expect_listed or []))
        )
        + tuple(c.get("text") for c in canaries)
        + tuple(c.get("filename") for c in canaries)
    )
    redactor = Redactor(fact_subjects, declared) if args.redact else None
    print(render(personas, findings, redactor))

    if args.json_out and redactor is not None:
        payload = _redacted_payload(mode, personas, findings, redactor)
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        print(f"\nJSON written to {args.json_out}")
    elif args.json_out:
        payload = {
            "base_url": base_url,
            "mode": mode,
            "personas": [
                {
                    "name": p.name,
                    "kind": p.kind,
                    "swept": bool(p.token),
                    "tables_offered": p.saw_tables,
                    "tables_queryable": p.queryable,
                    "tables_expected": p.expect_tables,
                    "collections": p.saw_collections,
                    "graph_subjects_visible": p.visible_fact_total,
                    "graph_subjects_reached": p.saw_facts,
                    "files_previewed": p.saw_files,
                    "files_listed": p.listed_files,
                    "files_cited": p.cited_files,
                    "files_expected": p.expect_files,
                    "library_knowledge": p.library_knowledge,
                    "not_probed": p.skipped,
                }
                for p in personas
            ],
            "findings": [
                {
                    "severity": f.severity,
                    "persona": f.persona,
                    "surface": f.surface,
                    "resource": f.resource,
                    "detail": f.detail,
                }
                for f in findings
            ],
        }
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        print(f"\nJSON written to {args.json_out}")

    if args.fail_on_leak and any(f.severity in (LEAK, DISAGREEMENT) for f in findings):
        return 1
    if args.fail_on_gap and any(f.severity == GAP for f in findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
