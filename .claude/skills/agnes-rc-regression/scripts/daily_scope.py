import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

ROW_INSTRUCTIONS = (
    "Each row: verify the stated part of the PR as its changelog fragment and diff describe. "
    "Read the fragment at the PR's merge commit the row names (`git show <merge>:<fragment>`), "
    "because a release cut deletes fragments from later commits; read application code at the deployed "
    "head (`git show <head>:<path>`). Test it with the persona who sees it, on the surface where it lives "
    "(web, REST, MCP read tools, CLI read commands). Then try one variant next to the described path: "
    "a legacy or edge input (an old link, other letter case, the limit and one past it), the object "
    "another owner made, or the switch-off path. Name your comparison. Rows tagged "
    "[DEFERRED: over cap] are not worked."
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def classify(repo: Path, base: str, head: str, config: dict) -> list[dict]:
    skip = re.compile(config["skip_paths"])
    areas = [(name, re.compile(rx)) for name, rx in config["areas"]]
    title_areas = [(name, re.compile(rx, re.I)) for name, rx in config["title_areas"]]
    rows = []
    for line in git(repo, "log", "--first-parent", "--format=%H%x09%s%x09%b", f"{base}..{head}").splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not re.fullmatch(r"[0-9a-f]{40}", parts[0]):
            continue
        sha, subject = parts[0], parts[1]
        title = parts[2] if len(parts) > 2 and parts[2] else subject
        match = re.search(r"#(\d+)", subject)
        pr = match.group(1) if match else sha[:10]
        files = git(repo, "diff", "--name-only", f"{sha}^1", sha).split()
        stat = git(repo, "diff", "--shortstat", f"{sha}^1", sha)
        churn = sum(int(n) for n in re.findall(r"(\d+) (?:insertion|deletion)", stat))
        product = [f for f in files if not skip.match(f)]
        hits: Counter[str] = Counter()
        for path in product:
            hits[next((name for name, rx in areas if rx.search(path)), "other_server")] += 1
        area = hits.most_common(1)[0][0] if hits else "no_web_surface"
        if area in ("other_server", "web_shell_pages"):
            area = next((name for name, rx in title_areas if rx.search(title)), area)
        fragments = git(repo, "diff", "--name-only", "--diff-filter=AM", f"{sha}^1", sha, "--", "changelog.d/").split()
        rows.append(
            {
                "pr": pr,
                "sha": sha[:10],
                "churn": churn,
                "title": title,
                "area": area,
                "areas": dict(hits),
                "product_files": len(product),
                "fragments": fragments,
            }
        )
    return rows


def build_scope(run: Path, prs: list[dict], config: dict) -> dict:
    cap = config["row_cap_per_charter"]
    big = config["second_row_min_churn"]
    mapping = ["| PR | churn | area | charter | rows | title |", "|---|---|---|---|---|---|"]
    summary: dict = {
        "prs_total": len(prs),
        "no_web_surface": 0,
        "without_charter": 0,
        "cap": cap,
        "second_row_min_churn": big,
        "charters": {},
    }
    covered = {area for charter in config["charters"] for area in charter["areas"]}
    for charter in config["charters"]:
        cid = charter["id"]
        mine = sorted((p for p in prs if p["area"] in charter["areas"]), key=lambda p: -p["churn"])
        rows = []
        for p in mine:
            rows.append((p, "A", f"main user-visible change of #{p['pr']}"))
            if p["churn"] >= big:
                rows.append(
                    (
                        p,
                        "B",
                        f"a second part of #{p['pr']} row A does not cover (another page, surface, persona or edge case its changelog or diff names)",
                    )
                )
        lines = [f"# {cid} {charter['name']} (surfaces: {charter['surfaces']})", ROW_INSTRUCTIONS, ""]
        for i, (p, part, what) in enumerate(rows, 1):
            over = i > cap
            fragment = (
                f"{', '.join(p['fragments'])} @ {p['sha']}"
                if p["fragments"]
                else f"no fragment (read the PR diff: git diff {p['sha']}^1 {p['sha']})"
            )
            tag = " [DEFERRED: over cap]" if over else ""
            lines.append(
                f"{cid}-{i} #{p['pr']}{part} {what} | {p['title'][:100]} | fragment: {fragment if part == 'A' else 'same as row A'}{tag}"
            )
            mapping.append(
                f"| #{p['pr']} | {p['churn']} | {p['area']} | {cid} | {cid}-{i} ({part}){' deferred: cap' if over else ''} | {p['title'][:70]} |"
            )
        (run / "scope" / f"must_check_{cid}.md").write_text("\n".join(lines) + "\n")
        summary["charters"][cid] = {
            "name": charter["name"],
            "prs": len(mine),
            "rows_in_scope": len(rows),
            "rows_assigned": min(cap, len(rows)),
            "rows_deferred_cap": max(0, len(rows) - cap),
        }
    for p in prs:
        if p["area"] == "no_web_surface":
            summary["no_web_surface"] += 1
            mapping.append(
                f"| #{p['pr']} | {p['churn']} | no testable surface | - | out of scope | {p['title'][:70]} |"
            )
        elif p["area"] not in covered:
            summary["without_charter"] += 1
            mapping.append(
                f"| #{p['pr']} | {p['churn']} | {p['area']} | - | deferred: no charter | {p['title'][:70]} |"
            )
    summary["rows_in_scope"] = sum(c["rows_in_scope"] for c in summary["charters"].values())
    (run / "scope" / "mapping.md").write_text("\n".join(mapping) + "\n")
    (run / "scope" / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Map the PRs of a daily diff to charters and write the must-check lists."
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("daily_config.json"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    (args.run_dir / "scope").mkdir(parents=True, exist_ok=True)
    prs = classify(args.repo, args.base, args.head, config)
    (args.run_dir / "scope" / "prs.json").write_text(json.dumps(prs, indent=1))
    (args.run_dir / "scope" / "range").write_text(f"{args.base}..{args.head}\n")
    summary = build_scope(args.run_dir, prs, config)
    print(json.dumps({k: v for k, v in summary.items() if k != "charters"}))
    for cid, c in summary["charters"].items():
        print(cid, "rows", c["rows_in_scope"], "assigned", c["rows_assigned"], "over cap", c["rows_deferred_cap"])


main()
