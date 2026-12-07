"""Postgres-only repository for ``ontology_drafts``.

The ontology builder's working state (fact-graph-over-Collections §13.2,
"Ontology builder"): every method here mutates ONLY this table — no method
on this repository ever touches ``semantic_models``. That write happens
exactly once, in ``app/api/ontology.py``'s save handler, via
``semantic_model_repo()`` — never through this class. Keeping the two
concerns in separate repositories is what makes "editing sections never
writes until Save" a structural property rather than a discipline someone
has to remember.

PG-first ratchet (A3): brand-new app-state surface added after the freeze,
so there is no DuckDB sibling — see ``docs/migrations.md`` -> "Adding a
PG-only feature". Reach this repo only through
``src.repositories.ontology_drafts_repo()``; on a DuckDB-backed instance
that factory call raises ``RequiresPostgresBackend`` (translated to a
``501`` by the app-wide handler in ``app/main.py``).
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.ontology_proposal import ACCEPTED_KEY


def _decode_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """JSONB columns already decode to Python objects via psycopg — this
    only guards the (rare) case a driver returns them as text."""
    row.pop("type_undo", None)
    for key in ("node_types", "edge_types", "document_sample", "dry_run_results", "questions", "auto"):
        v = row.get(key)
        if isinstance(v, str):
            try:
                row[key] = json.loads(v)
            except (ValueError, TypeError):
                pass
    return row


_RUN_LOCK_KEY = 7_284_201
_UNDO_TTL_SECONDS = 600
_MAX_UNDO_RECORDS = 64


class DraftTypeConflict(ValueError):
    pass


def _drop_type(nodes: dict, edges: dict, kind: str, name: str) -> dict:
    target = nodes if kind == "entity" else edges
    if name not in target:
        raise DraftTypeConflict("This type has already been removed.")
    if kind == "entity":
        related = [
            key for key, spec in edges.items() if isinstance(spec, dict) and name in (spec.get("src"), spec.get("dst"))
        ]
    else:
        related = [name]
    removed_edges = {key: edges.pop(key) for key in related}
    endpoints = {
        end
        for spec in removed_edges.values()
        if isinstance(spec, dict)
        for end in (spec.get("src"), spec.get("dst"))
        if isinstance(end, str) and end in nodes
    }
    return {
        "nodes": {name: nodes.pop(name)} if kind == "entity" else {},
        "edges": removed_edges,
        "endpoints": sorted(endpoints),
    }


def _restore_type(nodes: dict, edges: dict, removed: dict) -> dict[str, list[str]]:
    for name in removed["nodes"]:
        if name in nodes:
            raise DraftTypeConflict("This name is in use again. The existing type was kept.")
    nodes.update(removed["nodes"])
    missing = set(removed["endpoints"]) - nodes.keys()
    skipped = {}
    for name, spec in removed["edges"].items():
        endpoints = (spec.get("src"), spec.get("dst")) if isinstance(spec, dict) else ()
        absent = sorted({end for end in endpoints if isinstance(end, str) and end in missing})
        if name in edges or absent:
            skipped[name] = absent
        else:
            edges[name] = spec
    return skipped


class OntologyDraftsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self, *, name: str, created_by: Optional[str] = None, questions: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Insert a new, empty draft. Returns the created row."""
        draft_id = "ontd_" + secrets.token_hex(8)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO ontology_drafts (id, name, created_by, questions) "
                    "VALUES (:id, :name, :created_by, :questions)"
                ),
                {"id": draft_id, "name": name, "created_by": created_by, "questions": json.dumps(questions or [])},
            )
        return self.get(draft_id)  # type: ignore[return-value]

    def get(self, draft_id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM ontology_drafts WHERE id = :id"), {"id": draft_id})
                .mappings()
                .first()
            )
        return _decode_row(dict(row)) if row else None

    def list(self) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT * FROM ontology_drafts ORDER BY created_at DESC")).mappings().all()
        return [_decode_row(dict(r)) for r in rows]

    def update(
        self,
        draft_id: str,
        *,
        name: Optional[str] = None,
        node_types: Optional[dict] = None,
        edge_types: Optional[dict] = None,
        document_sample: Optional[List[Any]] = None,
        leftover_report: Optional[str] = None,
        dry_run_results: Optional[dict] = None,
        questions: Optional[List[str]] = None,
        expected_types: Optional[Tuple[dict, dict]] = None,
        expected_updated_at: datetime | None = None,
        keep_saved_slug: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Patch the provided (non-``None``) fields. A pure draft mutation —
        never touches ``semantic_models``. Returns the updated row, or
        ``None`` if ``draft_id`` doesn't exist."""
        sets: List[str] = []
        params: Dict[str, Any] = {"id": draft_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if node_types is not None:
            sets.append("node_types = :node_types")
            params["node_types"] = json.dumps(node_types)
        if edge_types is not None:
            sets.append("edge_types = :edge_types")
            params["edge_types"] = json.dumps(edge_types)
        if document_sample is not None:
            sets.append("document_sample = :document_sample")
            params["document_sample"] = json.dumps(document_sample)
        if leftover_report is not None:
            sets.append("leftover_report = :leftover_report")
            params["leftover_report"] = leftover_report
        if dry_run_results is not None:
            sets.append("dry_run_results = :dry_run_results")
            params["dry_run_results"] = json.dumps(dry_run_results)
        if questions is not None:
            sets.append("questions = :questions")
            params["questions"] = json.dumps(questions)
        if not sets:
            return self.get(draft_id)
        if not keep_saved_slug and (name is not None or node_types is not None or edge_types is not None):
            sets.append("saved_model_slug = NULL")
        sets.append("updated_at = now()")
        where = "id = :id"
        if expected_updated_at is not None:
            where += " AND updated_at = :expected_updated_at"
            params["expected_updated_at"] = expected_updated_at
        if expected_types is not None:
            where += " AND node_types = CAST(:expected_nodes AS jsonb) AND edge_types = CAST(:expected_edges AS jsonb)"
            params["expected_nodes"], params["expected_edges"] = (json.dumps(types) for types in expected_types)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(f"UPDATE ontology_drafts SET {', '.join(sets)} WHERE {where}"),
                params,
            )
            if result.rowcount == 0:
                return None
        return self.get(draft_id)

    def edit_dropped_type(
        self, draft_id: str, user_id: str, operation_id: str, kind: str | None = None, name: str | None = None
    ) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM ontology_drafts WHERE id = :id FOR UPDATE"), {"id": draft_id})
                .mappings()
                .first()
            )
            if row is None:
                return None
            now = time.time()
            nodes, edges = row["node_types"], row["edge_types"]
            history = {key: value for key, value in row["type_undo"].items() if value["expires_at"] > now}
            previous = history.get(operation_id)
            if previous is not None and previous["user_id"] != user_id:
                raise DraftTypeConflict("This undo action is unavailable.")
            if kind is not None and name is not None:
                if previous is not None:
                    if (previous["kind"], previous["name"]) != (kind, name) or "removed" not in previous:
                        raise DraftTypeConflict("This drop action has already been used.")
                    return {**_decode_row(dict(row)), "dropped_relationships": len(previous["removed"]["edges"])}
                if len(history) >= _MAX_UNDO_RECORDS:
                    raise DraftTypeConflict("Too many recent drops in this draft. Try again in a few minutes.")
                removed = _drop_type(nodes, edges, kind, name)
                for record in history.values():
                    if (record["kind"], record["name"]) == (kind, name):
                        record.pop("removed", None)
                        record.pop("skipped", None)
                history[operation_id] = {
                    "kind": kind,
                    "name": name,
                    "user_id": user_id,
                    "expires_at": now + _UNDO_TTL_SECONDS,
                    "removed": removed,
                }
                result: dict[str, Any] = {"dropped_relationships": len(removed["edges"])}
            else:
                if previous is None or ("removed" not in previous and "skipped" not in previous):
                    raise DraftTypeConflict("This undo action is unavailable.")
                if "removed" not in previous:
                    return {**_decode_row(dict(row)), "skipped_relationships": previous["skipped"]}
                skipped = _restore_type(nodes, edges, previous.pop("removed"))
                previous["skipped"] = skipped
                result = {"skipped_relationships": skipped}
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE ontology_drafts SET node_types = CAST(:nodes AS jsonb), edge_types = CAST(:edges AS jsonb), "
                        "type_undo = CAST(:history AS jsonb), dry_run_results = '{}'::jsonb, saved_model_slug = NULL, "
                        "updated_at = now() WHERE id = :id RETURNING *"
                    ),
                    {
                        "id": draft_id,
                        "nodes": json.dumps(nodes),
                        "edges": json.dumps(edges),
                        "history": json.dumps(history),
                    },
                )
                .mappings()
                .one()
            )
            return {**_decode_row(dict(updated)), **result}

    @contextmanager
    def exclusive_run(self) -> Iterator[bool]:
        with self._engine.connect() as conn:
            acquired = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _RUN_LOCK_KEY}).scalar())
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _RUN_LOCK_KEY})

    def edit_auto(self, draft_id: str, change: Callable[[dict], dict]) -> None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM ontology_drafts WHERE id = :id FOR UPDATE"), {"id": draft_id})
                .mappings()
                .first()
            )
            if row is not None:
                conn.execute(
                    sa.text("UPDATE ontology_drafts SET auto = CAST(:auto AS jsonb) WHERE id = :id"),
                    {"auto": json.dumps(change(dict(row))), "id": draft_id},
                )

    def rename_suggested_ends(self, draft_id: str, renames: dict[str, str]) -> None:
        new_names = {old: new for new, old in renames.items()}

        def rename(row: dict) -> dict:
            held = [*(row["auto"].get("suggestions") or []), *(row["auto"].get("dismissed_items") or [])]
            for item in held:
                for end in ("src", "dst"):
                    if item["spec"].get(end) in new_names:
                        item["spec"][end] = new_names[item["spec"][end]]
            return row["auto"]

        self.edit_auto(draft_id, rename)

    def resolve_suggestion(
        self, draft_id: str, suggestion_id: str, action: Literal["accept", "dismiss", "restore"]
    ) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM ontology_drafts WHERE id = :id FOR UPDATE"), {"id": draft_id})
                .mappings()
                .first()
            )
            if row is None:
                return None
            auto, nodes, edges = dict(row["auto"]), dict(row["node_types"]), dict(row["edge_types"])
            pool_key = "dismissed_items" if action == "restore" else "suggestions"
            pool = auto.get(pool_key) or []
            found = next((item for item in pool if item["id"] == suggestion_id), None)
            if found is None:
                raise DraftTypeConflict("This suggestion has already been handled.")
            auto[pool_key] = [item for item in pool if item["id"] != suggestion_id]
            changed = ""
            if action == "accept":
                target = nodes if found["kind"] == "entity" else edges
                if found["name"] in target:
                    raise DraftTypeConflict("A type with this name is already in the draft.")
                spec = found["spec"]
                if found["kind"] == "relationship":
                    absent = sorted({end for end in (spec.get("src"), spec.get("dst")) if end not in nodes})
                    if absent:
                        raise DraftTypeConflict(f"Add these entity types first: {', '.join(absent)}.")
                target[found["name"]] = {**spec, ACCEPTED_KEY: True}
                changed = ", dry_run_results = '{}'::jsonb, saved_model_slug = NULL, updated_at = now()"
            elif action == "dismiss":
                auto["dismissed"] = [*(auto.get("dismissed") or []), found["name"]]
                auto["dismissed_items"] = [*(auto.get("dismissed_items") or []), found]
            else:
                if found["name"] in (nodes if found["kind"] == "entity" else edges):
                    raise DraftTypeConflict("A type with this name is already in the draft.")
                if any(
                    item["name"] == found["name"] and item["kind"] == found["kind"]
                    for item in auto.get("suggestions") or []
                ):
                    raise DraftTypeConflict("A suggestion with this name is already listed.")
                names = list(auto.get("dismissed") or [])
                if found["name"] in names:
                    names.remove(found["name"])
                auto["dismissed"] = names
                auto["suggestions"] = [*(auto.get("suggestions") or []), found]
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE ontology_drafts SET node_types = CAST(:nodes AS jsonb), "
                        "edge_types = CAST(:edges AS jsonb), auto = CAST(:auto AS jsonb)"
                        f"{changed} WHERE id = :id RETURNING *"
                    ),
                    {"id": draft_id, "nodes": json.dumps(nodes), "edges": json.dumps(edges), "auto": json.dumps(auto)},
                )
                .mappings()
                .one()
            )
            return _decode_row(dict(updated))

    def mark_saved(self, draft_id: str, *, saved_model_slug: str) -> None:
        """Record the semantic-model slug Save just created — a bookkeeping
        write on the draft's OWN row, distinct from the save action's write
        to ``semantic_models`` (which happens before this is called)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE ontology_drafts SET saved_model_slug = :slug, updated_at = now() WHERE id = :id"),
                {"slug": saved_model_slug, "id": draft_id},
            )

    def delete(self, draft_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM ontology_drafts WHERE id = :id"), {"id": draft_id})
