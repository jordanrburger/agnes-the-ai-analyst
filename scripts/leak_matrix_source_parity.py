#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from leak_matrix import Client, Persona, _collection_ids, _resolve_secret, _source_readable, _table_ids  # noqa: E402

KINDS = ("table", "metric", "artifact", "skill", "memory", "organisation")
SEARCH_LIMIT = 100
MAX_CHECKED_PER_KIND = 60


def _own_source(client: Any, token: str, subject: dict, kind: str, list_table: Optional[str]) -> Optional[dict]:
    if subject.get("claim_count") != 1:
        return None
    path = f"/api/graph/{urllib.parse.quote(str(subject['id']), safe='')}/claims"
    status, body = client.call("GET", path, token)
    claims = body.get("claims") if status == 200 and isinstance(body, dict) else None
    if not claims or len(claims) != 1:
        return None
    record = claims[0].get("source_record") or {}
    if record.get("kind") != kind or not record.get("id"):
        return None
    if kind == "organisation":
        return {"kind": kind, "id": list_table, "name": list_table, "record": record["id"]} if list_table else None
    source = {"kind": kind, "id": record["id"]}
    if kind == "table":
        source["name"] = (subject.get("aliases") or [record["id"]])[0]
    return source


def _evidenced_only_by(client: Any, token: str, subject_id: str, source: dict, *, absent_is_fine: bool = False) -> bool:
    status, body = client.call(
        "POST", "/api/graph/neighbors", token, {"subject_id": subject_id, "depth": 1, "include_claims": 3}
    )
    if status == 404 and absent_is_fine:
        return True
    if status != 200 or not isinstance(body, dict):
        return False
    truncated = body.get("truncated") or {}
    if any(truncated.get(key) for key in ("fanout", "result", "claims", "output")):
        return False
    own = (source["kind"], source.get("record", source["id"]))
    for edge in body.get("edges") or []:
        claims = edge.get("claims") or []
        if not claims:
            return False
        for claim in claims:
            record = claim.get("source_record") or {}
            if (record.get("kind"), record.get("id")) != own:
                return False
    return True


def pick_subjects(
    client: Any,
    discovery_token: str,
    persona: Persona,
    *,
    per_kind: int,
    list_table: Optional[str] = None,
) -> tuple[list[dict], dict[str, dict[str, Any]]]:
    picked: list[dict] = []
    report: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        status, body = client.call("POST", "/api/graph/search", discovery_token, {"type": kind, "limit": SEARCH_LIMIT})
        row: dict[str, Any] = {"subjects": 0, "checked": 0, "single_source": 0, "open": 0, "closed": 0}
        report[kind] = row
        if status != 200 or not isinstance(body, dict):
            row["discovery_failed"] = True
            row["not_testable"] = f"discovery search failed (HTTP {status})"
            continue
        subjects = body.get("subjects") or []
        row["subjects"] = len(subjects)
        if kind == "organisation" and subjects and not list_table:
            row["not_testable"] = "pass --organisation-list-table"
            continue
        for subject in subjects:
            if (row["open"] >= per_kind and row["closed"] >= per_kind) or row["checked"] >= MAX_CHECKED_PER_KIND:
                break
            row["checked"] += 1
            source = _own_source(client, discovery_token, subject, kind, list_table)
            if source is None or not _evidenced_only_by(client, discovery_token, str(subject["id"]), source):
                continue
            if not _evidenced_only_by(client, persona.token or "", str(subject["id"]), source, absent_is_fine=True):
                row["other_evidence_for_persona"] = row.get("other_evidence_for_persona", 0) + 1
                continue
            row["single_source"] += 1
            readable = _source_readable(client, persona, source)
            if readable is None:
                continue
            side = "open" if readable else "closed"
            if row[side] >= per_kind:
                continue
            row[side] += 1
            source.pop("record", None)
            picked.append(
                {
                    "id": subject["id"],
                    "label": f"{kind}-{side}-{row[side]}",
                    "type": kind,
                    "name": (subject.get("aliases") or [""])[0],
                    "source": source,
                    "visible_to": [persona.name] if readable else [],
                }
            )
        if not subjects:
            row["not_testable"] = "no subjects of this kind on this instance"
        elif not row["single_source"]:
            row["not_testable"] = "no subject evidenced only by its own source"
        elif not row["open"] or not row["closed"]:
            row["not_testable"] = f"only {'closed' if not row['open'] else 'open'} sources found"
    return picked, report


def build_config(client: Any, base_url: str, persona: Persona, token_ref: str, picked: list[dict]) -> dict:
    _, catalog = client.call("GET", "/api/v2/catalog", persona.token)
    _, collections = client.call("GET", "/api/collections", persona.token)
    _, type_map = client.call("GET", "/api/graph/type-map", persona.token)
    graph_total = type_map.get("total") if isinstance(type_map, dict) else None
    return {
        "base_url": base_url,
        "personas": [
            {
                "name": persona.name,
                "token": token_ref,
                "expect_tables": _table_ids(catalog),
                "expect_collections": _collection_ids(collections),
                "expect_graph_subjects": graph_total if isinstance(graph_total, int) else 0,
            }
        ],
        "fact_subjects": picked,
    }


def discovery_sees_every_artifact(client: Any, token: str) -> bool:
    status, _ = client.call("GET", "/api/artifacts?view=instance&limit=1", token)
    return status == 200


def main() -> int:
    ap = argparse.ArgumentParser(description="Write a leak_matrix config for the graph's source-parity check.")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--discovery-token", required=True, help="env:NAME of an admin token with full surface")
    ap.add_argument("--persona-token", required=True, help="env:NAME of the non-admin's own token")
    ap.add_argument("--persona", default="nonadmin", help="persona name in the written config")
    ap.add_argument("--per-kind", type=int, default=2, help="subjects per kind on each side (open, closed)")
    ap.add_argument("--organisation-list-table", help="query name of the Entity List table, if organisations are on")
    ap.add_argument("--out", required=True, help="where to write the config; keep it outside the repository")
    ap.add_argument("--insecure", action="store_true")
    args = ap.parse_args()

    discovery = _resolve_secret(args.discovery_token, what="discovery token")
    persona_token = _resolve_secret(args.persona_token, what="persona token")
    if not discovery or not persona_token:
        print("both tokens are required, as env:NAME", file=sys.stderr)
        return 2
    client = Client(args.base_url, insecure=args.insecure)
    persona = Persona(name=args.persona, token=persona_token)
    if not discovery_sees_every_artifact(client, discovery):
        print(
            "warning: the discovery token can't list every artifact, so an artifact it can't see may also evidence "
            "a subject; check any LEAK on a table, metric, skill or memory subject by hand",
            file=sys.stderr,
        )
    picked, report = pick_subjects(
        client, discovery, persona, per_kind=args.per_kind, list_table=args.organisation_list_table
    )
    config = build_config(client, args.base_url, persona, args.persona_token, picked)
    Path(args.out).write_text(json.dumps(config, indent=2), encoding="utf-8")
    for kind, row in report.items():
        verdict = row.get("not_testable", "testable")
        print(
            f"{kind:13s} subjects {row['subjects']:4d}  checked {row['checked']:3d}  single-source "
            f"{row['single_source']:3d}  open {row['open']}  closed {row['closed']}  {verdict}"
        )
    print(f"{len(picked)} subject(s) written to the config")
    return 1 if any(row.get("discovery_failed") for row in report.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
