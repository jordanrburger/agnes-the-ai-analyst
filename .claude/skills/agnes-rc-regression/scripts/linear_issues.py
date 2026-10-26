import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PRIORITY = {"urgent": 1, "high": 2, "medium": 3, "low": 4}
CLASS_LABEL = {
    "yes": "regression",
    "no": "pre-existing",
    "new-feature-defect": "new-feature-defect",
    "unknown": "unknown",
}


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def findings(run: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in sorted(run.glob("*/findings.jsonl")):
        if path.parent.name in ("src", "triage"):
            continue
        for row in load_jsonl(path):
            row.setdefault("charter", path.parent.name)
            out[row["id"]] = row
    for override in load_jsonl(run / "triage" / "lead.jsonl"):
        if override["id"] in out:
            out[override["id"]].update({k: v for k, v in override.items() if k != "id"})
    return out


def priority_of(finding: dict, plain: dict) -> str:
    if plain.get("regression") == "yes" or finding.get("severity") == "blocker":
        return "urgent"
    if plain.get("theme") == "security":
        return "high"
    if finding.get("severity") == "major":
        return "medium"
    return "low"


def labels_of(finding: dict) -> list[str]:
    area = "Web app" if finding.get("surface") == "UI" else "Platform"
    return ["Bug", "Fix", area]


SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
LINEAR_ID = re.compile(r"^[A-Z]+-\d+$")


def evidence_paths(run: Path, finding: dict) -> list[str]:
    charter = finding["charter"]
    if not SAFE_ID.match(charter):
        return []
    root = (run / charter).resolve()
    paths = []
    for raw in finding.get("evidence") or []:
        rel = raw if raw.startswith(f"{charter}/") else f"{charter}/{raw}"
        candidate = run / rel
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root):
            print(f"{finding['id']}: evidence path outside {charter}/ ignored: {raw}", file=sys.stderr)
            continue
        paths.append(rel)
    return paths


def build_zip(run: Path, out: Path, name: str, rel_paths: list[str]) -> Path | None:
    existing = [p for p in rel_paths if (run / p).is_file()]
    if not existing:
        return None
    target = out / f"{name}-evidence.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in existing:
            archive.write(run / rel, rel)
    return target


def header(meta: dict, finding_id: str) -> str:
    return (
        f"Finding **{finding_id}** from the manual regression of release candidate **{meta['rc']}** "
        f"(commit `{meta['commit'][:10]}`, image `{meta['image']}`) on {meta['rc_host']}, compared with "
        f"{meta['prev']} (commit `{meta['prev_commit'][:10]}`) on {meta['baseline_host']}, {meta['date']}. "
        f"Parent: [{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']}); "
        f"release [{meta['release']}](https://linear.app/keboola/issue/{meta['release']})."
    )


def issue_body(
    meta: dict, finding: dict, plain: dict, mapping: dict, zip_name: str | None, rel_paths: list[str]
) -> str:
    cls = CLASS_LABEL.get(plain.get("regression", "unknown"), "unknown")
    repro = finding.get("repro_count") or 0
    status = finding.get("status", "unconfirmed")
    lines = [
        header(meta, finding["id"]),
        "",
        "## Summary",
        "",
        plain["what"]["en"],
        "",
        plain["why"]["en"],
        "",
        "|  |  |",
        "| -- | -- |",
        f"| Class | **{cls}** |",
        f"| Severity | {finding.get('severity')} |",
        f"| Release-blocking | {finding.get('release_blocking', 'no')} |",
        f"| Status | {status} (reproduced {repro}×) |",
        f"| On {meta['prev']} (baseline) | {finding.get('baseline_result') or 'not compared'} |",
        f"| Surface / route | {finding.get('surface')} / `{finding.get('route', '')}` |",
        f"| Persona | {finding.get('persona', '')} |",
        f"| Found by | charter {finding['charter']} |",
        "",
        "## Steps to reproduce",
        "",
        finding.get("steps", ""),
        "",
        f"**Expected:** {finding.get('expected', '')}",
        "",
        f"**Actual:** {finding.get('actual', '')}",
        "",
        (
            f"Personas are roles, not real accounts (the run's `{meta['prefix']}*` users were purged): admin = an Agnes "
            "admin; analyst_a / analyst_b = plain members with the chat grant; viewer = a member without write "
            "grants; uiadmin = a local password admin; anon = no session."
        ),
        "",
        "## Cause and where to fix",
        "",
        f"* Suspected area (at `{meta['commit'][:10]}`): `{finding.get('suspected_area') or 'not located'}`",
        f"* Classification: {finding.get('regression_of') or cls}",
    ]
    if finding.get("lead_note"):
        lines.append(f"* Lead note: {finding['lead_note']}")
    lines += ["", f"**Suggested fix:** {plain['next']['en']}"]
    if mapping.get("match"):
        lines += [
            "",
            f"Related: [{mapping['match']}](https://linear.app/keboola/issue/{mapping['match']}) ({mapping['relation']}: {mapping['why']})",
        ]
    lines += ["", "## Evidence", ""]
    if zip_name:
        lines.append(f"Attached to this issue (Resources): `{zip_name}`, paths relative to the run directory:")
    else:
        lines.append("Paths relative to the run directory on the operator's machine:")
    lines.append("")
    lines += [f"* `{p}`" for p in rel_paths] or ["* none recorded"]
    lines += [
        "",
        f"How to work this issue: follow the Prompt document in the parent issue [{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']}).",
    ]
    return "\n".join(lines) + "\n"


