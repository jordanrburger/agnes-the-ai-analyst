import argparse
import csv
import re
from collections import Counter
from pathlib import Path

AGENT_DIR = re.compile(r"^(C\d+b?|W2[A-Z])$")
SECOND_PASS = re.compile(r"^C\d+b$")


def category(status: str) -> str:
    return status.split(":")[0] if status else "missing"


def agent_dirs(run: Path) -> list[Path]:
    dirs = [
        p for p in run.iterdir() if p.is_dir() and AGENT_DIR.match(p.name) and (p / "coverage_status.csv").is_file()
    ]
    return sorted(dirs, key=lambda p: (bool(SECOND_PASS.match(p.name)), p.name))


def merge(run: Path) -> dict[str, tuple[str, str]]:
    final: dict[str, tuple[str, str]] = {}
    for directory in agent_dirs(run):
        with (directory / "coverage_status.csv").open() as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None or reader.fieldnames[:2] != ["id", "status"]:
                print(f"{directory.name}: coverage_status.csv has no 'id,status' header, skipped")
                continue
            for row in reader:
                row_id, status = (row.get("id") or "").strip(), (row.get("status") or "").strip()
                if row_id in final and SECOND_PASS.match(directory.name) and status.startswith("blocked"):
                    continue
                final[row_id] = (status, directory.name)
    return final


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Merge every $RUN/<agent>/coverage_status.csv (C<n>, C<n>b, W2<X>) into "
        "$RUN/triage/coverage_final.csv. A second-pass agent (C<n>b) overrides an earlier status unless its own "
        "status is blocked; rows outside the inventory (NEW-*, checklist ids) are kept with an empty owner."
    )
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument(
        "--patch-scope",
        type=Path,
        help="patch mode: a file of the inventory ids the diff touches (one per line); a row no agent recorded that "
        "is neither in it nor owned by C1 becomes 'n/a:patch mode, outside the diff', an in-scope one stays missing",
    )
    args = parser.parse_args()
    run = args.run_dir
    inventory = {r["id"]: r for r in csv.DictReader((run / "coverage" / "coverage.csv").open())}
    final = merge(run)
    if args.patch_scope:
        in_scope = {line.strip() for line in args.patch_scope.read_text().splitlines() if line.strip()}
        unknown = sorted(in_scope - set(inventory))
        if unknown:
            raise SystemExit(f"--patch-scope ids not in the inventory: {', '.join(unknown[:10])}")
        for row_id, row in inventory.items():
            if row_id not in final and row_id not in in_scope and row["owner"] != "C1":
                final[row_id] = ("n/a:patch mode, outside the diff", "lead")
    out = run / "triage" / "coverage_final.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "owner", "status", "by"])
        for row_id, row in inventory.items():
            status, by = final.get(row_id, ("missing", ""))
            writer.writerow([row_id, row["owner"], status, by])
        for row_id, (status, by) in final.items():
            if row_id not in inventory:
                writer.writerow([row_id, "", status, by])
    print("inventory", len(inventory), dict(Counter(category(final.get(i, ("", ""))[0]) for i in inventory)))
    for owner in sorted({r["owner"] for r in inventory.values()}):
        ids = [i for i in inventory if inventory[i]["owner"] == owner]
        print(" ", owner, len(ids), dict(Counter(category(final.get(i, ("", ""))[0]) for i in ids)))
    extra = [k for k in final if k not in inventory]
    print("rows outside the inventory:", len(extra), dict(Counter(category(final[k][0]) for k in extra)))


if __name__ == "__main__":
    main()
