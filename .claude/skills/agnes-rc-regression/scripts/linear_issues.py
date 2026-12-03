import argparse
import fcntl
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

PRIORITY = {"urgent": 1, "high": 2, "medium": 3, "low": 4}
CLASS_LABEL = {
    "yes": "regression",
    "no": "pre-existing",
    "new-feature-defect": "new-feature-defect",
    "unknown": "unknown",
}
CLOSED = ("resolved", "not-a-bug")
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
LINEAR_ID = re.compile(r"^[A-Z]+-\d+$")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"{path} not found")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve()
classify_regression = _load("build_report", HERE.with_name("build_report.py")).classify_regression
RC_SCRIPTS = HERE.parents[4] / "scripts" / "rc"
SUITE_PREFIX = "tests/remote/"
QA_LABEL = "QA"
SUITE_CHARTER = "baseline"
FAILING = ("failed", "xfailed")
NOT_FAILING_CLASS = "known_now_passing"
CLOSED_STATES = ("Done", "Canceled", "Duplicate")
EVIDENCE_DIRS = {"evidence", "shots"}
UPGRADE_DOMAIN = "domain:operation"
find_secrets = _load("scan_secrets", RC_SCRIPTS / "scan_secrets.py").find_secrets
domains = _load("rc_domains", RC_SCRIPTS / "domains.py")
reporter = _load("rc_linear_report", RC_SCRIPTS / "linear_report.py")
domain_for_key = reporter.with_upgrade_domain(domains.domain_for, UPGRADE_DOMAIN)
summary = _load("rc_summarize_junit", RC_SCRIPTS / "summarize_junit.py")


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
            row["charter"] = path.parent.name
            out[row["id"]] = row
    for override in load_jsonl(run / "triage" / "lead.jsonl"):
        if override["id"] in out:
            out[override["id"]].update({k: v for k, v in override.items() if k not in ("id", "charter")})
    if any(finding.get("key") is not None or finding.get("tests") is not None for finding in out.values()):
        keys = suite_keys(run)
        for finding in out.values():
            finding["suite_keys"] = keys
    return out


def is_release_blocking(finding: dict) -> bool:
    return str(finding.get("release_blocking") or "").strip().lower().startswith("yes")


def priority_of(finding: dict, plain: dict) -> str:
    if (
        classify_regression(finding, plain) == "yes"
        or finding.get("severity") == "blocker"
        or is_release_blocking(finding)
    ):
        return "urgent"
    if plain.get("theme") == "security":
        return "high"
    if finding.get("severity") == "major":
        return "medium"
    return "low"


def is_baseline_instance(path: Path) -> bool:
    return SUITE_CHARTER in path.parts[:-1] or SUITE_CHARTER in re.split(r"[.-]", path.stem)


def suite_keys(run: Path) -> dict[str, str]:
    keys: dict[str, str] = {}
    root = run / SUITE_CHARTER
    reports = [path for path in sorted(root.rglob("*")) if EVIDENCE_DIRS.isdisjoint(path.relative_to(root).parts[:-1])]
    for path in reports:
        if path.suffix != ".xml" or is_baseline_instance(path.relative_to(root)):
            continue
        try:
            cases = summary.parse_junit(path)
        except summary.InputError as error:
            raise SystemExit(f"{path.relative_to(run)}: unreadable junit ({type(error).__name__})") from None
        keys.update({case.node_id: summary.group_key(case.node_id)[0] for case in cases if case.outcome in FAILING})
    for path in reports:
        if path.name != "result.json" or is_baseline_instance(path.relative_to(root)):
            continue
        for found in json.loads(path.read_text()).get("findings") or []:
            if found.get("class") == NOT_FAILING_CLASS:
                continue
            keys[found["key"]] = found["key"]
            keys.update(dict.fromkeys(found.get("node_ids") or [], found["key"]))
    return keys


def suite_names(finding: dict) -> list[str]:
    key, tests = finding.get("key"), finding.get("tests")
    names = ([] if key is None else [key]) + ([] if tests is None else tests if isinstance(tests, list) else [tests])
    if not all(isinstance(name, str) and name.strip() for name in names):
        raise SystemExit(f"{finding['id']}: key must be text and tests a list of test node ids")
    return [name.strip().removeprefix(SUITE_PREFIX) for name in names]


