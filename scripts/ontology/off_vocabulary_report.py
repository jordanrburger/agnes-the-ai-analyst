#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import sqlalchemy as sa  # noqa: E402

from src.facts.ontology_attrs import (  # noqa: E402
    NODE_TYPE_SOURCE,
    attribute_elements,
    attribute_vocabularies,
    count_off_vocabulary,
)

_CLAIMS_SQL = """
    SELECT COALESCE(f.type, e.type) AS subject_type,
           COALESCE(c.fact_id, c.edge_id) AS subject_id,
           c.corpus_file_id,
           c.attrs
    FROM claims c
    LEFT JOIN nodes f ON f.id = c.fact_id
    LEFT JOIN edges e ON e.id = c.edge_id
    WHERE (CAST(:corpus_id AS TEXT) IS NULL OR c.corpus_id = :corpus_id)
"""


def ontology_models_from(documents: Iterable[Any]) -> List[Dict[str, Any]]:
    models: List[Dict[str, Any]] = []
    for document in documents:
        if isinstance(document, str):
            try:
                document = json.loads(document)
            except ValueError:
                continue
        for model in (document or {}).get("semantic_model") or []:
            datasets = (model or {}).get("datasets") or []
            if any(str((d or {}).get("source") or "").startswith(NODE_TYPE_SOURCE) for d in datasets):
                models.append({"model": model, "name": model.get("name") or "ontology"})
    return models


def subject_items(rows: Iterable[Sequence[Any]]) -> List[Dict[str, Any]]:
    merged: Dict[Tuple[str, str, str], Dict[str, Dict[str, Any]]] = {}
    for subject_type, subject_id, file_id, attrs in rows:
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except ValueError:
                continue
        if not isinstance(attrs, Mapping):
            continue
        slot = merged.setdefault((str(subject_type or ""), str(subject_id or ""), str(file_id or "")), {})
        for key, value in attrs.items():
            values = slot.setdefault(str(key), {})
            for element in attribute_elements(value):
                values.setdefault(str(element).strip().casefold(), element)
    return [
        {"type": subject_type, "attrs": {key: list(values.values()) for key, values in slot.items()}}
        for (subject_type, _subject_id, _file_id), slot in merged.items()
    ]


def off_vocabulary_counts(models: Sequence[Mapping[str, Any]], rows: Iterable[Sequence[Any]]) -> Dict[str, int]:
    return dict(sorted(count_off_vocabulary(subject_items(rows), attribute_vocabularies(models)).items()))


def _read_only_engine(dsn: str) -> sa.Engine:
    from scripts.facts_fragmentation_report import read_only_engine

    return read_only_engine(dsn)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Count stored claim attribute values outside their attribute's allowed values, per Type.attribute, "
            "against the ontology stored in the same database. Read-only. Run it on both arms of an A/B: "
            "it needs no switch, so it gives the baseline the run report's facts_off_vocabulary cannot."
        )
    )
    parser.add_argument("--dsn", required=True, help="Postgres DSN of the instance or eval build to read")
    parser.add_argument("--corpus-id", help="Only claims of this collection")
    args = parser.parse_args(argv)

    engine = _read_only_engine(args.dsn)
    with engine.connect() as conn:
        documents = [row[0] for row in conn.execute(sa.text("SELECT document_json FROM semantic_models"))]
        models = ontology_models_from(documents)
        if not models:
            print("error: no ontology stored in this database", file=sys.stderr)
            return 2
        rows = conn.execute(sa.text(_CLAIMS_SQL), {"corpus_id": args.corpus_id}).fetchall()
    counts = off_vocabulary_counts(models, rows)
    report = {
        "attributes_with_allowed_values": len(attribute_vocabularies(models)),
        "claims_read": len(rows),
        "off_vocabulary": counts,
        "off_vocabulary_total": sum(counts.values()),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