def comment_body(meta: dict, finding: dict, plain: dict, mapping: dict) -> str:
    lines = [
        (
            f"Seen again in the manual regression of release candidate **{meta['rc']}** (commit `{meta['commit'][:10]}`) "
            f"on {meta['rc_host']}, {meta['date']} — parent [{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']}). "
            "Not filed again; the new evidence is attached here."
        ),
        "",
        f"**{finding['id']}** ({finding.get('severity')}, baseline {meta['prev']}: {finding.get('baseline_result') or 'not compared'}): {finding.get('title', '')}",
        "",
        f"* Steps: {finding.get('steps', '')}",
        f"* Actual: {finding.get('actual', '')}",
        f"* Suspected area at `{meta['commit'][:10]}`: `{finding.get('suspected_area') or 'not located'}`",
        f"* Match note: {mapping.get('why', '')}",
    ]
    if mapping.get("relation") == "incomplete-fix":
        lines.insert(2, "**The fix is incomplete: the defect still reproduces on this build.**")
        lines.insert(3, "")
    return "\n".join(lines) + "\n"


def is_reuse(match: dict) -> bool:
    return match.get("relation") == "duplicate" or (
        match.get("relation") == "incomplete-fix" and match.get("match_state") not in ("Done", "Canceled")
    )


