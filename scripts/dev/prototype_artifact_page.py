from __future__ import annotations

import html
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "prototype" / "HANDOFF.md"
CONFIG_ID = "agnes-prototype-document"
STAGE_ID = "agnes-prototype-stage"
BODY_SELECTOR = re.compile(r"(?<![-\w.#:\[])body(?![-\w])")
VIEWPORT_HEIGHT = re.compile(r"(?<![-\w.])(\d*\.?\d+)[dsl]?vh\b")


def stage_height(value: re.Match[str]) -> str:
    return "calc(var(--pa-vh, 1vh) * " + value.group(1) + ")"


PATH_TOKEN = re.compile(r"(?<![\w.])(/[a-z][\w\-/]*(?:\?[\w=&\-%.,]*)?)")
SWATCH_VARS = {
    "background": "--pa-bg",
    "surface": "--pa-surface",
    "text": "--pa-text",
    "muted": "--pa-muted",
    "border": "--pa-border",
    "accent": "--pa-accent",
    "on_accent": "--pa-on-accent",
    "font_body": "--pa-font",
    "font_heading": "--pa-font-heading",
    "radius": "--pa-radius",
}

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "kicker": "Prototype",
        "changed": "What changed",
        "where": "Where to look",
        "simulated": "What is simulated",
        "about": (
            "This is a clickable prototype on recorded demo data. Nothing you do in it is saved. "
            "Parts the recording does not hold say Not recorded, and anything that would save says Simulated; "
            "What is simulated, above the window, lists every recorded screen and every such moment."
        ),
        "plain": (
            "Saving, sending, deleting and anything else that would change data are simulated: "
            "the screen answers the way the recording did, but nothing is saved or sent. "
            "A chat message you send is marked as not sent, any other send or save says Simulated above the app, "
            "and chat and agents cannot reply."
        ),
        "open": "Open the changed screen",
        "window": "Prototype window",
        "recorded": "Recorded from the demo world",
        "branch": "Branch",
        "expand": "Expand",
        "collapse": "Back to the document (Esc)",
        "back": "Back",
        "language": "Language",
        "recorded_only": "Only these screens were recorded: {screens}. Anything else shows Not recorded.",
        "recorded_all": "The whole app was recorded ({count} screens); parts it does not hold show Not recorded.",
    },
    "cs": {
        "kicker": "Prototyp",
        "changed": "Co se změnilo",
        "where": "Kam se podívat",
        "simulated": "Co je simulované",
        "about": (
            "Tohle je proklikávací prototyp nad nahranými demo daty. Nic, co v něm uděláte, se neuloží. "
            "Části, které nahrávka nemá, říkají Nenahráno, a co by se ukládalo, říká Simulováno; "
            "Co je simulované nad oknem vypíše všechny nahrané obrazovky a všechna taková místa."
        ),
        "plain": (
            "Ukládání, odesílání, mazání a cokoli dalšího, co by měnilo data, je simulované: "
            "obrazovka odpoví tak, jak odpověděla při nahrávání, ale nic se neuloží ani neodešle. "
            "Zpráva odeslaná do chatu se označí jako neodeslaná, každé jiné odeslání nebo uložení ukáže nad aplikací "
            "Simulováno a chat ani agenti neodpovídají."
        ),
        "open": "Otevřít změněnou obrazovku",
        "window": "Okno prototypu",
        "recorded": "Nahráno z demo světa",
        "branch": "Větev",
        "expand": "Zvětšit",
        "collapse": "Zpět do dokumentu (Esc)",
        "back": "Zpět",
        "language": "Jazyk",
        "recorded_only": "Nahrané jsou jen tyto obrazovky: {screens}. Cokoli jiného ukáže Nenahráno.",
        "recorded_all": "Nahraná je celá aplikace ({count} obrazovek); co nahrávka nemá, ukáže Nenahráno.",
    },
}

SECTION_KEYS = ("changed", "where", "simulated")
UI_PATHS = ("web/src", "web/pages", "app/web")
HEADING_ORDER = ("simulated", "where", "changed")
HANDOFF_SECTIONS = {
    "Intended behaviour": "changed",
    "Routes and steps": "where",
    "Simulated": "simulated",
}
NOTE_SECTIONS = {"Try:": "where", "Simulated:": "simulated"}


