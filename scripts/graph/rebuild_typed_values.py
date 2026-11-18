from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

DESCRIPTION = (
    "Rebuild the typed values (claim_values) of every claim from the ontology's current declarations. Run it once "
    "after turning graph_typed_values on, and again after an ontology edit changes which attributes are declared "
    "number, integer, date, datetime or list. It reads claims.attrs, never changes them, and rewrites claim_values "
    "in batches of --batch claims, one transaction each. --dry-run prints the counts without writing."
)


def _dsn(raw: str | None) -> str:
    dsn = raw or os.environ.get("DATABASE_URL") or os.environ.get("AGNES_DB_URL")
    if not dsn:
        raise SystemExit("pass --dsn or set DATABASE_URL")
    return dsn


def _counts(engine: sa.Engine) -> dict[str, int]:
    from src import graph_typed_values

    nodes, edges = graph_typed_values.declarations()
    declared_keys = sorted({key for by_type in (*nodes.values(), *edges.values()) for key in by_type})
    with engine.connect() as conn:
        claims = conn.execute(sa.text("SELECT COUNT(*) FROM claims")).scalar_one()
        with_keys = conn.execute(
            sa.text("SELECT COUNT(*) FROM claims WHERE attrs ?| CAST(:keys AS TEXT[])"), {"keys": declared_keys}
        ).scalar_one()
        values = conn.execute(sa.text("SELECT COUNT(*) FROM claim_values")).scalar_one()
    return {
        "declared_attributes": len(declared_keys),
        "claims": int(claims),
        "claims_with_a_declared_attribute": int(with_keys),
        "values_now": int(values),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--dsn", help="Postgres URL; defaults to DATABASE_URL")
    parser.add_argument("--batch", type=int, default=5000, help="claims per transaction (default 5000)")
    parser.add_argument("--after", help="resume after this claim id")
    parser.add_argument("--dry-run", action="store_true", help="print the counts and write nothing")
    args = parser.parse_args(argv)
    from src import graph_typed_values

    engine = sa.create_engine(_dsn(args.dsn))
    report: dict[str, object] = {"before": _counts(engine)}
    if not args.dry_run:
        report["rebuilt"] = graph_typed_values.rebuild(engine, batch_size=max(1, args.batch), after=args.after)
        report["after"] = _counts(engine)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