def keys_of(finding: dict) -> list[str]:
    names = suite_names(finding)
    known = finding.get("suite_keys") or {}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SystemExit(
            f"{finding['id']}: {shown(unknown)} is in no result.json or junit under {SUITE_CHARTER}/; copy the name "
            "from there (re-run the test with --junitxml when there is none)"
        )
    return list(dict.fromkeys(known[name] for name in names))


def fingerprints_of(finding: dict) -> list[str]:
    keys = keys_of(finding)
    if finding["charter"] == SUITE_CHARTER and not keys:
        raise SystemExit(f"{finding['id']}: a finding of the deterministic suite needs tests (or key) to be filed")
    return list(dict.fromkeys(reporter.fingerprint(key) for key in keys))


def domain_of(finding: dict) -> str:
    label = finding.get("domain")
    if label is not None:
        known = domains.load_domains().labels
        if not isinstance(label, str) or label not in known:
            raise SystemExit(f"{finding['id']}: domain {shown(label)} is not one of {sorted(known)}")
        return label
    keys = keys_of({**finding, "key": None}) or keys_of(finding)
    if keys:
        return domain_for_key(keys[0])[0]
    return domains.load_domains().fallback


def labels_of(finding: dict) -> list[str]:
    area = "Web app" if finding.get("surface") == "UI" else "Platform"
    return ["Bug", "Fix", QA_LABEL, area, domain_of(finding)]


def with_fingerprints(body: str, members: list[dict]) -> str:
    marks = list(dict.fromkeys(fp for finding in members for fp in fingerprints_of(finding)))
    if not marks:
        return body
    return body.rstrip("\n") + "\n\n" + "\n".join(reporter.FINGERPRINT_PREFIX + fp for fp in marks) + "\n"


def shown(value) -> str:
    items = value if isinstance(value, list) else [value]
    return "<withheld: secret-like>" if any(find_secrets(str(item)) for item in items) else str(value)


def evidence_paths(run: Path, finding: dict) -> list[str]:
    charter = finding["charter"]
    charter_dir = run / charter
    if not SAFE_ID.match(charter) or charter_dir.is_symlink():
        return []
    root = charter_dir.resolve()
    if not root.is_relative_to(run.resolve()):
        return []
    paths = []
    for raw in finding.get("evidence") or []:
        if Path(raw).is_absolute():
            if not Path(raw).resolve().is_relative_to(root):
                print(f"{finding['id']}: evidence path outside {charter}/ ignored: {shown(raw)}", file=sys.stderr)
                continue
            raw = str(Path(raw).resolve().relative_to(run.resolve()))
        rel = raw if raw.startswith(f"{charter}/") else f"{charter}/{raw}"
        candidate = run / rel
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root):
            print(f"{finding['id']}: evidence path outside {charter}/ ignored: {shown(raw)}", file=sys.stderr)
            continue
        paths.append(rel)
    return paths


def is_archive(path: Path) -> bool:
    with path.open("rb") as handle:
        head = handle.read(6)
    return zipfile.is_zipfile(path) or head[:2] == b"\x1f\x8b" or head[:3] == b"BZh" or head == b"\xfd7zXZ\x00"


