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

PILLARS = [
    ("p01", "Chat with Agnes", "Ptejte se Agnes", "Chat, Slack", "p01-ask-agnes"),
    ("p02", "Company data and access", "Firemní data a přístup", "Library, data packages", "p02-trusted-data"),
    ("p03", "Metrics and business definitions", "Metriky a byznysové definice", "Definitions", "p03-trusted-numbers"),
    ("p04", "Company knowledge", "Firemní znalosti", "Memory, Collections", "p04-company-knowledge"),
    ("p05", "Agents that work for you", "Agenti, kteří pracují za vás", "Agents", "p05-agents"),
    ("p06", "Publish and collaborate", "Publikujte a spolupracujte", "Artifacts", "p06-artifacts"),
    ("p07", "Data apps", "Datové aplikace", "Apps", "p07-data-apps"),
    ("p08", "Skills and plugins", "Skills a pluginy", "Library, Marketplace, Store", "p08-skills-and-plugins"),
    (
        "p09",
        "Connect your own tools",
        "Připojte své nástroje",
        "MCP connector, CLI, Claude Code, Codex",
        "p09-your-tools",
    ),
    (
        "p10",
        "Governance, privacy and cost",
        "Řízení, soukromí a náklady",
        "Admin, Activity center, Notifications",
        "p10-governance",
    ),
    ("p11", "Agents that can pay", "Agenti, kteří umí platit", "Wallet", "p11-agent-wallet"),
    ("platform", "Across Agnes", "Napříč Agnes", "", "t-technical-deep-dive"),
]
PILLAR_IDS = [p[0] for p in PILLARS]
PAGE_NAMES = {p[4]: (p[1], p[2]) for p in PILLARS if p[0] != "platform"}
PAGE_NAMES["p00-front"] = ("Agnes overview", "Přehled Agnes")
PAGE_NAMES["t-technical-deep-dive"] = ("Technical deep dive", "Technický průvodce")