@dataclass
class Description:
    texts: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    start: str | None = None
    source: str = ""

    def languages(self) -> list[str]:
        return list(self.texts) or ["en"]

    def routes(self) -> list[str]:
        found = [self.start] if self.start else []
        for sections in self.texts.values():
            found.extend(path for line in sections.get("where", []) if (path := first_path([line])))
        return list(dict.fromkeys(found))


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def first_path(lines: list[str]) -> str | None:
    for line in lines:
        url = re.search(r"https?://[^\s)>`]+", line)
        if url:
            parts = urlsplit(url.group(0))
            return parts.path + (f"?{parts.query}" if parts.query else "")
        token = PATH_TOKEN.search(line)
        if token and not token.group(1).startswith(("/api/", "/static/")):
            return token.group(1)
    return None


def split_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = "changed"
    for raw in text.splitlines():
        line = raw.rstrip()
        heading = re.match(r"^#{1,3}\s+(.*)$", line)
        if heading:
            name = heading.group(1).strip().lower()
            current = next((key for key in HEADING_ORDER if any(word in name for word in KEY_WORDS[key])), current)
            continue
        if line.strip():
            sections.setdefault(current, []).append(line)
    return sections


KEY_WORDS = {
    "changed": ("changed", "change", "změn", "intended", "behaviour"),
    "where": ("where", "click", "look", "kam", "route", "step", "kde"),
    "simulated": ("simulat", "mock", "simul"),
}


def from_files(specs: list[str]) -> Description:
    description = Description(source="--description")
    for spec in specs:
        language, sep, path = spec.partition("=")
        if not sep or len(language) != 2:
            language, path = "en", spec
        text = Path(path).read_text(encoding="utf-8")
        description.texts[language.lower()] = split_sections(text)
    description.start = next(
        (where for sections in description.texts.values() if (where := first_path(sections.get("where", [])))),
        None,
    )
    return description


def from_handoff() -> Description | None:
    if not HANDOFF.is_file():
        return None
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in HANDOFF.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"^##\s+(.*)$", line)
        if heading:
            current = HANDOFF_SECTIONS.get(heading.group(1).strip())
            continue
        if current and line.strip() and line.strip() != "(fill in)":
            sections.setdefault(current, []).append(line)
    if not sections:
        return None
    return Description(texts={"en": sections}, start=first_path(sections.get("where", [])), source=str(HANDOFF))


def branch_commits() -> list[str]:
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    base = git("config", "--get", f"branch.{branch}.agnesprotobase") or git("merge-base", "HEAD", "origin/main")
    if not base:
        return []
    subjects = git("log", "--no-merges", "--first-parent", "--format=%s", f"{base}..HEAD", "--", *UI_PATHS).splitlines()
    return [f"- {subject}" for subject in subjects[:12] if not subject.lower().startswith(("chore: save work", "wip"))]


def from_note(note: Path | None) -> Description:
    sections: dict[str, list[str]] = {}
    start = None
    if note is not None and note.is_file():
        for line in note.read_text(encoding="utf-8").splitlines():
            if line.startswith("Open:"):
                start = first_path([line])
            for field_name, key in NOTE_SECTIONS.items():
                if line.startswith(field_name):
                    value = line[len(field_name) :].strip()
                    if value and value.lower() not in ("nothing", "none"):
                        sections.setdefault(key, []).append(value)
    commits = branch_commits()
    if commits:
        sections["changed"] = commits
    return Description(texts={"en": sections}, start=start, source=str(note) if note else "branch commits")


def describe(specs: list[str], note: Path | None) -> Description:
    found = from_handoff() or from_note(note)
    if not specs:
        return found
    described = from_files(specs)
    described.start = described.start or found.start
    return described


