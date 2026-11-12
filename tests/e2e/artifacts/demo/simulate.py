#!/usr/bin/env python3
"""Change the demo data so a Refresh in the demo artifacts shows new numbers.

    simulate.py bump --region EU --pct 15   # every EU deal +15 %
    simulate.py bump --pct -10              # every deal -10 %
    simulate.py new-day                     # append one more day of deals
    simulate.py reset                       # back to the seeded baseline
    simulate.py show                        # print current totals only
    simulate.py requery                     # new Sales rep view version with changed SQL
    simulate.py new-version                 # new revision of the travel policy (Test 07)

Each command rewrites the parquet files and extract.duckdb inside the app
container (/data/extracts/demo/), then triggers the `local` sync so the
orchestrator re-attaches the extract. It does NOT refresh any artifact: that
is the point of the demo - press Refresh in the Finance dashboard (or call
`POST /api/artifacts/{id}/data/refresh`) and watch the numbers move.
Add `--refresh` to also enqueue the Finance dashboard's shared refresh.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_common as dc

FINANCE_TITLE = "Test 01 — Finance dashboard"
SALES_TITLE = "Test 02 — Sales rep view"
TRAVEL_TITLE = "Test 07 — Shared with me (watch)"


def find(c, title: str) -> dict:
    body = dc.expect(c.get("/api/artifacts", params={"limit": 200}), 200)
    art = next((a for a in body.get("data", []) if a.get("title") == title and not a.get("trashed_at")), None)
    if art is None:
        dc.die(f"{title!r} not found - run seed.py first")
    return art


def requery(c) -> None:
    """Publish a new version of the Sales rep view whose query set differs
    (the "latest deals" LIMIT flips between 12 and 15). Every data token
    minted before this is stale: an open page's next Refresh is refused
    until the reader reloads. seed.py restores the canonical version."""
    import pages

    art = find(c, SALES_TITLE)
    manifest = dc.expect(c.get(f"/api/artifacts/{art['id']}/data"), 200).get("queries") or []
    current = next((q.get("max_rows") for q in manifest if q.get("name") == "my_recent"), 12)
    limit = 15 if current == 12 else 12
    queries = [dict(q) for q in pages.SALES_QUERIES]
    for q in queries:
        if q["name"] == "my_recent":
            q["sql"] = str(q["sql"]).replace("LIMIT 12", f"LIMIT {limit}")
            q["max_rows"] = limit
    dc.expect(
        c.post(
            f"/api/artifacts/{art['id']}/versions",
            json={
                "base_version": art["head_version"],
                "require_head": False,
                "html": pages.SALES_HTML,
                "queries": queries,
            },
        ),
        200,
        201,
    )
    # Forget seed.py's content digest for this artifact, so the next seed run
    # publishes the canonical version again.
    state_file = Path(__file__).resolve().parent / ".state.json"
    if state_file.exists():
        state = json.loads(state_file.read_text())
        state.pop(art["id"], None)
        state_file.write_text(json.dumps(state, indent=2, sort_keys=True))
    print(f"Sales rep view: new version {art['head_version'] + 1} (latest deals LIMIT {limit}).")
    print("An open Sales rep view page now gets 'reload the document' on its next Refresh.")


def new_version(c) -> None:
    """Publish the next revision of Alice's travel policy (Test 07), so a
    reader's watch on it has a change to report. Published by the admin,
    who is an Editor of every artifact."""
    import pages

    art = find(c, TRAVEL_TITLE)
    revision = int(art["head_version"]) + 1
    dc.expect(
        c.post(
            f"/api/artifacts/{art['id']}/versions",
            json={
                "base_version": art["head_version"],
                "require_head": False,
                "markdown": pages.travel_policy(revision),
                "note": f"Daily allowance raised (revision {revision})",
            },
        ),
        200,
        201,
    )
    print(f"Travel policy: version {revision} published (daily allowance {45 + 5 * (revision - 1)} EUR).")
    print("A watch on it reports the change within a minute or so.")


def refresh_finance(c) -> None:
    art = find(c, FINANCE_TITLE)
    before = dc.expect(c.get(f"/api/artifacts/{art['id']}/data"), 200)
    resp = c.post(f"/api/artifacts/{art['id']}/data/refresh")
    if resp.status_code == 429:
        detail = resp.json().get("detail") or resp.json()
        print(f"Finance dashboard: refresh refused inside the cadence window - {detail}")
        return
    dc.expect(resp, 200, 202)
    old = before.get("generation", 0)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        after = dc.expect(c.get(f"/api/artifacts/{art['id']}/data"), 200)
        if after.get("generation", 0) > old:
            rows = (after.get("snapshots") or {}).get("revenue_by_region", {}).get("rows") or []
            print(f"Finance dashboard refreshed (generation {after['generation']}):")
            for region, revenue in rows:
                print(f"  {region:6} {revenue:>14,.2f}")
            return
        time.sleep(1.5)
    dc.die("the Finance dashboard refresh did not land within 60s")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bump", help="scale deal amounts by a percentage")
    b.add_argument("--region", help="EU, NA, APAC or LATAM (default: all regions)")
    b.add_argument("--pct", type=float, required=True, help="percentage, e.g. 15 or -10")
    sub.add_parser("new-day", help="append one day of deals after the latest date")
    sub.add_parser("reset", help="restore the seeded baseline")
    sub.add_parser("show", help="print the current totals without changing anything")
    sub.add_parser("requery", help="publish a Sales rep view version with changed SQL (stale-token test)")
    sub.add_parser("new-version", help="publish a new revision of the travel policy (Test 07, watch test)")
    for sp in sub.choices.values():
        sp.add_argument("--refresh", action="store_true", help="also refresh the Finance dashboard")
    args = p.parse_args()

    c = dc.api()
    if args.cmd == "requery":
        requery(c)
        return
    if args.cmd == "new-version":
        new_version(c)
        return
    if args.cmd == "bump":
        if args.region and args.region not in set(dc.REPS.values()):
            dc.die(f"unknown region {args.region!r}; use one of {sorted(set(dc.REPS.values()))}")
        summary = dc.write_demo_data("bump", region=args.region, pct=args.pct)
    elif args.cmd == "show":
        summary = dc.write_demo_data("ensure")
    else:
        summary = dc.write_demo_data(args.cmd)

    if args.cmd != "show":
        dc.trigger_rebuild(c)
    print(f"Demo data ({summary['rows']} deals, as of {summary['as_of']}), total {summary['total']:,.2f}:")
    for region, revenue in summary["by_region"].items():
        print(f"  {region:6} {revenue:>14,.2f}")
    if args.refresh:
        refresh_finance(c)
    elif args.cmd != "show":
        print("Now press Refresh in the Finance dashboard (or rerun with --refresh).")


if __name__ == "__main__":
    main()
