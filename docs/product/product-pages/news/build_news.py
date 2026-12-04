from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

NEWS = Path(__file__).resolve().parent
SITE = NEWS.parent / "site"
sys.path.insert(0, str(SITE))

import build as site

ASSETS = NEWS / "assets"
OUT = NEWS / "out"
NEWS_JSON = site.FEATURES / "news.json"
PROVENANCE = NEWS / "provenance.json"

PILLARS = [
    ("p01", "Chat with Agnes", "Chat, Slack", "ask-agnes"),
    ("p02", "Company data and access", "Library, data packages", "company-data"),
    ("p03", "Metrics and business definitions", "Definitions", "metrics"),
    ("p04", "Company knowledge", "Memory, Collections", "company-knowledge"),
    ("p05", "Agents that work for you", "Agents", "agents"),
    ("p06", "Publish and collaborate", "Artifacts", "artifacts"),
    ("p07", "Data apps", "Apps", "data-apps"),
    ("p08", "Skills and plugins", "Library, Marketplace, Store", "skills-and-plugins"),
    ("p09", "Connect your own tools", "MCP connector, CLI, Claude Code, Codex", "your-tools"),
    ("p10", "Governance, privacy and cost", "Admin, Activity center, Notifications", "governance"),
    ("p11", "Agents that can pay", "Wallet", "agent-wallet"),
    ("platform", "Across Agnes", "", "technical"),
]
PILLAR_IDS = [p[0] for p in PILLARS]
PAGE_NAMES = {p[3]: p[1] for p in PILLARS if p[0] != "platform"}
PAGE_NAMES["overview"] = "Agnes overview"
PAGE_NAMES["technical"] = "Technical deep dive"

KINDS = ["new", "improved", "fixed", "changed", "deprecated", "removed"]
KIND_LABELS = {
    "new": "New",
    "improved": "Improved",
    "fixed": "Fixed",
    "changed": "Changed",
    "deprecated": "Deprecated",
    "removed": "Removed",
}
STATUSES = ("Available", "Admin turns on", "Experimental")
AUDIENCES = ("everyone", "admin")
STATUS_CLS = {"Available": "avail", "Admin turns on": "admin", "Experimental": "exp"}