def plan(args) -> list[dict]:
    run = Path(args.run_dir)
    meta = json.loads(Path(args.meta).read_text())
    out = run / "triage" / "linear"
    out.mkdir(parents=True, exist_ok=True)
    plain_all = json.loads((run / "triage" / "plain" / "findings_plain.json").read_text())
    mapping = {row["finding"]: row for row in load_jsonl(run / "triage" / "linear_map.jsonl")}
    filed = {row["finding"]: row for row in load_jsonl(out / "filed.jsonl")}
    groups = json.loads((run / "triage" / "merge.json").read_text()) if (run / "triage" / "merge.json").exists() else []
    all_findings = findings(run)
    rows = []
    merged: set[str] = set()
    for group in groups:
        members = [
            fid
            for fid in group["findings"]
            if SAFE_ID.match(fid) and fid in all_findings and fid in plain_all and not is_reuse(mapping.get(fid, {}))
        ]
        if len(members) < 2:
            continue
        merged.update(members)
        rows.append(merged_row(run, out, meta, group, members, all_findings, plain_all, mapping, filed))
    for fid, finding in sorted(all_findings.items()):
        if fid in merged or finding.get("status") in ("resolved", "not-a-bug", "duplicate"):
            continue
        if not SAFE_ID.match(fid):
            print(f"{fid!r}: not a finding id, skipped", file=sys.stderr)
            continue
        plain = plain_all.get(fid)
        if not plain:
            print(f"{fid}: no plain-language text, skipped", file=sys.stderr)
            continue
        match = mapping.get(fid, {})
        if match.get("match") and not LINEAR_ID.match(match["match"]):
            raise SystemExit(f"{fid}: linear_map match {match['match']!r} is not an issue id")
        rel_paths = evidence_paths(run, finding)
        reuse = is_reuse(match)
        action = "comment" if reuse else "create"
        name = f"{match['match']}-{fid}" if reuse else fid
        archive = build_zip(run, out, name, rel_paths)
        if action == "create":
            title = f"{fid}: {plain['title']['en']}"
            body = issue_body(meta, finding, plain, match, archive.name if archive else None, rel_paths)
        else:
            title = ""
            body = comment_body(meta, finding, plain, match)
        (out / f"{fid}.md").write_text(body)
        rows.append(
            {
                "finding": fid,
                "action": action,
                "target": match.get("match") if reuse else filed.get(fid, {}).get("issue"),
                "title": title,
                "priority": priority_of(finding, plain),
                "labels": labels_of(finding),
                "body": str(out / f"{fid}.md"),
                "zip": str(archive) if archive else None,
            }
        )
    (out / "plan.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def merged_row(run, out, meta, group, members, all_findings, plain_all, mapping, filed) -> dict:
    first = all_findings[members[0]]
    rel_paths = [p for fid in members for p in evidence_paths(run, all_findings[fid])]
    name = "+".join(members)
    archive = build_zip(run, out, name, rel_paths)
    sections = []
    for fid in members:
        part = issue_body(
            meta, all_findings[fid], plain_all[fid], mapping.get(fid, {}), None, evidence_paths(run, all_findings[fid])
        )
        part = part.split("\n", 2)[2]
        part = part.split("\nHow to work this issue:")[0]
        part = ("\n" + part).replace("\n## ", "\n### ")
        sections.append(f"## {fid}: {plain_all[fid]['title']['en']}\n{part}")
    intro = header(meta, ", ".join(members)).replace("Finding **", "Findings **")
    body = (
        "\n".join(
            [
                intro,
                "",
                f"**One root cause, one PR.** {group['why']}",
                "",
                *sections,
                "## Evidence",
                "",
                f"Attached to this issue (Resources): `{archive.name if archive else 'none'}`.",
                "",
                f"How to work this issue: follow the Prompt document in the parent issue [{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']}).",
            ]
        )
        + "\n"
    )
    (out / f"{name}.md").write_text(body)
    rank = min(PRIORITY[priority_of(all_findings[f], plain_all[f])] for f in members)
    return {
        "finding": name,
        "action": "create",
        "target": filed.get(name, {}).get("issue"),
        "title": f"{', '.join(members)}: {group['title']}",
        "priority": next(k for k, v in PRIORITY.items() if v == rank),
        "labels": labels_of(first),
        "body": str(out / f"{name}.md"),
        "zip": str(archive) if archive else None,
    }


def linear(*argv: str) -> str:
    result = subprocess.run(["linear", *argv], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"linear {argv[:2]} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def apply(args, rows: list[dict]) -> None:
    meta = json.loads(Path(args.meta).read_text())
    out = Path(args.run_dir) / "triage" / "linear"
    ledger = out / "filed.jsonl"
    done = {row["finding"] for row in load_jsonl(ledger)}
    for row in rows:
        if row["finding"] in done:
            continue
        if row["action"] == "create":
            if row["target"]:
                continue
            argv = [
                "issue",
                "create",
                "--team",
                meta["team"],
                "-t",
                row["title"],
                "--description-file",
                row["body"],
                "-a",
                "@me",
                "-p",
                row["priority"],
                "--project",
                meta["project"],
                "--cycle",
                str(meta["cycle"]),
                "--parent",
                meta["parent"],
                "--no-input",
                "-y",
            ]
            for label in row["labels"]:
                argv += ["-l", label]
            created = re.search(r"([A-Z]+-\d+)", linear(*argv))
            issue = created.group(1) if created else None
            if issue and row["zip"]:
                final = out / f"{issue}-{Path(row['zip']).name}"
                shutil.copyfile(row["zip"], final)
                linear("issue", "attach", issue, str(final))
        else:
            issue = row["target"]
            argv = ["issue", "comment", "add", issue, "--body-file", row["body"]]
            if row["zip"]:
                argv += ["--attach", row["zip"]]
            linear(*argv)
        with ledger.open("a") as handle:
            handle.write(
                json.dumps(
                    {"finding": row["finding"], "action": row["action"], "issue": issue, "priority": row["priority"]}
                )
                + "\n"
            )
        print(f"{row['finding']}: {row['action']} {issue}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render and file the run's findings as Linear issues under the QA parent"
    )
    parser.add_argument("--run-dir", required=True)
    parser.add_argument(
        "--meta",
        required=True,
        help="JSON: rc, commit, image, rc_host, prev, prev_commit, baseline_host, date, parent, release, prefix, team, project, cycle",
    )
    parser.add_argument(
        "--apply", action="store_true", help="create the issues and comments; without it only render and print the plan"
    )
    args = parser.parse_args()
    rows = plan(args)
    for row in rows:
        print(f"{row['finding']:8} {row['action']:7} {row['priority']:7} {row['target'] or '-':9} {row['title'][:90]}")
    if args.apply:
        apply(args, rows)


if __name__ == "__main__":
    main()