def build_zip(run: Path, out: Path, name: str, rel_paths: list[str]) -> Path | None:
    existing = [p for p in rel_paths if (run / p).is_file() and not is_archive(run / p)]
    packed = [p for p in rel_paths if (run / p).is_file() and is_archive(run / p)]
    if packed:
        print(
            f"{name}: compressed evidence left out, extract and attach it by hand after a scan: {shown(packed)}",
            file=sys.stderr,
        )
    missing = [p for p in rel_paths if p not in existing and p not in packed]
    if missing:
        print(f"{name}: evidence files missing, not attached: {shown(missing)}", file=sys.stderr)
    if not existing:
        return None
    target = out / f"{name}-evidence.zip"
    tmp = out / f".{name}-evidence.{os.getpid()}.zip"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in existing:
            archive.write(run / rel, rel)
    os.replace(tmp, target)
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
    cls = CLASS_LABEL[classify_regression(finding, plain)]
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
            f"Personas are roles, not real accounts (the run's `{meta['prefix']}*` users are removed at the end of "
            "the run): admin = an Agnes admin; analyst_a = a member of group A, which holds the chat grant and the sales data package; analyst_b = a member of group B, without those grants; viewer = "
            "a member without write grants; uiadmin = a local password admin; anon = no session."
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
            (
                f"Related: [{mapping['match']}](https://linear.app/keboola/issue/{mapping['match']}) "
                f"({mapping['relation']}: {mapping['why']})"
            ),
        ]
    lines += ["", "## Evidence", ""]
    if zip_name:
        lines.append(f"Attached to this issue (Resources): `{zip_name}`, paths relative to the run directory:")
    else:
        lines.append("Paths relative to the run directory on the operator's machine:")
    lines.append("")
    attached = [
        p for p in rel_paths if (Path(meta["run_dir"]) / p).is_file() and not is_archive(Path(meta["run_dir"]) / p)
    ]
    lines += [f"* `{p}`" for p in attached] or ["* none recorded"]
    lines += [
        "",
        (
            "How to work this issue: follow the Prompt document in the parent issue "
            f"[{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']})."
        ),
    ]
    return "\n".join(lines) + "\n"


def comment_body(meta: dict, finding: dict, mapping: dict, has_zip: bool) -> str:
    lines = [
        (
            f"Seen again in the manual regression of release candidate **{meta['rc']}** (commit `{meta['commit'][:10]}`) "
            f"on {meta['rc_host']}, {meta['date']} — parent [{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']}). "
            "Not filed again; "
            + ("the new evidence is attached here." if has_zip else "no evidence files were recorded for it.")
        ),
        "",
        (
            f"**{finding['id']}** ({finding.get('severity')}, baseline {meta['prev']}: "
            f"{finding.get('baseline_result') or 'not compared'}): {finding.get('title', '')}"
        ),
        "",
        f"* Steps: {finding.get('steps', '')}",
        f"* Actual: {finding.get('actual', '')}",
        f"* Suspected area at `{meta['commit'][:10]}`: `{finding.get('suspected_area') or 'not located'}`",
        f"* Match note: {mapping.get('why', '')}",
    ]
    if mapping.get("relation") == "incomplete-fix":
        lines[2:2] = ["**The fix is incomplete: the defect still reproduces on this build.**", ""]
    return "\n".join(lines) + "\n"


def is_reuse(match: dict) -> bool:
    return match.get("relation") == "duplicate" or (
        match.get("relation") == "incomplete-fix" and match.get("match_state") not in CLOSED_STATES
    )


def closed_matches(matches: dict[str, dict]) -> dict[str, str]:
    return {fid: match["match"] for fid, match in matches.items() if match.get("relation") == "incomplete-fix"}


def eligible(fid: str, finding: dict | None, plain: dict | None, args, match: dict | None = None) -> bool:
    if finding is None or not SAFE_ID.match(fid):
        return False
    if finding.get("status") in CLOSED:
        return False
    if finding.get("status") == "duplicate" and match is not None and not is_reuse(match):
        return False
    reproduced = (finding.get("repro_count") or 0) >= 2
    if args.confirmed_only and not (
        finding.get("status") == "confirmed" or (finding.get("status") == "duplicate" and reproduced)
    ):
        return False
    return not args.priority or priority_of(finding, plain or {}) in args.priority


def validated_groups(groups: list[dict]) -> list[dict]:
    seen: set[str] = set()
    for group in groups:
        members = group["findings"]
        if len(set(members)) != len(members) or seen & set(members):
            raise SystemExit(f"merge.json: group {members} repeats a finding or overlaps another group")
        seen.update(members)
    return groups


def load_ledger(path: Path) -> list[dict]:
    rows = load_jsonl(path)
    for row in rows:
        row.setdefault("members", row["finding"].split("+"))
        if "attach_pending" not in row:
            row["attach_pending"] = row.get("attached") is False
        members = row["members"]
        if (
            not members
            or len(set(members)) != len(members)
            or any(not SAFE_ID.match(m) for m in members)
            or row["finding"] != "+".join(members)
        ):
            raise SystemExit(f"filed.jsonl: {row['finding']!r} does not match its members {members!r}")
        if row.get("issue") and not LINEAR_ID.match(row["issue"]):
            raise SystemExit(f"filed.jsonl: {row['issue']!r} is not an issue id")
        if row.get("confirmed", True) and not row.get("issue"):
            raise SystemExit(f"filed.jsonl: {row['finding']!r} is confirmed without an issue id")
    return rows


