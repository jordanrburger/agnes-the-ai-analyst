import argparse
import csv
from collections import Counter
from pathlib import Path

SECOND_PASS_SUFFIX = "b"


def category(status: str) -> str:
    return status.split(":")[0] if status else "missing"


def charter_dirs(run: Path) -> list[Path]:
    dirs = [p for p in run.iterdir() if p.is_dir() and (p / "coverage_status.csv").is_file()]
    return sorted(dirs, key=lambda p: (p.name.endswith(SECOND_PASS_SUFFIX), p.name))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Merge every $RUN/<charter>/coverage_status.csv into $RUN/triage/coverage_final.csv. A second-pass "
        "charter (name ending in 'b', e.g. C6b) overrides a first-pass status unless it is itself still blocked."
    )
    parser.add_argument("--run-dir", required=True, type=Path)
    args = parser.parse_args()
    run = args.run_dir
    inventory = {r["id"]: r for r in csv.DictReader((run / "coverage" / "coverage.csv").open())}
    final: dict[str, tuple[str, str]] = {}
    for directory in charter_dirs(run):
        with (directory / "coverage_status.csv").open() as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None or reader.fieldnames[:2] != ["id", "status"]:
                print(f"{directory.name}: coverage_status.csv has no 'id,status' header, skipped")
                continue
            for row in reader:
                row_id, status = (row.get("id") or "").strip(), (row.get("status") or "").strip()
                previous = final.get(row_id)
                second_pass = directory.name.endswith(SECOND_PASS_SUFFIX)
                if previous and second_pass and status.startswith("blocked") and not previous[0].startswith("blocked"):
                    continue
                final[row_id] = (status, directory.name)
    out = run / "triage" / "coverage_final.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "owner", "status", "by"])
        for row_id, row in inventory.items():
            status, by = final.get(row_id, ("missing", ""))
            writer.writerow([row_id, row["owner"], status, by])
    print("inventory", len(inventory), dict(Counter(category(final.get(i, ("", ""))[0]) for i in inventory)))
    for owner in sorted({r["owner"] for r in inventory.values()}):
        ids = [i for i in inventory if inventory[i]["owner"] == owner]
        print(" ", owner, len(ids), dict(Counter(category(final.get(i, ("", ""))[0]) for i in ids)))
    extra = [k for k in final if k not in inventory]
    print("rows outside the inventory (NEW-*, LIVE-*, checklist ids):", len(extra))


if __name__ == "__main__":
    main()