MONTHS_EN = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
REQUIRED = [
    "id",
    "feature_key",
    "date",
    "date_basis",
    "pillar",
    "kind",
    "status",
    "title_en",
    "summary_en",
    "link",
    "importance",
]
MAXLEN = {"title_en": 90, "summary_en": 320}
LINK_RE = re.compile(
    r"^/features(/(ask-agnes|company-data|metrics|company-knowledge|agents|artifacts|data-apps|skills-and-plugins|your-tools|governance|agent-wallet|technical))?(#[a-z0-9-]+)?$"
)
FEATURE_RE = re.compile(r"^(p0[1-9]|p1[01]|platform)\.[a-z0-9-]+$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FORBIDDEN_IN_TEXT = re.compile(r"\b[0-9a-f]{10,40}\b|\b[A-Z]{2,6}-\d+\b")

T = {
    "title": "What's new in Agnes",
    "eyebrow": "Product updates",
    "lead": "Back from holiday? Pick a period and see what changed.",
    "covers": "Covers",
    "overview": "Product overview",
    "crumb": "What's new",
    "footer": "Agnes product updates",
    "front": "Overview",
    "tech": "Technical deep dive",
    "skip": "Skip to updates",
    "sample": "Sample data. These updates are invented to preview the page; they do not describe real changes.",
    "noscript": "This page needs JavaScript to filter updates. The full list is in the Markdown version of this page (reader menu → Download Markdown).",
}


def parse_date(s: str, where: str, errors: list[str]) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        errors.append(f"{where}: not a YYYY-MM-DD date: {s!r}")
        return None


def validate(doc: dict) -> list[str]:
    errors: list[str] = []
    for key in [
        "schema_version",
        "coverage_start",
        "reviewed_through_date",
        "reviewed_through_commit",
        "generated_at",
        "entries",
    ]:
        if key not in doc:
            errors.append(f"edition: missing {key}")
    if errors:
        return errors
    if doc["schema_version"] != 2:
        errors.append(f"edition: schema_version must be 2, got {doc['schema_version']!r}")
    start = parse_date(doc["coverage_start"], "coverage_start", errors)
    end = parse_date(doc["reviewed_through_date"], "reviewed_through_date", errors)
    if start and end and start > end:
        errors.append("edition: coverage_start is after reviewed_through_date")
    seen: set[str] = set()
    for i, e in enumerate(doc["entries"]):
        where = f"entries[{i}] {e.get('id', '?')}"
        for key in REQUIRED:
            if key not in e or e[key] in ("", None, []):
                errors.append(f"{where}: missing {key}")
        if any(k not in e for k in REQUIRED):
            continue
        if not ID_RE.match(e["id"]):
            errors.append(f"{where}: bad id")
        if e["id"] in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(e["id"])
        if not FEATURE_RE.match(e["feature_key"]):
            errors.append(f"{where}: bad feature_key {e['feature_key']!r}")
        d = parse_date(e["date"], where, errors)
        if d and start and end and not (start <= d <= end):
            errors.append(
                f"{where}: date {e['date']} outside coverage {doc['coverage_start']}..{doc['reviewed_through_date']}"
            )
        if e["date_basis"] not in ("release_date", "main_merge"):
            errors.append(f"{where}: bad date_basis")
        if e["pillar"] not in PILLAR_IDS:
            errors.append(f"{where}: bad pillar {e['pillar']!r}")
        if e["kind"] not in KINDS:
            errors.append(f"{where}: bad kind {e['kind']!r}")
        if e["importance"] not in ("major", "normal"):
            errors.append(f"{where}: bad importance {e['importance']!r}")
        if e.get("audience", "everyone") not in AUDIENCES:
            errors.append(f"{where}: bad audience {e.get('audience')!r}")
        if e["status"] not in STATUSES:
            errors.append(f"{where}: bad status {e['status']!r}")
        for key, limit in MAXLEN.items():
            if len(e[key]) > limit:
                errors.append(f"{where}: {key} longer than {limit}")
        if not LINK_RE.match(e["link"]):
            errors.append(f"{where}: bad link {e['link']!r}")
        if e.get("action_required") and not e.get("action_en"):
            errors.append(f"{where}: action_required without action_en")
        for key in ("title_en", "summary_en", "requires_en", "action_en"):
            if e.get(key) and FORBIDDEN_IN_TEXT.search(e[key]):
                errors.append(f"{where}: {key} looks like it holds a commit id or ticket id")
    return errors


def validate_provenance(doc: dict, prov: dict) -> list[str]:
    errors: list[str] = []
    refs = prov.get("entries", {})
    ids = {e["id"] for e in doc["entries"]}
    for missing in sorted(ids - set(refs)):
        errors.append(f"provenance: no source_refs for entry {missing}")
    for extra in sorted(set(refs) - ids):
        errors.append(f"provenance: source_refs for unknown entry {extra}")
    for entry_id, items in refs.items():
        if not items:
            errors.append(f"provenance: {entry_id} has no source_refs")
        for item in items:
            if not item.get("file") or not item.get("ref"):
                errors.append(f"provenance: {entry_id} has a source_ref without file or ref")
    return errors


def resolve_link(link: str, links: dict) -> dict:
    path, _, anchor = link.partition("#")
    app_slug = path.removeprefix("/features").removeprefix("/") or "overview"
    artifact_slug = {v: k for k, v in site.APP_SLUGS.items()}[app_slug]
    return {"url": links.get(artifact_slug, ""), "anchor": anchor, "name": PAGE_NAMES.get(app_slug, app_slug)}


def reader_entry(e: dict, links: dict) -> dict:
    out = {
        "date": e["date"],
        "pillar": e["pillar"],
        "kind": e["kind"],
        "status": e["status"],
        "major": e["importance"] == "major",
        "title": e["title_en"],
        "summary": e["summary_en"],
        "link": resolve_link(e["link"], links),
    }
    if e.get("audience") == "admin":
        out["admin"] = True
    if e.get("requires_en"):
        out["requires"] = e["requires_en"]
    if e.get("action_required"):
        out["action"] = e["action_en"]
    return out


def fmt_date(d: dt.date) -> str:
    return f"{d.day} {MONTHS_EN[d.month - 1][:3]} {d.year}"


def fmt_range(a: dt.date, b: dt.date) -> str:
    left = f"{a.day} {MONTHS_EN[a.month - 1][:3]}" + (f" {a.year}" if a.year != b.year else "")
    return f"{left} – {fmt_date(b)}"


def pillar_meta() -> list[dict]:
    return [{"id": p[0], "name": p[1], "ui": p[2]} for p in PILLARS]


def json_for_script(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def build_html(doc: dict, entries: list[dict], links: dict) -> str:
    esc = site.esc
    css = (
        (site.ASSETS / "page.css").read_text(encoding="utf-8")
        + "\n"
        + (ASSETS / "news.css").read_text(encoding="utf-8")
    )
    js = (ASSETS / "news.js").read_text(encoding="utf-8")
    start = dt.date.fromisoformat(doc["coverage_start"])
    end = dt.date.fromisoformat(doc["reviewed_through_date"])
    data = {
        "coverage_start": doc["coverage_start"],
        "reviewed_through_date": doc["reviewed_through_date"],
        "pillars": pillar_meta(),
        "entries": entries,
        "front_url": links.get(site.FRONT, ""),
        "tech_url": links.get(site.TECH, ""),
    }

    def label(key: str) -> str:
        return esc(T[key])

    covers = esc(fmt_range(start, end))

    def xlink(target: str, key: str, cls: str = "") -> str:
        url = links.get(target)
        if not url:
            return f'<span class="soon {cls}">{label(key)}</span>'
        return f'<a class="{cls}" href="{esc(url)}">{label(key)}</a>'

    wordmark = (
        f'<a class="wordmark" href="{esc(links[site.FRONT])}">Agnes<span class="dot">.</span></a>'
        if links.get(site.FRONT)
        else '<span class="wordmark">Agnes<span class="dot">.</span></span>'
    )
    sample = ""
    if doc.get("sample"):
        sample = f'<div class="sample-band" role="note"><div class="sample-in">{label("sample")}</div></div>'
    noscript = f'<noscript><p class="nw-noscript">{esc(T["noscript"])}</p></noscript>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{esc(T["title"])} · Agnes</title>
<meta name="description" content="{esc(T["lead"])}">
<link rel="stylesheet" href="/_static/fonts/fonts.css">
<style>{css}</style>
</head>
<body>
<div class="page" id="top">
<a class="skip" href="#results">{label("skip")}</a>
<div class="topbar"><div class="topbar-in">
<nav class="crumbs" aria-label="Breadcrumb">{wordmark}<span class="sep" aria-hidden="true">›</span><span class="crumb-page">{label("crumb")}</span></nav>
</div></div>
{sample}
<header class="hero nw-hero"><div class="hero-in">
<p class="eyebrow nw-eyebrow">{label("eyebrow")}</p>
<h1 tabindex="-1">{label("title")}</h1>
<p class="lead">{label("lead")}</p>
<div class="hero-meta"><span class="where"><span class="where-k">{label("covers")}</span><span class="where-v">{covers}</span></span>
{xlink(site.FRONT, "overview", "nw-front")}</div>
</div></header>
<main class="nw" id="nw-app" aria-busy="true">{noscript}</main>
<footer class="foot"><div class="foot-in"><p>{label("footer")} · reviewed through {esc(fmt_date(end))}</p>
<p class="foot-links">{xlink(site.FRONT, "front")}<span aria-hidden="true">·</span>{xlink(site.TECH, "tech")}</p></div></footer>
</div>
<script>window.__NEWS__ = {json_for_script(data)};</script>
<script>{js}</script>
</body>
</html>
"""


def md_link(e: dict) -> str:
    link = e["link"]
    label = f"Read more: {link['name']}"
    if not link["url"]:
        return label
    frag = f"#{link['anchor']}" if link["anchor"] else ""
    return f"[{label}]({link['url']}{frag})"


def build_md(doc: dict, entries: list[dict]) -> str:
    pillars = {p["id"]: p["name"] for p in pillar_meta()}
    start = dt.date.fromisoformat(doc["coverage_start"])
    end = dt.date.fromisoformat(doc["reviewed_through_date"])
    lines = [f"# {T['title']}", "", T["lead"], "", f"**{T['covers']}:** {fmt_range(start, end)}", ""]
    if doc.get("sample"):
        lines += [f"> {T['sample']}", ""]
    by_month: dict[tuple[int, int], list[dict]] = {}
    for e in sorted(entries, key=lambda x: x["date"], reverse=True):
        d = dt.date.fromisoformat(e["date"])
        by_month.setdefault((d.year, d.month), []).append(e)
    for (y, m), items in by_month.items():
        lines += [f"## {MONTHS_EN[m - 1]} {y}", ""]
        for e in items:
            d = dt.date.fromisoformat(e["date"])
            lines += [
                f"### {e['title']}",
                "",
                ("**Highlight** · " if e["major"] else "")
                + f"**{KIND_LABELS[e['kind']]}** · {fmt_date(d)} · {pillars[e['pillar']]} · Status: {e['status']}"
                + (" · For admins" if e.get("admin") else ""),
                "",
                e["summary"],
                "",
            ]
            if e.get("requires"):
                lines += [f"**Requires:** {e['requires']}", ""]
            if e.get("action"):
                lines += [f"> **Action needed:** {e['action']}", ""]
            lines += [md_link(e), ""]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the What's new in Agnes page from a news edition.")
    ap.add_argument("--input", default=str(NEWS_JSON))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    src = Path(args.input)
    if not src.exists():
        sys.exit(f"input not found: {src} (pass --input news/sample.json to preview)")
    doc = json.loads(src.read_text(encoding="utf-8").replace("{{ brand }}", "Agnes"))
    errors = validate(doc)
    if src.resolve() == NEWS_JSON.resolve():
        errors += validate_provenance(doc, json.loads(PROVENANCE.read_text(encoding="utf-8")))
    if errors:
        print(f"{len(errors)} validation error(s) in {src}:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)
    links = site.load_links()
    entries = [reader_entry(e, links) for e in sorted(doc["entries"], key=lambda x: x["date"], reverse=True)]
    missing = sorted({e["link"]["name"] for e in entries if not e["link"]["url"]})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    html_text = build_html(doc, entries, links)
    md_text = build_md(doc, entries)
    (out / "whats-new.html").write_text(html_text, encoding="utf-8")
    (out / "whats-new.md").write_text(md_text, encoding="utf-8")
    print(f"{len(entries)} entries, coverage {doc['coverage_start']}..{doc['reviewed_through_date']}")
    print(f"html {len(html_text.encode()) / 1024:.1f}K -> {out / 'whats-new.html'}")
    print(f"md   {len(md_text.encode()) / 1024:.1f}K -> {out / 'whats-new.md'}")
    if missing:
        print(f"links without a published page (rendered as plain text): {', '.join(missing)}")


if __name__ == "__main__":
    main()