def members_of(row: dict) -> list[str]:
    return row.get("members") or row["finding"].split("+")


def filed_members(ledger_rows: list[dict]) -> dict[str, str]:
    out = {}
    for row in ledger_rows:
        for member in members_of(row):
            out[member] = row.get("issue") or ""
    return out


def merged_row(run, out, meta, group, members, all_findings, plain_all, mapping) -> dict:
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
    body = "\n".join(
        [
            intro,
            "",
            f"**Grouped for one change.** {group['why']}",
            "",
            *sections,
            "## Evidence",
            "",
            (
                f"Attached to this issue (Resources): `{archive.name}`."
                if archive
                else "No evidence files were recorded for these findings."
            ),
            "",
            (
                "How to work this issue: follow the Prompt document in the parent issue "
                f"[{meta['parent']}](https://linear.app/keboola/issue/{meta['parent']})."
            ),
        ]
    )
    (out / f"{name}.md").write_text(with_fingerprints(body + "\n", [all_findings[fid] for fid in members]))
    labels, *_ = [labels_of(all_findings[fid]) for fid in members]
    rank = min(PRIORITY[priority_of(all_findings[f], plain_all[f])] for f in members)
    return {
        "finding": name,
        "members": members,
        "action": "create",
        "target": None,
        "title": f"{', '.join(members)}: {group['title']}",
        "priority": next(k for k, v in PRIORITY.items() if v == rank),
        "labels": labels,
        "fingerprints": {fid: fingerprints_of(all_findings[fid]) for fid in members},
        "closed_matches": closed_matches({fid: mapping.get(fid, {}) for fid in members}),
        "body": str(out / f"{name}.md"),
        "zip": str(archive) if archive else None,
    }


