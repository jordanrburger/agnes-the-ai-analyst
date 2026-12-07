import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).resolve().parent / "manifest.json"
STATE_FILE = ".generated-from"
BASE_REF = "HEAD"


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True).stdout


def read_state(spec: Path) -> dict:
    path = spec / STATE_FILE
    if not path.exists():
        sys.exit(f"{path} is missing; run 'stamp' after the first full generation")
    return json.loads(path.read_text())


def stamp(spec: Path, commit: str) -> None:
    sha = git("rev-parse", commit).strip()
    state = {"commit": sha, "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (spec / STATE_FILE).write_text(json.dumps(state, indent=2) + "\n")
    print(f"stamped {sha}")


def matches(changed: str, source: str) -> bool:
    if source.endswith("/"):
        return changed.startswith(source)
    return changed == source


def report(spec: Path, as_json: bool) -> None:
    state = read_state(spec)
    since = state["commit"]
    rng = f"{since}..{BASE_REF}"
    changed = [line for line in git("diff", "--name-only", rng).splitlines() if line]
    manifest = json.loads(MANIFEST.read_text())

    pages = {}
    for page, sources in sorted(manifest.items()):
        hits = sorted({c for c in changed for s in sources if matches(c, s)})
        if hits:
            pages[page] = hits

    fragments = []
    seen = set()
    log = git("log", "--diff-filter=A", "--format=%x00%H", "--name-only", rng, "--", "changelog.d/")
    for block in log.split("\x00")[1:]:
        lines = [line for line in block.splitlines() if line]
        commit, names = lines[0], lines[1:]
        for name in names:
            if name.endswith("README.md") or name in seen:
                continue
            seen.add(name)
            text = git("show", f"{commit}:{name}").strip()
            fragments.append({"file": name, "text": text})
    fragments.sort(key=lambda f: f["file"])

    prs = []
    for line in git("log", "--merges", "--first-parent", "--format=%s%x1f%b%x1e", rng).split("\x1e"):
        subject, _, body = line.strip().partition("\x1f")
        if subject.startswith("Merge pull request #"):
            number = subject.split()[3].lstrip("#")
            prs.append({"pr": int(number), "title": body.strip().splitlines()[0] if body.strip() else ""})

    result = {
        "generated_from": since,
        "generated_at": state["generated_at"],
        "head": git("rev-parse", BASE_REF).strip(),
        "merged_prs": prs,
        "changelog_fragments": fragments,
        "pages_with_changed_sources": pages,
    }
    if as_json:
        print(json.dumps(result, indent=2))
        return

    print(f"# Public spec drift since {state['generated_at']} ({since[:10]})\n")
    print(
        f"Merged PRs: {len(prs)}. New changelog fragments: {len(fragments)}. "
        f"Pages whose sources changed: {len(pages)}.\n"
    )
    print("## Pages whose sources changed\n")
    for page, hits in pages.items():
        print(f"- {page}: " + ", ".join(hits[:8]) + (" ..." if len(hits) > 8 else ""))
    print("\n## Merged pull requests\n")
    for pr in prs:
        print(f"- #{pr['pr']} {pr['title']}")
    print("\n## User-visible changes (changelog fragments)\n")
    for frag in fragments:
        print(f"### {frag['file']}\n\n{frag['text']}\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["report", "stamp"])
    parser.add_argument("spec", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--commit", default=BASE_REF)
    args = parser.parse_args()
    if args.command == "stamp":
        stamp(args.spec, args.commit)
    else:
        report(args.spec, args.json)


if __name__ == "__main__":
    main()
