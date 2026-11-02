#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import importlib.util
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[4]
SOURCE_ORDER = ["baseline", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "W2A", "W2B", "W2C"]
CHARTERS = {
    "baseline": ("Základní smoke testy", "Deterministic baseline"),
    "C1": ("Průchod všech stránek a API", "Route and page sweep"),
    "C2": ("Přístupová práva napříč rozhraními", "RBAC across surfaces"),
    "C3": ("Přihlášení a tokeny", "Auth and tokens"),
    "C4": ("Chat a agenti", "Chat and agents"),
    "C5": ("Souběh podle formálních modelů", "Concurrency (formal models)"),
    "C6": ("Dotazy, katalog, CLI", "Query, catalog, CLI"),
    "C7": ("Administrace a feature flagy", "Admin, flags, observability"),
    "C8": ("Ostatní oblasti", "Medium-risk breadth"),
    "W2A": ("Hraniční hodnoty a rozhodovací tabulky", "Boundary values, decision tables"),
    "W2B": ("Přístupnost, prohlížeče, použitelnost", "Accessibility, compatibility, usability"),
    "W2C": ("Výkon a zátěž", "Performance and load"),
}
THEMES = [
    ("feature-flags", "Funkce, které se neřídí svým flagem", "Features that ignore their flag"),
    ("security", "Bezpečnost", "Security"),
    ("chat", "Chat", "Chat"),
    ("data-access", "Přístup k datům", "Data access"),
    ("accounts-tokens", "Účty a tokeny", "Accounts and tokens"),
    ("admin-config", "Administrace a nastavení", "Admin and settings"),
    ("cli-mcp", "CLI a MCP", "CLI and MCP"),
    ("ui-accessibility", "Rozhraní a přístupnost", "Interface and accessibility"),
    ("performance", "Výkon", "Performance"),
    ("test-tooling", "Testovací nástroje a konfigurace instance", "Test tooling and instance setup"),
]
DEFAULT_THEME = "test-tooling"
SEV = {
    "blocker": ("Blokuje release", "Blocks the release"),
    "major": ("Vážné", "Serious"),
    "minor": ("Drobné", "Minor"),
}
REG = {
    "yes": ("Regrese proti předchozí verzi", "Regression against the previous release"),
    "no": ("Existuje už v předchozí verzi", "Already in the previous release"),
    "new-feature-defect": ("Chyba v nové funkci", "Defect in a new feature"),
    "unknown": ("Neporovnáno s předchozí verzí", "Not compared with the previous release"),
}
SEV_ORDER = {"blocker": 0, "major": 1, "minor": 2}
CLOSED_STATUSES = ("resolved", "not-a-bug", "duplicate")


class ReportInputError(Exception):
    pass