def plan(args) -> list[dict]:
    run = Path(args.run_dir)
    meta = {**json.loads(Path(args.meta).read_text()), "run_dir": str(run)}
    out = run / "triage" / "linear"
    out.mkdir(parents=True, exist_ok=True)
    plain_file = run / "triage" / "plain" / "findings_plain.json"
    plain_all = json.loads(plain_file.read_text()) if plain_file.exists() else {}
    mapping = {row["finding"]: row for row in load_jsonl(run / "triage" / "linear_map.jsonl")}
    for fid, match in mapping.items():
        if match.get("relation") in ("duplicate", "incomplete-fix") and not match.get("match"):
            raise SystemExit(f"{fid}: linear_map relation {match['relation']} names no issue")
        if match.get("match") and not LINEAR_ID.match(match["match"]):
            raise SystemExit(f"{fid}: linear_map match {match['match']!r} is not an issue id")
    already = filed_members(load_ledger(out / "filed.jsonl"))
    merge_file = run / "triage" / "merge.json"
    groups = validated_groups(json.loads(merge_file.read_text()) if merge_file.exists() else [])
    all_findings = findings(run)
    for pending in [r for r in load_ledger(out / "filed.jsonl") if r.get("attach_pending")]:
        if not pending.get("attach_pending") or (out / f"{pending['finding']}-evidence.zip").is_file():
            continue
        rel_paths = [p for m in members_of(pending) if m in all_findings for p in evidence_paths(run, all_findings[m])]
        build_zip(run, out, pending["finding"], rel_paths)
    rows = []
    deferred: list[str] = []
    stranded = [
        fid
        for fid, finding in all_findings.items()
        if finding.get("status") == "duplicate" and fid in mapping and not is_reuse(mapping[fid]) and fid not in already
    ]
    unmapped: list[str] = []
    grouped: set[str] = set()
    for group in groups:
        members = [
            fid
            for fid in group["findings"]
            if not is_reuse(mapping.get(fid, {}))
            and (all_findings.get(fid) or {}).get("status") not in (*CLOSED, "duplicate")
        ]
        if len(members) < 2:
            continue
        grouped.update(members)
        done = [m for m in members if m in already]
        if done:
            if len(done) != len(members) or len({already[m] for m in members}) != 1:
                print(f"merge group {members}: {done} already filed separately; not filed again", file=sys.stderr)
            continue
        unclassified = [
            fid
            for fid in members
            if fid not in plain_all
            and eligible(
                fid, all_findings.get(fid), None, SimpleNamespace(priority=None, confirmed_only=args.confirmed_only)
            )
        ]
        if args.priority and unclassified:
            deferred.extend(unclassified)
            continue
        if not any(eligible(fid, all_findings.get(fid), plain_all.get(fid), args) for fid in members):
            continue
        unmapped.extend(fid for fid in members if fid not in mapping)
        incomplete = [
            fid for fid in members if not SAFE_ID.match(fid) or fid not in all_findings or fid not in plain_all
        ]
        if incomplete:
            deferred.extend(incomplete)
            print(
                f"merge group {group['findings']}: {incomplete} lack a finding or plain text; deferred", file=sys.stderr
            )
            continue
        rows.append(merged_row(run, out, meta, group, members, all_findings, plain_all, mapping))
    for fid, finding in sorted(all_findings.items()):
        unfiltered = SimpleNamespace(priority=None, confirmed_only=args.confirmed_only)
        if (
            args.priority
            and fid not in plain_all
            and fid not in grouped
            and fid not in already
            and eligible(fid, finding, None, unfiltered, mapping.get(fid))
        ):
            deferred.append(fid)
            continue
        if fid in grouped or fid in already or not eligible(fid, finding, plain_all.get(fid), args, mapping.get(fid)):
            continue
        if fid not in mapping:
            unmapped.append(fid)
            continue
        match = mapping[fid]
        plain = plain_all.get(fid)
        if plain is None and not is_reuse(match):
            deferred.append(fid)
            continue
        rel_paths = evidence_paths(run, finding)
        reuse = is_reuse(match)
        name = f"{match['match']}-{fid}" if reuse else fid
        archive = build_zip(run, out, name, rel_paths)
        if reuse:
            title = ""
            body = comment_body(meta, finding, match, archive is not None)
        else:
            assert plain is not None
            title = f"{fid}: {plain['title']['en']}"
            body = issue_body(meta, finding, plain, match, archive.name if archive else None, rel_paths)
            body = with_fingerprints(body, [finding])
        (out / f"{fid}.md").write_text(body)
        rows.append(
            {
                "finding": fid,
                "members": [fid],
                "action": "comment" if reuse else "create",
                "target": match.get("match") if reuse else None,
                "title": title,
                "priority": priority_of(finding, plain or {}),
                "labels": labels_of(finding),
                "fingerprints": {fid: fingerprints_of(finding)},
                "closed_matches": {} if reuse else closed_matches({fid: match}),
                "body": str(out / f"{fid}.md"),
                "zip": str(archive) if archive else None,
            }
        )
    if stranded:
        print(
            f"{stranded}: status duplicate but linear_map.jsonl names no open issue to comment on; "
            "set the status to resolved (for a duplicate of another finding of this run) or fix the mapping",
            file=sys.stderr,
        )
        if args.apply:
            raise SystemExit("resolve the stranded duplicates, then re-run --apply")
    if unmapped:
        print(
            f"{unmapped}: not in linear_map.jsonl (map them, null relation when nothing matches); not filed",
            file=sys.stderr,
        )
        if args.apply:
            raise SystemExit("map every selected finding in linear_map.jsonl, then re-run --apply")
    if deferred:
        print(f"{deferred}: no plain-language text in findings_plain.json; not filed", file=sys.stderr)
        if args.apply:
            raise SystemExit("write the missing plain-language texts (or close those findings), then re-run --apply")
    (out / "plan.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def linear(*argv: str) -> str:
    result = subprocess.run(["linear", *argv], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"linear {' '.join(argv[:2])} failed: {result.stderr.strip()[:300]}")
    return result.stdout


OPEN_MATCHES_QUERY = """
query($key: String!, $text: String!, $closed: [String!]!, $first: Int!, $after: String) {
  issues(first: $first, after: $after, filter: {
    team: {key: {eq: $key}}, description: {contains: $text}, state: {type: {nin: $closed}}
  }) {
    nodes { id identifier url createdAt archivedAt description state { type } comments(first: 1) { nodes { body } } }
    pageInfo { hasNextPage endCursor }
  }
}
"""


def open_matches(team: str, fp: str) -> list[str]:
    variables: dict = {
        "key": team,
        "text": reporter.FINGERPRINT_PREFIX + fp,
        "closed": list(reporter.CLOSED_STATE_TYPES),
        "first": reporter.PAGE_SIZE,
    }
    nodes: list[dict] = []
    page = {"hasNextPage": True, "endCursor": None}
    while page["hasNextPage"]:
        variables["after"] = page["endCursor"]
        answer = json.loads(linear("api", OPEN_MATCHES_QUERY, "--variables-json", json.dumps(variables)))
        issues = (answer.get("data") or {}).get("issues")
        if answer.get("errors") or not issues:
            raise RuntimeError("linear api gave no issues for the fingerprint lookup")
        nodes += issues["nodes"]
        page = issues["pageInfo"]
    return [issue.identifier for issue in reporter.issues_marked_with(nodes, fp) if not issue.closed]


TARGET_QUERY = "query($id: String!) { issue(id: $id) { archivedAt team { key } state { type } } }"


def target_state(issue: str) -> tuple[str, bool]:
    answer = json.loads(linear("api", TARGET_QUERY, "--variables-json", json.dumps({"id": issue})))
    node = (answer.get("data") or {}).get("issue")
    if answer.get("errors") or not node:
        raise RuntimeError(f"linear api gave no issue {issue}")
    is_open = not node["archivedAt"] and node["state"]["type"] not in reporter.CLOSED_STATE_TYPES
    return node["team"]["key"], is_open


def refuse_stale_matches(team: str, rows: list[dict]) -> None:
    targets = {row["target"]: row["finding"] for row in rows if row["action"] == "comment"}
    closed = [f"{finding} is mapped to {issue}" for issue, finding in targets.items() if target_state(issue) != (team, True)]
    if closed:
        raise SystemExit(
            f"{closed}: the issue is closed or not in team {team}. Wrong team: correct the issue. Closed: map it as "
            "related (or incomplete-fix with its match_state) and, when the finding's status is duplicate, set it "
            "back to confirmed in triage/lead.jsonl. Then re-run --apply"
        )
    reopened = [
        f"{member} continues {issue}"
        for row in rows
        for member, issue in row["closed_matches"].items()
        if target_state(issue) != (team, False)
    ]
    if reopened:
        raise SystemExit(f"{reopened}: the issue is open again or not in team {team}; refresh its mapping, then re-run --apply")


def refuse_duplicates(team: str, rows: list[dict]) -> None:
    owners: dict[str, dict[str, str]] = {}
    creating: dict[str, set[str]] = {}
    for row in rows:
        for member, marks in row["fingerprints"].items():
            for fp in marks:
                owners.setdefault(fp, {})[member] = row["target"] or row["finding"]
                if row["action"] == "create":
                    creating.setdefault(fp, set()).add(member)
    problems = []
    open_owners = {fp: open_matches(team, fp) for fp in owners}
    owned = {
        (member, issue)
        for fp, members in owners.items()
        for member in members
        for issue in open_owners[fp]
    }
    for fp, members in owners.items():
        if len(set(members.values())) > 1 and (fp in creating or not open_owners[fp]):
            problems.append(
                f"{sorted(members)} are the same failure: merge them in merge.json, map them to the same issue, "
                "or list the tests of one in the tests of the other and close it as resolved"
            )
        found = open_owners[fp]
        if len(found) > 1:
            problems.append(f"{sorted(members)} is open more than once, as {sorted(found)}: keep its rc-fingerprint line on one")
        if fp in creating:
            problems += [
                f"{sorted(creating[fp])} already open as {issue}: map each as a duplicate in linear_map.jsonl"
                for issue in found
            ]
        elif found and all((member, target) in owned for member, target in members.items()):
            for member, target in members.items():
                if target not in found:
                    print(
                        f"{member} is commented on {target}; its other test is open as {sorted(found)}",
                        file=sys.stderr,
                    )
        elif found and set(members.values()) - set(found):
            problems.append(
                f"{sorted(members)} mapped to {sorted(set(members.values()))} but already open as {sorted(found)}: "
                "correct linear_map.jsonl"
            )
        elif not found:
            for target in sorted(set(members.values())):
                problems.append(
                    f"{sorted(members)}: add the line '{reporter.FINGERPRINT_PREFIX}{fp}' to the description of {target}"
                )
    if problems:
        raise SystemExit("; ".join(problems) + "; then re-run --apply")


def refuse_unmarked(team: str, run: Path, ledger_rows: list[dict]) -> None:
    known = findings(run)
    problems = []
    for row in ledger_rows:
        members = [known[m] for m in members_of(row) if m in known]
        if not any(m["charter"] == SUITE_CHARTER or suite_names(m) for m in members):
            continue
        marks = list(dict.fromkeys(fp for member in members for fp in fingerprints_of(member)))
        owner_team, is_open = target_state(row["issue"])
        if owner_team != team:
            problems.append(f"{row['finding']} is filed as {row['issue']}, which is not in team {team}")
            continue
        for fp in marks:
            found = open_matches(team, fp)
            if not found and not is_open:
                continue
            if not found and not row.get("attach_pending"):
                print(
                    f"{row['finding']}: no open issue carries '{reporter.FINGERPRINT_PREFIX}{fp}'; add the line to "
                    f"{row['issue']} unless its finding was moved or fixed",
                    file=sys.stderr,
                )
            elif not found:
                problems.append(
                    f"add the line '{reporter.FINGERPRINT_PREFIX}{fp}' to the description of {row['issue']}"
                )
            elif len(found) > 1 or (row.get("attach_pending") and found != [row["issue"]]):
                problems.append(f"{row['finding']} is filed as {row['issue']} but open as {sorted(found)}: keep its rc-fingerprint line on one")
    if problems:
        raise SystemExit("; ".join(problems) + "; then re-run --apply")


def record(ledger: Path, row: dict, issue: str, confirmed: bool, attach_pending: bool) -> None:
    rows = [r for r in load_ledger(ledger) if r["finding"] != row["finding"]]
    rows.append(
        {
            "finding": row["finding"],
            "members": members_of(row),
            "action": row["action"],
            "issue": issue,
            "priority": row["priority"],
            "confirmed": confirmed,
            "attach_pending": attach_pending,
        }
    )
    tmp = ledger.with_name(f".{ledger.name}.{os.getpid()}.tmp")
    with tmp.open("w") as handle:
        handle.write("".join(json.dumps(r) + "\n" for r in rows))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, ledger)