KINDS = ["new", "improved", "fixed", "changed", "deprecated", "removed"]
KIND_LABELS = {
    "en": {
        "new": "New",
        "improved": "Improved",
        "fixed": "Fixed",
        "changed": "Changed",
        "deprecated": "Deprecated",
        "removed": "Removed",
    },
    "cs": {
        "new": "Nové",
        "improved": "Vylepšeno",
        "fixed": "Opraveno",
        "changed": "Změněno",
        "deprecated": "Ukončuje se",
        "removed": "Odstraněno",
    },
}
STATUSES = {
    "Available": ("Available", "Dostupné"),
    "Admin turns on": ("Admin turns on", "Zapíná admin"),
    "Experimental": ("Experimental", "Experimentální"),
}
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
MONTHS_CS_NOM = [
    "leden",
    "únor",
    "březen",
    "duben",
    "květen",
    "červen",
    "červenec",
    "srpen",
    "září",
    "říjen",
    "listopad",
    "prosinec",
]
MONTHS_CS_GEN = [
    "ledna",
    "února",
    "března",
    "dubna",
    "května",
    "června",
    "července",
    "srpna",
    "září",
    "října",
    "listopadu",
    "prosince",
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
    "title_cs",
    "summary_en",
    "summary_cs",
    "link",
    "source_refs",
    "importance",
]
MAXLEN = {"title_en": 90, "title_cs": 100, "summary_en": 320, "summary_cs": 360}
LINK_RE = re.compile(r"^(p0[0-9]|p1[01])-[a-z0-9-]+(#[a-z-]+)?$|^t-technical-deep-dive(#[a-z0-9-]+)?$")
FEATURE_RE = re.compile(r"^(p0[1-9]|p1[01]|platform)\.[a-z0-9-]+$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FORBIDDEN_IN_TEXT = re.compile(r"\b[0-9a-f]{10,40}\b|\b[A-Z]{2,6}-\d+\b")

T = {
    "en": {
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
        "lang_label": "Language",
        "sample": "Sample data. These updates are invented to preview the page; they do not describe real changes.",
        "noscript": "This page needs JavaScript to filter updates. The full list is in the Markdown version of this page (reader menu → Download Markdown).",
    },
    "cs": {
        "title": "Co je nového v Agnes",
        "eyebrow": "Novinky v produktu",
        "lead": "Vracíte se z dovolené? Vyberte období a podívejte se, co se změnilo.",
        "covers": "Pokrývá",
        "overview": "Přehled produktu",
        "crumb": "Co je nového",
        "footer": "Novinky v Agnes",
        "front": "Přehled",
        "tech": "Technický průvodce",
        "skip": "Přeskočit na novinky",
        "lang_label": "Jazyk",
        "sample": "Ukázková data. Tyto novinky jsou vymyšlené pro náhled stránky a nepopisují skutečné změny.",
        "noscript": "Filtrování novinek potřebuje JavaScript. Úplný seznam najdete v Markdown verzi stránky (nabídka čtečky → Download Markdown).",
    },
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
    if doc["schema_version"] != 1:
        errors.append(f"edition: schema_version must be 1, got {doc['schema_version']!r}")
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
        for lang in ("en", "cs"):
            if bool(e.get(f"requires_{lang}")) != bool(e.get("requires_en")):
                errors.append(f"{where}: requires_en and requires_cs must both be set or both absent")
            if e.get("action_required") and not e.get(f"action_{lang}"):
                errors.append(f"{where}: action_required without action_{lang}")
        for key in (
            "title_en",
            "title_cs",
            "summary_en",
            "summary_cs",
            "requires_en",
            "requires_cs",
            "action_en",
            "action_cs",
        ):
            if e.get(key) and FORBIDDEN_IN_TEXT.search(e[key]):
                errors.append(f"{where}: {key} looks like it holds a commit id or ticket id")
    return errors


def resolve_link(link: str, links: dict) -> dict:
    slug, _, anchor = link.partition("#")
    en, cs = PAGE_NAMES.get(slug, (slug, slug))
    return {"url": links.get(slug, ""), "anchor": anchor, "name_en": en, "name_cs": cs}


def reader_entry(e: dict, links: dict) -> dict:
    out = {
        "date": e["date"],
        "pillar": e["pillar"],
        "kind": e["kind"],
        "status": e["status"],
        "major": e["importance"] == "major",
        "title_en": e["title_en"],
        "title_cs": e["title_cs"],
        "summary_en": e["summary_en"],
        "summary_cs": e["summary_cs"],
        "link": resolve_link(e["link"], links),
    }
    if e.get("audience") == "admin":
        out["admin"] = True
    if e.get("requires_en"):
        out["requires_en"], out["requires_cs"] = e["requires_en"], e["requires_cs"]
    if e.get("action_required"):
        out["action_en"], out["action_cs"] = e["action_en"], e["action_cs"]
    return out


def fmt_date(d: dt.date, lang: str) -> str:
    if lang == "cs":
        return f"{d.day}. {MONTHS_CS_GEN[d.month - 1]} {d.year}"
    return f"{d.day} {MONTHS_EN[d.month - 1][:3]} {d.year}"


def fmt_range(a: dt.date, b: dt.date, lang: str) -> str:
    if lang == "cs":
        left = f"{a.day}. {MONTHS_CS_GEN[a.month - 1]}" + (f" {a.year}" if a.year != b.year else "")
    else:
        left = f"{a.day} {MONTHS_EN[a.month - 1][:3]}" + (f" {a.year}" if a.year != b.year else "")
    return f"{left} – {fmt_date(b, lang)}"


def pillar_meta() -> list[dict]:
    return [{"id": p[0], "en": p[1], "cs": p[2], "ui": p[3]} for p in PILLARS]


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

    def both(key: str, tag: str = "span") -> str:
        return "".join(
            f'<{tag} data-l="{lang}"{" hidden" if lang == "cs" else ""}>{esc(T[lang][key])}</{tag}>'
            for lang in ("en", "cs")
        )

    covers = "".join(
        f'<span data-l="{lang}"{" hidden" if lang == "cs" else ""}>{esc(fmt_range(start, end, lang))}</span>'
        for lang in ("en", "cs")
    )

    def xlink(target: str, key: str, cls: str = "") -> str:
        url = links.get(target)
        if not url:
            return f'<span class="soon {cls}">{both(key)}</span>'
        return f'<a class="{cls}" href="{esc(url)}#lang=en" data-xbase="{esc(url)}">{both(key)}</a>'

    wordmark = (
        f'<a class="wordmark" href="{esc(links[site.FRONT])}#lang=en" data-xbase="{esc(links[site.FRONT])}">Agnes<span class="dot">.</span></a>'
        if links.get(site.FRONT)
        else '<span class="wordmark">Agnes<span class="dot">.</span></span>'
    )
    sample = ""
    if doc.get("sample"):
        sample = f'<div class="sample-band" role="note"><div class="sample-in">{both("sample")}</div></div>'
    noscript = (
        f'<noscript><p class="nw-noscript">{esc(T["en"]["noscript"])}<br>{esc(T["cs"]["noscript"])}</p></noscript>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{esc(T["en"]["title"])} · Agnes</title>
<meta name="description" content="{esc(T["en"]["lead"])}">
<link rel="stylesheet" href="/_static/fonts/fonts.css">
<style>{css}</style>
</head>
<body>
<div class="page" id="top">
<a class="skip" href="#results">{both("skip")}</a>
<div class="topbar"><div class="topbar-in">
<nav class="crumbs" aria-label="Breadcrumb">{wordmark}<span class="sep" aria-hidden="true">›</span><span class="crumb-page">{both("crumb")}</span></nav>
<div class="lang-switch" role="group" aria-label="{esc(T["en"]["lang_label"])} / {esc(T["cs"]["lang_label"])}">
<button type="button" data-set-lang="en" aria-pressed="true" title="English">EN</button><button type="button" data-set-lang="cs" aria-pressed="false" title="Čeština">CZ</button>
</div></div></div>
{sample}
<header class="hero nw-hero"><div class="hero-in">
<p class="eyebrow nw-eyebrow">{both("eyebrow")}</p>
<h1 tabindex="-1">{both("title")}</h1>
<p class="lead">{both("lead")}</p>
<div class="hero-meta"><span class="where"><span class="where-k">{both("covers")}</span><span class="where-v">{covers}</span></span>
{xlink(site.FRONT, "overview", "nw-front")}</div>
</div></header>
<main class="nw" id="nw-app" aria-busy="true">{noscript}</main>
<footer class="foot"><div class="foot-in"><p>{both("footer")} · <span data-l="en">reviewed through {esc(fmt_date(end, "en"))}</span><span data-l="cs" hidden>zkontrolováno k {esc(fmt_date(end, "cs"))}</span></p>
<p class="foot-links">{xlink(site.FRONT, "front")}<span aria-hidden="true">·</span>{xlink(site.TECH, "tech")}</p></div></footer>
</div>
<script>window.__NEWS__ = {json_for_script(data)};</script>
<script>{js}</script>
</body>
</html>
"""


def md_link(e: dict, lang: str) -> str:
    link = e["link"]
    label = "Read more" if lang == "en" else "Více"
    name = link[f"name_{lang}"]
    if not link["url"]:
        return f"{label}: {name}"
    frag = (link["anchor"] + "&" if link["anchor"] else "") + f"lang={lang}"
    return f"[{label}: {name}]({link['url']}#{frag})"


def build_md_lang(doc: dict, entries: list[dict], lang: str) -> str:
    t = T[lang]
    pillars = {p["id"]: p[lang] for p in pillar_meta()}
    start = dt.date.fromisoformat(doc["coverage_start"])
    end = dt.date.fromisoformat(doc["reviewed_through_date"])
    lines = [f"# {t['title']}", "", t["lead"], "", f"**{t['covers']}:** {fmt_range(start, end, lang)}", ""]
    if doc.get("sample"):
        lines += [f"> {t['sample']}", ""]
    by_month: dict[tuple[int, int], list[dict]] = {}
    for e in sorted(entries, key=lambda x: x["date"], reverse=True):
        d = dt.date.fromisoformat(e["date"])
        by_month.setdefault((d.year, d.month), []).append(e)
    req_label = "Requires" if lang == "en" else "Předpoklady"
    act_label = "Action needed" if lang == "en" else "Je potřeba udělat"
    hl_label = "Highlight" if lang == "en" else "Hlavní novinka"
    status_label = "Status" if lang == "en" else "Stav"
    adm_label = "For admins" if lang == "en" else "Pro administrátory"
    for (y, m), items in by_month.items():
        month = MONTHS_EN[m - 1] if lang == "en" else MONTHS_CS_NOM[m - 1].capitalize()
        lines += [f"## {month} {y}", ""]
        for e in items:
            d = dt.date.fromisoformat(e["date"])
            status = STATUSES[e["status"]][0 if lang == "en" else 1]
            lines += [
                f"### {e[f'title_{lang}']}",
                "",
                ("**" + hl_label + "** · " if e["major"] else "")
                + f"**{KIND_LABELS[lang][e['kind']]}** · {fmt_date(d, lang)} · {pillars[e['pillar']]} · {status_label}: {status}"
                + (f" · {adm_label}" if e.get("admin") else ""),
                "",
                e[f"summary_{lang}"],
                "",
            ]
            if e.get(f"requires_{lang}"):
                lines += [f"**{req_label}:** {e[f'requires_{lang}']}", ""]
            if e.get(f"action_{lang}"):
                lines += [f"> **{act_label}:** {e[f'action_{lang}']}", ""]
            lines += [md_link(e, lang), ""]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the What's new in Agnes page from a news edition.")
    ap.add_argument("--input", default=str(NEWS / "news.json"))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    src = Path(args.input)
    if not src.exists():
        sys.exit(f"input not found: {src} (pass --input news/sample.json until news.json exists)")
    doc = json.loads(src.read_text(encoding="utf-8"))
    errors = validate(doc)
    if errors:
        print(f"{len(errors)} validation error(s) in {src}:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        sys.exit(1)
    links = site.load_links()
    entries = [reader_entry(e, links) for e in sorted(doc["entries"], key=lambda x: x["date"], reverse=True)]
    missing = sorted({e["link"]["name_en"] for e in entries if not e["link"]["url"]})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    html_text = build_html(doc, entries, links)
    md_text = build_md_lang(doc, entries, "en") + "\n---\n\n" + build_md_lang(doc, entries, "cs")
    (out / "whats-new.html").write_text(html_text, encoding="utf-8")
    (out / "whats-new.md").write_text(md_text, encoding="utf-8")
    print(f"{len(entries)} entries, coverage {doc['coverage_start']}..{doc['reviewed_through_date']}")
    print(f"html {len(html_text.encode()) / 1024:.1f}K -> {out / 'whats-new.html'}")
    print(f"md   {len(md_text.encode()) / 1024:.1f}K -> {out / 'whats-new.md'}")
    if missing:
        print(f"links without a published page (rendered as plain text): {', '.join(missing)}")


if __name__ == "__main__":
    main()
