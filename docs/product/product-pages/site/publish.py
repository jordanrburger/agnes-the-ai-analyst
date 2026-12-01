from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import shlex
import subprocess
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
NEWS = ROOT / "news"
PUBLISHED = SITE / "published.json"
PAGES_META = SITE / "pages.json"
STATE = SITE / "publish-state.json"
NEWS_SLUG = "whats-new"


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def outputs(slug: str) -> tuple[Path, Path]:
    out = NEWS / "out" if slug == NEWS_SLUG else SITE / "out"
    return out / f"{slug}.html", out / f"{slug}.md"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def meta_hash(meta: list) -> str:
    return hashlib.sha256(json.dumps(meta, ensure_ascii=False).encode("utf-8")).hexdigest()


def artifact_url(entry) -> str | None:
    if isinstance(entry, str):
        return entry or None
    if isinstance(entry, dict):
        return entry.get("url") or None
    return None


def run_build() -> None:
    for script in (SITE / "build.py", NEWS / "build_news.py"):
        print(f"build: {script.relative_to(ROOT)}", flush=True)
        res = subprocess.run([sys.executable, str(script)], cwd=str(ROOT), check=False)
        if res.returncode != 0:
            sys.exit(f"build failed: {script.relative_to(ROOT)} (exit {res.returncode})")


def agnes(cmd: list[str], args: list[str]) -> dict:
    full = cmd + args
    res = subprocess.run(full, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(
            f"`{shlex.join(full)}` failed (exit {res.returncode}): "
            f"{' '.join(part for part in (res.stderr.strip(), res.stdout.strip()) if part)}"
        )
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"`{shlex.join(full)}` did not return JSON: {res.stdout[:200]!r}") from exc


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Publish the product pages and the What's new page as new versions of their EXISTING artifacts."
    )
    ap.add_argument("--apply", action="store_true", help="Publish. Without it the run is a dry run.")
    ap.add_argument("--only", action="append", default=[], metavar="SLUG", help="Limit to this slug (repeatable).")
    ap.add_argument("--skip-build", action="store_true", help="Publish the files already in site/out and news/out.")
    ap.add_argument("--force", action="store_true", help="Publish even when the content is unchanged.")
    ap.add_argument(
        "--accept-remote-head",
        action="store_true",
        help="Publish over a head version that someone else created after our last publish.",
    )
    ap.add_argument("--note", default=None, help="Version note, e.g. 'Weekly edition through <commit>'.")
    ap.add_argument("--agnes", default="agnes", help="Command that runs the Agnes CLI (default: agnes).")
    args = ap.parse_args()

    published = load_json(PUBLISHED, {})
    pages_meta = load_json(PAGES_META, {})
    state = load_json(STATE, {})
    cmd = shlex.split(args.agnes)

    slugs = [s for s in pages_meta if s in published or s == NEWS_SLUG]
    unknown = [s for s in args.only if s not in pages_meta]
    if unknown:
        sys.exit(f"unknown slug(s): {', '.join(unknown)}; known: {', '.join(pages_meta)}")
    if args.only:
        slugs = [s for s in slugs if s in args.only]

    if not args.skip_build:
        run_build()

    mode = "APPLY" if args.apply else "DRY RUN (pass --apply to publish)"
    print(f"\n{mode}")
    counts = {"published": 0, "would publish": 0, "unchanged": 0, "skipped": 0, "failed": 0}

    for slug in slugs:
        url = artifact_url(published.get(slug))
        if not url:
            print(f"  {slug:24} skipped: no artifact URL in site/published.json")
            counts["skipped"] += 1
            continue
        html_path, md_path = outputs(slug)
        if not html_path.exists():
            print(f"  {slug:24} failed: {html_path.relative_to(ROOT)} not built")
            counts["failed"] += 1
            continue
        title, summary, keywords = pages_meta[slug]
        html_hash = sha256(html_path)
        md_hash = sha256(md_path) if md_path.exists() else None
        m_hash = meta_hash(pages_meta[slug])
        last = state.get(slug, {})

        try:
            row = agnes(cmd, ["artifact", "show", url, "--json"])
        except RuntimeError as exc:
            print(f"  {slug:24} failed: {exc}")
            counts["failed"] += 1
            continue
        head = row.get("head_version")
        if not isinstance(head, int):
            print(f"  {slug:24} failed: no head_version in `agnes artifact show` output")
            counts["failed"] += 1
            continue
        if row.get("head_mode") == "pinned":
            print(
                f"  {slug:24} skipped: the link is pinned to v{head}, so a new version would not reach readers. "
                f"Serve the latest again with `agnes artifact head {url} latest`, then rerun."
            )
            counts["skipped"] += 1
            continue
        if last.get("version") and head != last["version"] and not args.accept_remote_head:
            print(
                f"  {slug:24} skipped: head is v{head} but we last published v{last['version']}; "
                "someone else published since. Review it, then rerun with --accept-remote-head."
            )
            counts["skipped"] += 1
            continue
        unchanged = (
            last.get("html_sha256") == html_hash
            and last.get("md_sha256") == md_hash
            and last.get("meta_sha256") == m_hash
        )
        if unchanged and not args.force:
            print(f"  {slug:24} unchanged since v{last.get('version')}")
            counts["unchanged"] += 1
            continue

        if not args.apply:
            print(f"  {slug:24} would publish over v{head} ({html_path.stat().st_size / 1024:.0f}K)")
            counts["would publish"] += 1
            continue

        update = [
            "artifact",
            "update",
            url,
            "--html",
            str(html_path),
            "--base-version",
            str(head),
            "--require-head",
            "--title",
            title,
            "--summary",
            summary,
            "--keywords",
            keywords,
            "--json",
        ]
        if md_path.exists():
            update[5:5] = ["--markdown-source", str(md_path)]
        if args.note:
            update[-1:-1] = ["--note", args.note]
        try:
            res = agnes(cmd, update)
        except RuntimeError as exc:
            print(f"  {slug:24} failed: {exc}")
            counts["failed"] += 1
            continue
        version = res.get("number")
        try:
            served = agnes(cmd, ["artifact", "show", url, "--json"]).get("head_version")
        except RuntimeError as exc:
            served = None
            print(f"  {slug:24} warning: published v{version} but could not confirm the served head: {exc}")
        record = {
            "url": url,
            "version": version,
            "base_version": head,
            "state": res.get("state"),
            "published_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if served == version:
            record.update({"html_sha256": html_hash, "md_sha256": md_hash, "meta_sha256": m_hash})
        state[slug] = record
        save_state(state)
        if served != version:
            print(f"  {slug:24} failed: published v{version} but readers are served v{served}; check the head pin")
            counts["failed"] += 1
            continue
        print(f"  {slug:24} published v{version} over v{head} ({res.get('state')})")
        counts["published"] += 1

    print("\n" + ", ".join(f"{k}: {v}" for k, v in counts.items() if v))
    if counts["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