def attach(out: Path, issue: str, archive: str) -> None:
    final = out / f"{issue}-{Path(archive).name}"
    shutil.copyfile(archive, final)
    linear("issue", "attach", issue, str(final))


def secret_hits(paths: list[Path]) -> list[str]:
    hits = []
    for path in paths:
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as archive:
                for index, name in enumerate(archive.namelist()):
                    if find_secrets(name) or find_secrets(archive.read(name).decode("utf-8", "replace")):
                        hits.append(f"{path.name}:member {index}")
        elif find_secrets(path.read_text()):
            hits.append(path.name)
    return hits


def preflight(out: Path, rows: list[dict], ledger_rows: list[dict]) -> None:
    files = [Path(r["body"]) for r in rows] + [Path(r["zip"]) for r in rows if r["zip"]]
    files += [
        p for r in ledger_rows if r.get("attach_pending") for p in [out / f"{r['finding']}-evidence.zip"] if p.is_file()
    ]
    hits = secret_hits(files) + [r["finding"] for r in rows if r["title"] and find_secrets(r["title"])]
    if hits:
        raise SystemExit(
            f"secret-like content in {hits}; fix the source finding, plain text or evidence; for a pending "
            "attachment also delete its <finding>-evidence.zip in triage/linear/ so it is rebuilt; then re-run"
        )