def load_scanner() -> ModuleType:
    path = REPO_ROOT / "scripts" / "rc" / "scan_secrets.py"
    spec = importlib.util.spec_from_file_location("rc_scan_secrets", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise ReportInputError(f"secret scanner not found at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STATUS_RE = re.compile(r"\b(pass|fail|blocked|n/a)\b", re.IGNORECASE)


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def e(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    return html.escape(str(v))


def bi(cs: str, en: str, tag: str = "span", cls: str = "") -> str:
    c = " class=" + html.escape(cls, quote=True).join('""') if cls else ""
    return f'<{tag}{c} data-l="cs">{cs}</{tag}><{tag}{c} data-l="en">{en}</{tag}>'


def checklist_counts(path: Path) -> dict[str, int] | None:
    if not path.exists():
        return None
    counts = {"pass": 0, "fail": 0, "blocked": 0, "n/a": 0}
    for line in path.read_text().splitlines():
        if not line.lstrip().startswith(("-", "|", "*")) and not re.match(r"^\s*\d+[.)]", line):
            continue
        m = STATUS_RE.search(line)
        if m:
            counts[m.group(1).lower()] += 1
    return counts


BASELINE_CLASSES = {"reproduces": "no", "does-not-reproduce": "yes"}


def severity_of(f: dict) -> str:
    sev = str(f.get("severity") or "").lower()
    return sev if sev in SEV else "minor"


def classify_regression(f: dict, plain: dict) -> str:
    if plain.get("regression") in REG:
        return plain["regression"]
    baseline = str(f.get("baseline_result") or "").strip().lower()
    if baseline in BASELINE_CLASSES:
        return BASELINE_CLASSES[baseline]
    r = str(f.get("regression_of") or "").lower()
    if r.startswith("regression"):
        return "yes"
    if "pre-existing" in r or "identical" in r:
        return "no"
    if "new in" in r:
        return "new-feature-defect"
    return "unknown"


def discover_sources(run_dir: Path) -> list[str]:
    known = [s for s in SOURCE_ORDER if (run_dir / s).is_dir()]
    extra = sorted(
        p.name
        for p in run_dir.iterdir()
        if p.is_dir()
        and p.name not in SOURCE_ORDER
        and ((p / "findings.jsonl").is_file() or (p / "checklist.md").is_file())
    )
    return known + extra


def load_json(path: Path, *, required: bool) -> dict:
    if not path.is_file():
        if required:
            raise ReportInputError(f"missing {path}")
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReportInputError(f"{path}: invalid JSON ({exc.msg} at line {exc.lineno})") from exc
    if not isinstance(data, dict):
        raise ReportInputError(f"{path}: expected a JSON object")
    return data


def build_document(run_dir: Path, title: str, build_label: str) -> tuple[str, dict[str, int], list[str]]:
    triage = run_dir / "triage"
    overrides = {r["id"]: r for r in load_jsonl(triage / "lead.jsonl") if "id" in r}
    plain_all = load_json(triage / "plain" / "findings_plain.json", required=False)
    verdict = load_json(triage / "verdict_i18n.json", required=True)
    if not all(lang in verdict.get("headline", {}) and lang in verdict.get("reasons", {}) for lang in ("cs", "en")):
        raise ReportInputError(f"{triage / 'verdict_i18n.json'}: needs headline.cs/en and reasons.cs/en")
    sources = discover_sources(run_dir)

    findings, seen = [], set()
    for src in sources:
        for f in load_jsonl(run_dir / src / "findings.jsonl"):
            fid = f.get("id")
            if not fid or fid in seen:
                continue
            seen.add(fid)
            f.setdefault("charter", src)
            f.update({k: v for k, v in overrides.get(fid, {}).items() if k != "id"})
            findings.append(f)

    live = [f for f in findings if f.get("status") not in CLOSED_STATUSES]
    closed = [f for f in findings if f not in live]
    ledger = load_jsonl(triage / "linear" / "filed.jsonl")
    filed = [row for row in ledger if row.get("confirmed", True) is not False and row.get("issue")]
    unresolved = len(ledger) - len(filed)
    if filed or unresolved:
        issues = len({row["issue"] for row in filed})
        count = sum(len(row.get("members") or row["finding"].split("+")) for row in filed)
        filed_cs = f"Nálezy v Linearu: {count} ve {issues} issues (nové issues i komentáře k existujícím)."
        filed_en = f"Findings in Linear: {count} on {issues} issues (new issues and comments on existing ones)."
        if unresolved:
            filed_cs += f" Nepotvrzené zápisy do Linearu: {unresolved}."
            filed_en += f" Unconfirmed Linear writes: {unresolved}."
    else:
        filed_cs = "Do Linearu zatím nebyl zapsán žádný nález; nálezy patří pod parent „Regression tests findings RRRR-MM-DD“, který zaznamená i běh bez nálezů."
        filed_en = "No findings have been filed in Linear yet; they go under the “Regression tests findings YYYY-MM-DD” parent, which also records a run with none."
    counts = {s: sum(1 for f in live if severity_of(f) == s) for s in SEV_ORDER}
    n_reg = sum(1 for f in live if classify_regression(f, plain_all.get(f["id"], {})) == "yes")
    n_rep2 = sum(1 for f in live if isinstance(f.get("repro_count"), (int, float)) and f["repro_count"] >= 2)

    def card(f: dict) -> str:
        p = plain_all.get(f["id"], {})
        sev = severity_of(f)
        reg = classify_regression(f, p)
        conf = f.get("status") == "confirmed"

        def pl(key: str, fallback_en: str = "") -> str:
            v = p.get(key) or {}
            return bi(e(v.get("cs") or fallback_en), e(v.get("en") or fallback_en))

        tech = []
        for label, key in (
            ("Steps", "steps"),
            ("Expected", "expected"),
            ("Actual", "actual"),
            ("Where in code", "suspected_area"),
            ("Baseline result", "baseline_result"),
            ("Regression analysis", "regression_of"),
            ("Lead note", "lead_note"),
        ):
            if f.get(key):
                tech.append(f"<dt>{label}</dt><dd>{e(f[key])}</dd>")
        cs_ch, en_ch = CHARTERS.get(f.get("charter"), (f.get("charter"), f.get("charter")))
        rc = f.get("repro_count") if f.get("repro_count") is not None else "?"
        grp = "serious" if sev in ("major", "blocker") else "minor"
        badges = (
            f'<span class="badge sev-{sev}">{bi(*SEV[sev])}</span>'
            f'<span class="badge reg-{reg}">{bi(*REG[reg])}</span>'
            + f'<span class="badge repro">{bi(f"Zopakováno {rc}×", f"Reproduced {rc}×")}</span>'
            + ("" if conf else f'<span class="badge unconf">{bi("Nepotvrzeno", "Unconfirmed")}</span>')
        )
        return f"""<details class="card sev-{sev}" data-grp="{grp}" data-reg="{reg}">
  <summary class="csum"><div class="badges">{badges}</div><h4>{pl("title", f.get("title", ""))}</h4></summary>
  <div class="cbody">
  <dl class="plain">
    <dt>{bi("Co se děje", "What happens")}</dt><dd>{pl("what")}</dd>
    <dt>{bi("Proč na tom záleží", "Why it matters")}</dt><dd>{pl("why")}</dd>
    <dt>{bi("Co s tím", "What to do")}</dt><dd>{pl("next")}</dd>
  </dl>
  <details class="techd"><summary>{bi("Technické detaily (anglicky)", "Technical details")}</summary>
    <p class="meta mono">{e(f.get("id"))} · {bi(e(cs_ch), e(en_ch))} · {e(f.get("surface"))} · {e(f.get("persona"))} · repro {e(rc)}</p>
    <dl class="tech">{"".join(tech)}</dl>
  </details>
  </div>
</details>"""

    def theme_of(f: dict) -> str:
        return str(plain_all.get(f["id"], {}).get("theme") or DEFAULT_THEME)

    listed = {key for key, _, _ in THEMES}
    themes = THEMES + [(k, k, k) for k in sorted({theme_of(f) for f in live} - listed)]
    groups = []
    for key, cs, en in themes:
        items = [f for f in live if theme_of(f) == key]
        if not items:
            continue
        items.sort(key=lambda f: (SEV_ORDER.get(severity_of(f), 3), f.get("status") != "confirmed", f["id"]))
        sev_line = " · ".join(
            f"{sum(1 for f in items if severity_of(f) == s)} {SEV[s][0].lower()}"
            for s in SEV_ORDER
            if any(severity_of(f) == s for f in items)
        )
        sev_line_en = " · ".join(
            f"{sum(1 for f in items if severity_of(f) == s)} {SEV[s][1].lower()}"
            for s in SEV_ORDER
            if any(severity_of(f) == s for f in items)
        )
        urgent = any(
            severity_of(f) == "blocker" or classify_regression(f, plain_all.get(f["id"], {})) == "yes" for f in items
        )
        open_attr = " open" if urgent else ""
        groups.append(
            f'<details class="theme"{open_attr}><summary><span class="tname">{bi(e(cs), e(en))}</span>'
            f'<span class="tcount">{bi(sev_line, sev_line_en)}</span></summary>'
            f'<div class="cards">{"".join(card(f) for f in items)}</div></details>'
        )

    cov_rows = []
    for src in sources:
        c = checklist_counts(run_dir / src / ("checklist.md" if src != "baseline" else "baseline.md"))
        cs, en = CHARTERS.get(src, (src, src))
        n = sum(1 for f in live if f.get("charter") == src)
        cells = (
            "".join(f'<td class="num">{c[k]}</td>' for k in ("pass", "fail", "blocked", "n/a"))
            if c
            else '<td colspan="4">-</td>'
        )
        cov_rows.append(f'<tr><td>{bi(e(cs), e(en))}</td>{cells}<td class="num">{n}</td></tr>')

    def reasons(lang: str) -> str:
        return "".join(f"<li>{e(r)}</li>" for r in verdict["reasons"][lang])

    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    doc = f"""<title>{e(title)}</title>
<style>
:root {{
  --bg:#f3f5f4; --surface:#fff; --fg:#17201d; --muted:#5d6b66; --line:#d6dedb; --accent:#1d6b57; --code:#e9efed;
  --blocker:#b3261e; --blocker-soft:#fbe4e1; --major:#9a5b00; --major-soft:#fbeed7; --minor:#3d5f7c; --minor-soft:#e3ecf4;
  --ok:#2e6b3f; --ok-soft:#e0f0e4; --reg:#7a2e8e; --reg-soft:#f1e3f5;
  --sans:"Public Sans", system-ui, -apple-system, "Segoe UI", sans-serif; --mono:"Fira Code", ui-monospace, Menlo, monospace;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg:#101614; --surface:#18201d; --fg:#e4ece9; --muted:#9aa9a3; --line:#2b3632; --accent:#6cc4a8; --code:#222c28;
  --blocker:#f2968c; --blocker-soft:#3a1d1a; --major:#e6b460; --major-soft:#33270f; --minor:#9dbad4; --minor-soft:#1b2833;
  --ok:#86cf9a; --ok-soft:#173222; --reg:#d9a5e8; --reg-soft:#321c38; color-scheme:dark; }} }}
:root[data-theme="dark"] {{
  --bg:#101614; --surface:#18201d; --fg:#e4ece9; --muted:#9aa9a3; --line:#2b3632; --accent:#6cc4a8; --code:#222c28;
  --blocker:#f2968c; --blocker-soft:#3a1d1a; --major:#e6b460; --major-soft:#33270f; --minor:#9dbad4; --minor-soft:#1b2833;
  --ok:#86cf9a; --ok-soft:#173222; --reg:#d9a5e8; --reg-soft:#321c38; color-scheme:dark; }}
html[data-lang="cs"] [data-l="en"], html[data-lang="en"] [data-l="cs"] {{ display:none !important }}
* {{ box-sizing:border-box }}
body {{ background:var(--bg); color:var(--fg); font:15.5px/1.6 var(--sans) }}
.wrap {{ max-width:920px; margin:0 auto; padding-inline:16px; padding-block:24px 64px; display:flex; flex-direction:column; gap:26px }}
.top {{ display:flex; flex-wrap:wrap; gap:12px; justify-content:space-between; align-items:flex-start }}
h1 {{ font-size:27px; line-height:1.2; margin:0; text-wrap:balance }}
h2 {{ font-size:19px; margin:0 0 10px; text-wrap:balance }}
h4 {{ font-size:16px; margin:0; text-wrap:balance }}
p, li, dd {{ max-width:72ch }}
.sub {{ color:var(--muted); margin:6px 0 0; font-size:13.5px }}
.sub a {{ color:var(--accent) }}
.mono {{ font-family:var(--mono); font-size:.85em }}
.lang {{ display:inline-flex; border:1px solid var(--line); border-radius:6px; overflow:hidden; background:var(--surface) }}
.lang button {{ font:600 13px var(--sans); padding:6px 14px; border:0; background:transparent; color:var(--muted); cursor:pointer }}
.lang button[aria-pressed="true"] {{ background:var(--accent); color:var(--bg) }}
.lang button:focus-visible, summary:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px }}
.verdict {{ background:var(--surface); border:1px solid var(--line); border-left:6px solid var(--ok); border-radius:6px; padding:16px 20px }}
.verdict .k {{ font-family:var(--mono); font-size:12px; letter-spacing:.08em; text-transform:uppercase; color:var(--ok) }}
.verdict .h {{ font-size:19px; font-weight:700; margin:4px 0 8px; text-wrap:balance }}
.verdict ul {{ margin:0; padding-left:20px; display:flex; flex-direction:column; gap:4px }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px }}
.tile {{ background:var(--surface); border:1px solid var(--line); border-radius:6px; padding:10px 14px }}
.tile .v {{ font-size:26px; font-weight:700; font-variant-numeric:tabular-nums }}
.tile .l {{ font-size:13px; color:var(--muted) }}
.tile.reg .v {{ color:var(--reg) }} .tile.major .v {{ color:var(--major) }} .tile.minor .v {{ color:var(--minor) }}
details.theme {{ background:var(--surface); border:1px solid var(--line); border-radius:6px }}
details.theme > summary {{ cursor:pointer; list-style:none; padding:12px 16px; display:flex; flex-wrap:wrap; gap:6px 14px; align-items:baseline; justify-content:space-between }}
details.theme > summary::-webkit-details-marker {{ display:none }}
details.theme > summary::before {{ content:"+"; font-family:var(--mono); color:var(--accent); margin-right:8px }}
details.theme[open] > summary::before {{ content:"\\2212" }}
.tname {{ font-size:17px; font-weight:700; flex:1 1 260px; min-width:0 }}
.tcount {{ color:var(--muted); font-size:13px }}
.cards {{ display:flex; flex-direction:column; gap:10px; padding:0 12px 12px }}
.card {{ border:1px solid var(--line); border-left:5px solid var(--minor); border-radius:6px; padding:12px 16px; display:flex; flex-direction:column; gap:8px; background:var(--bg) }}
.card.sev-blocker {{ border-left-color:var(--blocker) }} .card.sev-major {{ border-left-color:var(--major) }}
details.card {{ padding:0; gap:0 }}
details.card > summary.csum {{ list-style:none; cursor:pointer; padding:10px 14px; display:flex; flex-direction:column; gap:6px }}
details.card > summary.csum::-webkit-details-marker {{ display:none }}
details.card > summary.csum h4::before {{ content:"+ "; font-family:var(--mono); color:var(--accent) }}
details.card[open] > summary.csum h4::before {{ content:"\\2212 " }}
details.card > summary.csum:focus-visible {{ outline:2px solid var(--accent); outline-offset:-2px }}
.cbody {{ padding:0 16px 12px; display:flex; flex-direction:column; gap:8px }}
.badge.repro {{ background:var(--code); color:var(--fg); font-variant-numeric:tabular-nums }}
button.tile {{ text-align:left; font:inherit; color:inherit; cursor:pointer }}
button.tile:hover {{ border-color:var(--accent) }}
button.tile[aria-pressed="true"] {{ outline:2px solid var(--accent); outline-offset:-1px }}
button.tile:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px }}
.controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:10px }}
.controls button {{ font:600 13px var(--sans); padding:5px 12px; border:1px solid var(--line); border-radius:6px; background:var(--surface); color:var(--fg); cursor:pointer }}
.controls button:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px }}
.fstate {{ color:var(--muted); font-size:13.5px; margin-right:auto }}
.badges {{ display:flex; flex-wrap:wrap; gap:6px }}
.badge {{ font-size:12px; font-weight:600; padding:1px 8px; border-radius:999px; background:var(--minor-soft); color:var(--minor) }}
.badge.sev-blocker {{ background:var(--blocker-soft); color:var(--blocker) }} .badge.sev-major {{ background:var(--major-soft); color:var(--major) }}
.badge.reg-yes {{ background:var(--reg-soft); color:var(--reg) }} .badge.reg-no {{ background:var(--ok-soft); color:var(--ok) }}
.badge.reg-new-feature-defect, .badge.reg-unknown, .badge.unconf {{ background:var(--code); color:var(--muted) }}
dl.plain {{ display:grid; grid-template-columns:150px minmax(0,1fr); gap:4px 14px; margin:0 }}
dl.plain dt {{ color:var(--muted); font-size:13.5px }}
dl.plain dd {{ margin:0 }}
details > summary {{ cursor:pointer; color:var(--accent); font-size:13.5px }}
dl.tech {{ display:grid; grid-template-columns:140px minmax(0,1fr); gap:6px 12px; margin:6px 0 0; font-size:13.5px }}
dl.tech dt {{ color:var(--muted) }} dl.tech dd {{ margin:0; overflow-wrap:anywhere; white-space:pre-wrap }}
.meta {{ color:var(--muted); margin:6px 0 0 }}
@media (max-width:600px) {{ dl.plain, dl.tech {{ grid-template-columns:1fr }} }}
.tbl {{ overflow-x:auto; background:var(--surface); border:1px solid var(--line); border-radius:6px }}
table {{ border-collapse:collapse; width:100%; font-size:13.5px }}
th, td {{ text-align:left; padding:7px 10px; border-bottom:1px solid var(--line) }}
th {{ font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:var(--muted); font-weight:600 }}
td.num {{ text-align:right; font-variant-numeric:tabular-nums }}
footer {{ font-size:13px; color:var(--muted) }}
</style>
<div class="wrap">
<header class="top">
  <div>
    <h1>{e(title)}</h1>
    <p class="sub">{bi("Testovací instance, build", "Test instance, build")} <span class="mono">{e(build_label)}</span> · {bi("aktualizováno", "updated")} {now}</p>
  </div>
  <div class="lang" role="group" aria-label="Language">
    <button type="button" id="lang-cs" data-set="cs" aria-pressed="true">Čeština</button>
    <button type="button" id="lang-en" data-set="en" aria-pressed="false">English</button>
  </div>
</header>

<section class="verdict">
  <div class="k">{bi("Stav", "Status")}</div>
  <div class="h">{bi(e(verdict["headline"]["cs"]), e(verdict["headline"]["en"]))}</div>
  <ul data-l="cs">{reasons("cs")}</ul><ul data-l="en">{reasons("en")}</ul>
</section>

<section class="tiles" aria-label="Summary">
  <button type="button" class="tile reg" data-filter="reg"><div class="v">{n_reg}</div><div class="l">{bi("nálezů je regrese proti předchozí verzi", "findings are regressions against the previous release")}</div></button>
  <button type="button" class="tile major" data-filter="serious"><div class="v">{counts["major"] + counts["blocker"]}</div><div class="l">{bi("vážných nálezů", "serious findings")}</div></button>
  <button type="button" class="tile minor" data-filter="minor"><div class="v">{counts["minor"]}</div><div class="l">{bi("drobných nálezů", "minor findings")}</div></button>
  <button type="button" class="tile" data-filter="all"><div class="v">{len(live)}</div><div class="l">{bi("otevřených nálezů celkem", "open findings in total")}</div></button>
  <div class="tile static"><div class="v">{n_rep2}/{len(live)}</div><div class="l">{bi("zopakováno aspoň 2×", "reproduced at least twice")}</div></div>
</section>

<section>
  <h2>{bi("Nálezy podle témat", "Findings by theme")}</h2>
  <p class="sub">{bi("Klikni na nález a rozbalí se shrnutí ve třech bodech. Technické podrobnosti jsou schované ještě o úroveň níž. Kliknutím na čísla nahoře nálezy vyfiltruješ.", "Click a finding to open its three-point summary. Technical detail is one level further down. Click the numbers above to filter.")}</p>
  <div class="controls">
    <span class="fstate" id="fstate"></span>
    <button type="button" id="btn-expand">{bi("Rozbalit vše", "Expand all")}</button>
    <button type="button" id="btn-collapse">{bi("Sbalit vše", "Collapse all")}</button>
    <button type="button" id="btn-reset" hidden>{bi("Zrušit filtr", "Clear filter")}</button>
  </div>
  <div id="findings" style="display:flex;flex-direction:column;gap:10px;margin-top:10px">{"".join(groups)}</div>
</section>

<section>
  <details class="theme"><summary><span class="tname">{bi("Co jsme testovali (pokrytí podle oblastí)", "What we tested (coverage by area)")}</span></summary>
  <div style="padding:0 12px 12px"><div class="tbl"><table>
    <thead><tr><th>{bi("Oblast", "Area")}</th><th>{bi("Prošlo", "Pass")}</th><th>{bi("Selhalo", "Fail")}</th><th>{bi("Nešlo spustit", "Blocked")}</th><th>{bi("Nedává smysl", "N/A")}</th><th>{bi("Nálezy", "Findings")}</th></tr></thead>
    <tbody>{"".join(cov_rows)}</tbody>
  </table></div></div></details>
</section>

<footer>{bi(f"Nález je potvrzený, až když se na testovací instanci zopakoval aspoň dvakrát. Uzavřených nebo sloučených nálezů: {len(closed)}. {filed_cs}", f"A finding is confirmed only after two reproductions on the test instance. Closed or merged findings: {len(closed)}. {filed_en}")}</footer>
</div>
<script>
(function () {{
  var KEY = 'agnes-report-lang';
  function set(lang) {{
    document.documentElement.setAttribute('data-lang', lang);
    document.documentElement.lang = lang;
    ['cs', 'en'].forEach(function (l) {{ document.getElementById('lang-' + l).setAttribute('aria-pressed', String(l === lang)); }});
    try {{ localStorage.setItem(KEY, lang); }} catch (err) {{}}
  }}
  var start = 'cs';
  try {{ start = localStorage.getItem(KEY) || 'cs'; }} catch (err) {{}}
  set(start === 'en' ? 'en' : 'cs');
  document.querySelectorAll('.lang button').forEach(function (b) {{ b.addEventListener('click', function () {{ set(b.dataset.set); }}); }});
  var cards = [].slice.call(document.querySelectorAll('details.card'));
  var themes = [].slice.call(document.querySelectorAll('details.theme'));
  var tiles = [].slice.call(document.querySelectorAll('button.tile'));
  var state = document.getElementById('fstate'), reset = document.getElementById('btn-reset');
  var LABEL = {{ reg: ['regrese', 'regressions'], serious: ['vážné nálezy', 'serious findings'], minor: ['drobné nálezy', 'minor findings'] }};
  function lang() {{ return document.documentElement.getAttribute('data-lang') === 'en' ? 1 : 0; }}
  function applyFilter(f) {{
    var shown = 0;
    cards.forEach(function (c) {{ var ok = f === 'all' || (f === 'reg' ? c.dataset.reg === 'yes' : c.dataset.grp === f); c.hidden = !ok; if (ok) shown++; }});
    themes.forEach(function (t) {{
      var any = [].some.call(t.querySelectorAll('details.card'), function (c) {{ return !c.hidden; }});
      t.hidden = !any; if (any && f !== 'all') t.open = true;
    }});
    tiles.forEach(function (b) {{ b.setAttribute('aria-pressed', String(b.dataset.filter === f && f !== 'all')); }});
    reset.hidden = f === 'all';
    state.textContent = f === 'all' ? '' : (lang() ? 'Showing ' + shown + ' ' + LABEL[f][1] : 'Zobrazeno ' + shown + ': ' + LABEL[f][0]);
  }}
  tiles.forEach(function (b) {{ b.addEventListener('click', function () {{
    var f = b.getAttribute('aria-pressed') === 'true' ? 'all' : b.dataset.filter;
    applyFilter(f);
    if (b.dataset.filter === 'all') themes.forEach(function (t) {{ t.open = true; }});
    document.getElementById('findings').scrollIntoView({{ behavior: 'smooth', block: 'start' }});
  }}); }});
  reset.addEventListener('click', function () {{ applyFilter('all'); }});
  document.getElementById('btn-expand').addEventListener('click', function () {{
    themes.forEach(function (t) {{ if (!t.hidden) t.open = true; }});
    cards.forEach(function (c) {{ if (!c.hidden) c.open = true; }});
  }});
  document.getElementById('btn-collapse').addEventListener('click', function () {{
    cards.forEach(function (c) {{ c.open = false; }});
  }});
}})();
</script>
"""
    doc = doc.replace("<title>", '<script>document.documentElement.setAttribute("data-lang","cs")</script><title>', 1)
    missing = [f["id"] for f in findings if f["id"] not in plain_all]
    stats = {"open": len(live), "closed": len(closed), "regressions": n_reg}
    return doc, stats, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the bilingual (Czech/English) RC regression report as one HTML file from a run directory: "
            "<run-dir>/<charter>/findings.jsonl and checklist.md, <run-dir>/triage/lead.jsonl (overrides), "
            "<run-dir>/triage/plain/findings_plain.json (plain cs/en text per finding) and "
            "<run-dir>/triage/verdict_i18n.json (headline and reasons, required). Refuses to write the report "
            "when the rendered page contains anything the repo secret scanner flags. Exit 0 written, 2 refused "
            "or input missing."
        )
    )
    parser.add_argument("--run-dir", required=True, type=Path, help="the run directory")
    parser.add_argument("--out", required=True, type=Path, help="output HTML path")
    parser.add_argument("--title", required=True, help="report title, e.g. 'Agnes 1.5.0 RC1 regression'")
    parser.add_argument("--build", required=True, help="build under test, e.g. the image tag or commit")
    args = parser.parse_args(argv)
    try:
        if not args.run_dir.is_dir():
            raise ReportInputError(f"run directory {args.run_dir} does not exist")
        scanner = load_scanner()
        doc, stats, missing = build_document(args.run_dir, args.title, args.build)
    except ReportInputError as exc:
        print(f"build_report: {exc}", file=sys.stderr)
        return 2
    hits = scanner.find_secrets(doc)
    if hits:
        print(f"build_report: REFUSING to write, secret-like content matched: {', '.join(hits)}", file=sys.stderr)
        return 2
    if missing:
        print(f"build_report: {len(missing)} findings have no plain-language text: {missing}", file=sys.stderr)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(doc, encoding="utf-8")
    print(
        f"wrote {args.out} ({stats['open']} open, {stats['closed']} closed, {stats['regressions']} regression findings)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