def instance_design_system(profile: str, wanted: str | None) -> tuple[str | None, dict[str, str]]:
    if wanted == "none":
        return None, {}
    ref = wanted
    if ref is None:
        done = subprocess.run(
            ["agnes", "--profile", profile, "artifact", "starter", "report", "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        ref = json.loads(done.stdout).get("design_system") if done.returncode == 0 and done.stdout.strip() else None
    if not ref:
        return None, {}
    name = ref.split("@", 1)[0]
    done = subprocess.run(
        ["agnes", "--profile", profile, "design-system", "show", name, "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise ValueError(f"design system {ref!r} is not available on this instance: {done.stderr.strip()}")
    data = json.loads(done.stdout)
    head = str(data.get("head_version") or data.get("version") or 1)
    version = ref.split("@", 1)[1] if "@" in ref else head
    if version != head:
        raise ValueError(
            f"design system {ref!r}: only the head version's colours can be read (v{head}); "
            f"use {name}@{head}, leave out the version, or pass --design-system none"
        )
    swatches = data.get("swatches") or {}
    return f"{data.get('id') or name}@{version}", {k: str(v) for k, v in swatches.items() if k in SWATCH_VARS}


def restage_css(css: str) -> str:
    out: list[str] = []
    start = 0
    for index, char in enumerate(css):
        if char in "{};":
            chunk = css[start:index]
            if char == "{" and not chunk.lstrip().startswith("@"):
                chunk = BODY_SELECTOR.sub(f"#{STAGE_ID}", chunk)
            elif char != "{":
                chunk = VIEWPORT_HEIGHT.sub(stage_height, chunk)
            out.append(chunk + char)
            start = index + 1
    out.append(css[start:])
    return "".join(out)


def inline(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)


def blocks(lines: list[str]) -> str:
    parts: list[str] = []
    items: list[str] = []
    for line in lines:
        bullet = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.*)$", line)
        if bullet:
            items.append(f"<li>{inline(bullet.group(1))}</li>")
            continue
        if items:
            parts.append(f"<ul>{''.join(items)}</ul>")
            items = []
        parts.append(f"<p>{inline(line.strip())}</p>")
    if items:
        parts.append(f"<ul>{''.join(items)}</ul>")
    return "".join(parts)


@dataclass
class Coverage:
    screens: list[str]
    whole_app: bool


def coverage_line(words: dict[str, str], coverage: Coverage) -> str:
    if coverage.whole_app:
        return f'<p class="pa-recorded">{html.escape(words["recorded_all"].format(count=len(coverage.screens)))}</p>'
    names = ", ".join(coverage.screens)
    return f'<p class="pa-recorded">{html.escape(words["recorded_only"].format(screens=names))}</p>'


def language_body(language: str, sections: dict[str, list[str]], start: str, coverage: Coverage) -> str:
    words = LABELS.get(language, LABELS["en"])
    parts = []
    for key in SECTION_KEYS:
        lines = ([words["plain"]] if key == "simulated" else []) + sections.get(key, [])
        if lines:
            parts.append(f"<h2>{html.escape(words[key])}</h2>{blocks(lines)}")
        if key == "simulated":
            parts.append(coverage_line(words, coverage))
    parts.append(
        f'<p class="pa-go"><button type="button" data-prototype-go="{html.escape(start, quote=True)}">'
        f"{html.escape(words['open'])} <code>{html.escape(start)}</code></button></p>"
    )
    parts.append(f'<p class="pa-about">{html.escape(words["about"])}</p>')
    return "".join(parts)


def both(key: str, languages: list[str]) -> str:
    return "".join(
        f'<span data-lang="{lang}">{html.escape(LABELS.get(lang, LABELS["en"])[key])}</span>' for lang in languages
    )


def document_head(title: str, swatches: dict[str, str], description: Description, start: str) -> str:
    languages = description.languages()
    config = {
        "languages": languages,
        "labels": {
            lang: {key: LABELS.get(lang, LABELS["en"])[key] for key in ("back", "expand", "collapse")}
            for lang in languages
        },
    }
    payload = json.dumps(config).replace("</", "<\\/")
    tokens = "".join(f"{SWATCH_VARS[k]}:{v};" for k, v in swatches.items() if re.fullmatch(r"[^;{}<>]+", v))
    return (
        f"<title>{html.escape(title)}</title>"
        f'<script type="application/json" id="{CONFIG_ID}">{payload}</script>'
        f'<style data-from="prototype-document">{PAGE_CSS}'
        + (f"@media (prefers-color-scheme: light){{:root{{{tokens}}}}}" if tokens else "")
        + "</style>"
    )


def document_top(
    title: str, description: Description, start: str, branch: str, recorded_at: str, coverage: Coverage
) -> str:
    languages = description.languages()
    switch = ""
    if len(languages) > 1:
        buttons = "".join(
            f'<button type="button" data-prototype-lang="{lang}" aria-pressed="false">{lang.upper()}</button>'
            for lang in languages
        )
        switch = (
            f'<div class="pa-lang" role="group" aria-label="{html.escape(LABELS["en"]["language"])}">{buttons}</div>'
        )
    bodies = "".join(
        f'<div data-lang="{lang}">{language_body(lang, description.texts.get(lang, {}), start, coverage)}</div>'
        for lang in languages
    )
    meta = f"{both('recorded', languages)} · {html.escape(recorded_at)} · {both('branch', languages)} <code>{html.escape(branch)}</code>"
    return (
        f'<article id="agnes-prototype-doc" lang="{languages[0]}">'
        f'<div class="pa-top"><p class="pa-kicker">{both("kicker", languages)}</p>{switch}</div>'
        f'<h1>{html.escape(title)}</h1><p class="pa-meta">{meta}</p>{bodies}</article>'
    )


def window_open(description: Description, start: str) -> str:
    languages = description.languages()
    return (
        f'<section id="agnes-prototype-window" aria-label="{html.escape(LABELS[languages[0] if languages[0] in LABELS else "en"]["window"])}">'
        f'<div class="pa-bar"><span class="pa-bar-title">{both("window", languages)}</span>'
        f'<span class="pa-bar-marks" data-prototype-marks></span>'
        f'<span class="pa-bar-actions">'
        f'<button type="button" class="pa-primary" data-prototype-expand aria-expanded="false" aria-controls="{STAGE_ID}">'
        f"<span data-expand-word>{html.escape(LABELS.get(languages[0], LABELS['en'])['expand'])}</span></button></span></div>"
        f'<div class="pa-viewport">'
    )


WINDOW_CLOSE = "</div></section>"

PAGE_CSS = """
html:has(body.agnes-prototype-page),body.agnes-prototype-page{margin:0;background:var(--pa-bg);color:var(--pa-text)}
:root{--pa-bg:var(--ds-surface,#fff);--pa-surface:var(--ds-surface-sunken,#f4f4f5);--pa-text:var(--ds-text-primary,#18181b);--pa-muted:var(--ds-text-muted,#55555f);--pa-border:var(--ds-border-strong,var(--ds-border,#d4d4d8));--pa-accent:var(--ds-primary,#2f55d4);--pa-on-accent:#fff;--pa-font:var(--ds-font,system-ui,-apple-system,'Segoe UI',sans-serif);--pa-font-heading:var(--pa-font);--pa-radius:var(--ds-radius-card,10px)}
#agnes-prototype-doc,#agnes-prototype-doc *,#agnes-prototype-window>.pa-bar,#agnes-prototype-window>.pa-bar *{all:revert;box-sizing:border-box}
#agnes-prototype-doc{display:block;max-width:760px;margin:0 auto;padding:40px 24px 8px;font:16px/1.6 var(--pa-font);color:var(--pa-text);background:var(--pa-bg)}
#agnes-prototype-doc .pa-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
#agnes-prototype-doc .pa-kicker{margin:0;font:600 13px/1.4 var(--pa-font);letter-spacing:.04em;text-transform:uppercase;color:var(--pa-muted)}
#agnes-prototype-doc h1{margin:8px 0 4px;font:700 32px/1.2 var(--pa-font-heading);color:var(--pa-text);overflow-wrap:anywhere}
#agnes-prototype-doc h2{margin:28px 0 8px;font:600 19px/1.3 var(--pa-font-heading);color:var(--pa-text)}
#agnes-prototype-doc p{margin:0 0 12px}
#agnes-prototype-doc ul{margin:0 0 12px;padding-left:22px}
#agnes-prototype-doc li{margin:0 0 4px}
#agnes-prototype-doc code{font:14px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--pa-surface);border-radius:4px;padding:1px 4px;overflow-wrap:anywhere}
#agnes-prototype-doc .pa-meta{margin:0 0 8px;font-size:14px;color:var(--pa-muted)}
#agnes-prototype-doc .pa-about{margin-top:20px;font-size:14px;color:var(--pa-muted)}
#agnes-prototype-doc [hidden],#agnes-prototype-window [hidden]{display:none!important}
#agnes-prototype-doc button,#agnes-prototype-window>.pa-bar button{font:500 14px/1.3 var(--pa-font);color:var(--pa-text);background:var(--pa-surface);border:0;border-radius:8px;padding:8px 12px;min-height:36px;cursor:pointer}
#agnes-prototype-doc button:hover,#agnes-prototype-window>.pa-bar button:hover{background:var(--ds-state-hover,var(--pa-surface));filter:brightness(.97)}
#agnes-prototype-doc button:focus-visible,#agnes-prototype-window>.pa-bar button:focus-visible{outline:2px solid var(--pa-accent);outline-offset:2px}
#agnes-prototype-doc .pa-lang{display:inline-flex;gap:2px;background:var(--pa-surface);border-radius:8px;padding:2px}
#agnes-prototype-doc .pa-lang button{min-height:28px;padding:4px 10px;background:transparent;font-size:13px}
#agnes-prototype-doc .pa-lang button[aria-pressed=true]{background:var(--pa-bg);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.12)}
#agnes-prototype-doc .pa-go button{background:var(--pa-accent);color:var(--pa-on-accent);font-weight:600}
#agnes-prototype-doc .pa-go code{background:transparent;color:inherit;padding:0}
#agnes-prototype-window{display:block;margin:16px auto 48px;padding:0 16px;color:var(--pa-text)}
#agnes-prototype-window>.pa-bar{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;max-width:var(--pa-window-width,none);margin:0 auto 8px;font:14px/1.4 var(--pa-font);color:var(--pa-text)}
#agnes-prototype-window>.pa-bar .pa-bar-title{font-weight:600}
#agnes-prototype-window>.pa-bar .pa-bar-marks{flex:1 1 0;min-width:0;display:flex;position:relative}
#agnes-prototype-window>.pa-bar agnes-prototype-marks{display:flex;position:relative;min-width:0;max-width:100%}
#agnes-prototype-window>.pa-bar .pa-bar-actions{display:flex;gap:8px;flex-wrap:wrap}
#agnes-prototype-window>.pa-bar .pa-primary{background:var(--pa-accent);color:var(--pa-on-accent);font-weight:600}
#agnes-prototype-window>.pa-bar button.pa-primary:hover,#agnes-prototype-window>.pa-bar button.pa-primary:focus-visible{background:var(--pa-accent);color:var(--pa-on-accent);filter:brightness(1.1)}
#agnes-prototype-doc .pa-go button:hover,#agnes-prototype-doc .pa-go button:focus-visible{background:var(--pa-accent);color:var(--pa-on-accent);filter:brightness(1.1)}
#agnes-prototype-window>.pa-viewport{height:80vh;position:relative;overflow:hidden;margin:0 auto;border:1px solid var(--pa-border);border-radius:var(--pa-radius);box-shadow:var(--ds-shadow-md,0 8px 24px rgba(0,0,0,.12));background:var(--pa-bg)}
#agnes-prototype-stage{width:100%;height:100%;position:absolute;top:0;left:0;transform-origin:0 0;overflow:auto;margin:0}
html.agnes-prototype-expanded,html.agnes-prototype-expanded body{overflow:hidden}
html.agnes-prototype-expanded #agnes-prototype-window{position:fixed;inset:0;margin:0;padding:0;z-index:2147483000;background:var(--pa-bg)}
html.agnes-prototype-expanded #agnes-prototype-window{display:flex;flex-direction:column;align-items:center}
html.agnes-prototype-expanded #agnes-prototype-window>.pa-bar{width:100%;max-width:none;margin:0;padding:8px 16px}
html.agnes-prototype-expanded #agnes-prototype-window>.pa-viewport{border:0;border-radius:0;box-shadow:none}
@media (max-width:640px){#agnes-prototype-doc{padding:24px 16px 4px}#agnes-prototype-doc h1{font-size:26px}#agnes-prototype-window{padding:0 12px}#agnes-prototype-window>.pa-bar .pa-bar-title{display:none}html.agnes-prototype-expanded #agnes-prototype-window>.pa-bar{padding:8px 12px}}
"""