def apply(args, rows: list[dict]) -> None:
    meta = json.loads(Path(args.meta).read_text())
    out = Path(args.run_dir) / "triage" / "linear"
    ledger = out / "filed.jsonl"
    unresolved = [r["finding"] for r in load_ledger(ledger) if r.get("confirmed") is False]
    if unresolved:
        raise SystemExit(
            f"{unresolved}: a Linear write was started but not confirmed. Check Linear: when the issue or comment "
            'exists, set "issue" to its issue id and "confirmed" to true in filed.jsonl; when it does not, delete '
            "the line. Then re-run."
        )
    preflight(out, rows, load_ledger(ledger))
    unfit = [
        r["issue"]
        for r in load_ledger(ledger)
        if r.get("attach_pending") and target_state(r["issue"]) != (meta["team"], True)
    ]
    if unfit:
        raise SystemExit(
            f"{unfit} wait for evidence but are closed or not in team {meta['team']}; correct the issue in filed.jsonl"
        )
    refuse_unmarked(
        meta["team"], Path(args.run_dir), [r for r in load_ledger(ledger) if r.get("attach_pending")]
    )
    for pending in [r for r in load_ledger(ledger) if r.get("attach_pending")]:
        archive = out / f"{pending['finding']}-evidence.zip"
        if not archive.is_file():
            raise SystemExit(
                f"{pending['finding']}: {pending['issue']} still lacks its evidence zip and {archive.name} is gone; "
                "its findings have no evidence files left to rebuild it from"
            )
        attach(out, pending["issue"], str(archive))
        record(ledger, pending, pending["issue"], confirmed=True, attach_pending=False)
        print(f"{pending['finding']}: attachment completed on {pending['issue']}")
    refuse_unmarked(meta["team"], Path(args.run_dir), load_ledger(ledger))
    refuse_stale_matches(meta["team"], rows)
    refuse_duplicates(meta["team"], rows)
    for row in rows:
        if row["action"] == "create":
            argv = ["issue", "create", "--team", meta["team"], "--no-use-default-template", "-t", row["title"], "--description-file", row["body"]]
            argv += ["-p", row["priority"], "--project", meta["project"], "--cycle", str(meta["cycle"])]
            argv += ["--parent", meta["parent"], "--no-input", "-y"]
            for label in row["labels"]:
                argv += ["-l", label]
            record(ledger, row, "", confirmed=False, attach_pending=bool(row["zip"]))
            created = re.search(r"\b([A-Z]+-\d+)\b", linear(*argv))
            if not created:
                raise SystemExit(f"{row['finding']}: issue create gave no issue id; check Linear before re-running")
            issue = created.group(1)
            record(ledger, row, issue, confirmed=True, attach_pending=bool(row["zip"]))
            if row["zip"]:
                attach(out, issue, row["zip"])
                record(ledger, row, issue, confirmed=True, attach_pending=False)
        else:
            issue = row["target"]
            argv = ["issue", "comment", "add", issue, "--body-file", row["body"]]
            if row["zip"]:
                argv += ["--attach", row["zip"]]
            record(ledger, row, issue, confirmed=False, attach_pending=False)
            linear(*argv)
            record(ledger, row, issue, confirmed=True, attach_pending=False)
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
    parser.add_argument("--priority", action="append", choices=list(PRIORITY), help="only these priorities; repeatable")
    parser.add_argument("--confirmed-only", action="store_true", help="only findings with status confirmed")
    parser.add_argument("--apply", action="store_true", help="file the plan; without it only render and print it")
    args = parser.parse_args()
    lock = (Path(args.run_dir) / "triage" / "linear").resolve()
    lock.mkdir(parents=True, exist_ok=True)
    handle = (lock / ".lock").open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("another linear_issues.py run holds this run's lock") from None
    try:
        rows = plan(args)
    except OSError as error:
        raise SystemExit(
            f"cannot read run files ({type(error).__name__}, errno {error.errno}); check permissions"
        ) from None
    for row in rows:
        title = "<secret-like title withheld>" if row["title"] and find_secrets(row["title"]) else row["title"][:90]
        print(f"{row['finding']:8} {row['action']:7} {row['priority']:7} {row['target'] or '-':9} {title}")
    if args.apply:
        try:
            apply(args, rows)
        except RuntimeError as error:
            raise SystemExit(f"{error}; filed.jsonl records what was done, re-run --apply to continue") from None


if __name__ == "__main__":
    main()
