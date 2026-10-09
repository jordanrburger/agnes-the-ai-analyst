from __future__ import annotations

import base64
import html
import io
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

from markdown_it import MarkdownIt

SITE = Path(__file__).resolve().parent
PAGES = SITE.parent / "pages"
OUT = SITE / "out"
SHOTS = SITE / "shots"
ASSETS = SITE / "assets"

BASE = "https://agnes.keboola.dev"
AS_OF = "2026-10-09"

SLUGS = [
    "p00-front",
    "p01-ask-agnes",
    "p02-trusted-data",
    "p03-trusted-numbers",
    "p04-company-knowledge",
    "p05-agents",
    "p06-artifacts",
    "p07-data-apps",
    "p08-skills-and-plugins",
    "p09-your-tools",
    "p10-governance",
    "p11-agent-wallet",
    "t-technical-deep-dive",
]
FRONT = "p00-front"
TECH = "t-technical-deep-dive"

BADGES = {
    "Available": "avail",
    "Admin turns on": "admin",
    "Experimental": "exp",
    "Dostupné": "avail",
    "Zapíná admin": "admin",
    "Experimentální": "exp",
}
BADGE_RE = "|".join(re.escape(b) for b in sorted(BADGES, key=len, reverse=True))
CARD_RE = re.compile(r"^\*\*(.+?)\*\*\s+·\s+(" + BADGE_RE + r")\s+—\s+(.*)$", re.DOTALL)
NEAR_CARD_RE = re.compile(r"^\*\*.+?\*\*\s*·\s*(" + BADGE_RE + r")")
REQ_LABEL_RE = re.compile(r"\*\*(Requires|Předpoklady):\*\*\s*")
REQ_PARA_RE = re.compile(r"^\*\*(Requires|Předpoklady):\*\*")
IN_AGNES_RE = re.compile(r"^\*\*(In Agnes|V Agnes):\*\*\s*(.*)$", re.DOTALL)
STATUS_RE = re.compile(r"^>\s*\*\*(Status|Stav):\*\*\s*(.*)$", re.DOTALL)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
ID_SUFFIX_RE = re.compile(r"\s*\{#([\w-]+)\}\s*$")
LIST_RE = re.compile(r"^\s{0,3}[-*+]\s+|^\s{0,3}\d+[.)]\s+")
DIVIDER_RE = re.compile(r"^\*?\s*(Below: for builders|Níže: pro vývojáře)\s*\*?$")
SLUG_LINK_RE = re.compile(r"^((?:p\d\d-[\w-]+)|(?:t-[\w-]+)|whats-new)(?:#([\w-]+))?$")
SOURCES_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SPECIAL_FENCES = ("diagram", "screenshot", "chart")

T = {
    "en": {
        "lang_name": "English",
        "toc": "On this page",
        "builders_toc": "For builders",
        "divider_title": "Below: for builders",
        "divider_sub": "How it works, how to build on it and how to extend it, for developers and hackathon teams.",
        "copy": "Copy",
        "copied": "Copied",
        "coming": "Page coming soon",
        "shot_coming": "Screenshot coming",
        "state": "State",
        "crop": "Crop",
        "diagram": "Diagram",
        "chart": "Chart",
        "requires": "Requires",
        "in_agnes": "In Agnes",
        "overview": "Overview",
        "footer": f"Agnes product pages · as of {AS_OF}",
        "front": "Overview",
        "tech": "Technical deep dive",
        "nodes": "Parts",
        "edges": "Connections",
        "cta_eyebrow": "For builders",
        "cta_title": "Build on Agnes, or extend it",
        "cta_text": "Architecture, integration surfaces and a starter project, checked against the code.",
        "cta_button": "Technical deep dive",
        "load_title": "Load this page into your coding agent",
        "load_text": "In the reader menu, choose <strong>Download Markdown</strong> to save the source of this page, or <strong>Copy for an AI assistant</strong> to paste it into Claude Code, Codex or Cursor. Your agent then has the routes, commands and file paths below as context, and can check them against the code.",
        "lang_label": "Language",
        "skip": "Skip to content",
        "open_full": "Open full size",
        "close": "Close",
    },
    "cs": {
        "lang_name": "Čeština",
        "toc": "Na této stránce",
        "builders_toc": "Pro vývojáře",
        "divider_title": "Níže: pro vývojáře",
        "divider_sub": "Jak to funguje, jak na tom stavět a jak to rozšířit, pro vývojáře a hackathonové týmy.",
        "copy": "Kopírovat",
        "copied": "Zkopírováno",
        "coming": "Stránka se připravuje",
        "shot_coming": "Snímek obrazovky se připravuje",
        "state": "Stav",
        "crop": "Výřez",
        "diagram": "Diagram",
        "chart": "Graf",
        "requires": "Předpoklady",
        "in_agnes": "V Agnes",
        "overview": "Přehled",
        "footer": f"Produktové stránky Agnes · stav k {AS_OF}",
        "front": "Přehled",
        "tech": "Technický průvodce",
        "nodes": "Části",
        "edges": "Propojení",
        "cta_eyebrow": "Pro vývojáře",
        "cta_title": "Stavějte na Agnes, nebo ji rozšiřte",
        "cta_text": "Architektura, integrační rozhraní a startovací projekt, ověřené proti kódu.",
        "cta_button": "Technický průvodce",
        "load_title": "Načtěte tuto stránku do svého kódovacího agenta",
        "load_text": "V nabídce čtečky zvolte <strong>Download Markdown</strong> a uložte si zdroj této stránky, nebo <strong>Copy for an AI assistant</strong> a vložte ho do Claude Code, Codexu či Cursoru. Váš agent pak má trasy, příkazy a cesty k souborům níže jako kontext a může si je ověřit proti kódu.",
        "lang_label": "Jazyk",
        "skip": "Přeskočit na obsah",
        "open_full": "Zobrazit v plné velikosti",
        "close": "Zavřít",
    },
}

WARNINGS: list[str] = []


def warn(msg: str) -> None:
    WARNINGS.append(msg)


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def slugify(text: str) -> str:
    text = re.sub(r"[`*_\[\]()]", "", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "section"


def plain(md_inline: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", md_inline)
    return re.sub(r"[*_`]", "", s).strip()


def load_links() -> dict[str, str]:
    path = SITE / "links.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def is_fence(line: str) -> bool:
    return line.lstrip().startswith("```")


def blocks(lines: list[str]):
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if is_fence(line):
            j = i + 1
            while j < n and not is_fence(lines[j]):
                j += 1
            yield "fence", i, min(j + 1, n)
            i = j + 1
            continue
        if HEADING_RE.match(line):
            yield "heading", i, i + 1
            i += 1
            continue
        if line.lstrip().startswith("|"):
            j = i + 1
            while j < n and lines[j].lstrip().startswith("|"):
                j += 1
            yield "table", i, j
            i = j
            continue
        if LIST_RE.match(line):
            j = i + 1
            while (
                j < n
                and lines[j].strip()
                and not LIST_RE.match(lines[j])
                and not is_fence(lines[j])
                and not HEADING_RE.match(lines[j])
            ):
                j += 1
            yield "item", i, j
            i = j
            continue
        j = i + 1
        while (
            j < n
            and lines[j].strip()
            and not LIST_RE.match(lines[j])
            and not is_fence(lines[j])
            and not HEADING_RE.match(lines[j])
        ):
            j += 1
        yield "para", i, j
        i = j


def joined(lines: list[str], a: int, b: int, strip_list: bool = False) -> str:
    text = " ".join(l.strip() for l in lines[a:b])
    if strip_list:
        text = LIST_RE.sub("", text, count=1)
    return text


def parse_page(path: Path, slug: str, lang: str) -> dict:
    raw = path.read_text(encoding="utf-8")
    raw = SOURCES_RE.sub("", raw).rstrip() + "\n"
    lines = raw.split("\n")
    page: dict = {
        "slug": slug,
        "lang": lang,
        "file": path.name,
        "raw": raw,
        "h1": "",
        "in_agnes": None,
        "outcome": None,
        "status": None,
        "requires": None,
        "trust": [],
        "body": [],
        "body_offset": 0,
    }
    h1_idx = next((i for i, l in enumerate(lines) if l.startswith("# ")), None)
    if h1_idx is None:
        warn(f"{path.name}: no H1")
        h1_idx = -1
    else:
        page["h1"] = lines[h1_idx][2:].strip()
    rest = lines[h1_idx + 1 :]
    offset = h1_idx + 1
    end_hero = next((i for i, l in enumerate(rest) if l.startswith("## ")), len(rest))
    hero_lines = rest[:end_hero]
    body_start = end_hero
    consumed = 0
    for kind, a, b in blocks(hero_lines):
        if a < consumed:
            continue
        text = joined(hero_lines, a, b)
        m_in = IN_AGNES_RE.match(text)
        m_st = STATUS_RE.match(text)
        if kind == "para" and m_in:
            page["in_agnes"] = m_in.group(2).strip()
        elif kind == "para" and m_st:
            page["status"] = m_st.group(2).strip()
        elif kind == "para" and REQ_PARA_RE.match(text):
            page["requires"] = REQ_LABEL_RE.sub("", text, count=1).strip()
        elif kind == "para" and text.startswith(">") and page["outcome"] is None:
            page["outcome"] = " ".join(l.lstrip(">").strip() for l in hero_lines[a:b])
        elif kind == "para" and page["outcome"] is None and not text.startswith(("---", "**How")):
            page["outcome"] = text
        elif kind == "item" and slug == FRONT and not page["trust"]:
            items = []
            k = a
            for kind2, a2, b2 in blocks(hero_lines[a:]):
                if kind2 != "item":
                    break
                items.append(joined(hero_lines, a + a2, a + b2, strip_list=True))
                k = a + b2
            page["trust"] = items
            body_start = k
            consumed = k
            continue
        else:
            body_start = a
            break
        body_start = b
    page["body"] = rest[body_start:]
    page["body_offset"] = offset + body_start
    if page["status"] and page["status"] not in BADGES:
        warn(f"{path.name}: page status '{page['status']}' is not a known badge")
    if slug != TECH and not page["status"]:
        warn(f"{path.name}: no status line")
    return page


def heading_list(body: list[str]) -> list[tuple[int, int, str, str | None]]:
    out = []
    in_fence = False
    for i, line in enumerate(body):
        if is_fence(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) >= 2:
            text = m.group(2)
            mid = ID_SUFFIX_RE.search(text)
            explicit = mid.group(1) if mid else None
            text = ID_SUFFIX_RE.sub("", text)
            out.append((i, len(m.group(1)), text, explicit))
    return out


def assign_ids(en: dict, cs: dict) -> None:
    hen, hcs = heading_list(en["body"]), heading_list(cs["body"])
    used: set[str] = set()
    en_ids = []
    for _, level, text, explicit in hen:
        hid = explicit or slugify(text)
        base, k = hid, 2
        while hid in used:
            hid = f"{base}-{k}"
            k += 1
        used.add(hid)
        en_ids.append(hid)
        if explicit is None and level == 2 and en["slug"] != TECH:
            warn(f"{en['file']}: heading '{text}' has no {{#id}}; generated '{hid}'")
    same_shape = len(hen) == len(hcs) and all(a[1] == b[1] for a, b in zip(hen, hcs))
    if not same_shape:
        warn(
            f"{cs['file']}: heading structure differs from EN ({len(hcs)} vs {len(hen)}); CS ids derived independently"
        )
    cs_ids = []
    used_cs: set[str] = set()
    for idx, (_, level, text, explicit) in enumerate(hcs):
        if explicit:
            hid = explicit
            if same_shape and en_ids[idx] != explicit:
                warn(f"{cs['file']}: heading '{text}' id '{explicit}' differs from EN '{en_ids[idx]}'")
        elif same_shape:
            hid = en_ids[idx]
        else:
            hid = slugify(text)
        base, k = hid, 2
        while hid in used_cs:
            hid = f"{base}-{k}"
            k += 1
        used_cs.add(hid)
        cs_ids.append(hid)
    for page, hl, ids in ((en, hen, en_ids), (cs, hcs, cs_ids)):
        for (i, level, text, _), hid in zip(hl, ids):
            page["body"][i] = f"{'#' * level} {text} {{#{hid}}}"


STR_RE = re.compile(r"(\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*')")
BASH_RE = re.compile(r"(\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|(?:(?<=^)|(?<=\s))#[^\n]*)", re.MULTILINE)


def highlight(code: str, lang: str) -> str:
    if lang in ("bash", "sh", "shell", "zsh"):
        rx = BASH_RE
    elif lang in ("json", "js", "python", "py", "yaml"):
        rx = STR_RE
    else:
        return esc(code)
    out, pos = [], 0
    for m in rx.finditer(code):
        out.append(esc(code[pos : m.start()]))
        tok = m.group(0)
        cls = "tk-c" if tok.startswith("#") else "tk-s"
        out.append(f'<span class="{cls}">{esc(tok)}</span>')
        pos = m.end()
    out.append(esc(code[pos:]))
    return "".join(out)


class Renderer:
    def __init__(self, slug: str, lang: str, links: dict[str, str]):
        self.slug = slug
        self.lang = lang
        self.links = links
        self.md = MarkdownIt("commonmark", {"html": False, "typographer": False}).enable(["table", "strikethrough"])
        fence = self._fence

        def rule(_renderer, tokens, idx, options, env):
            return fence(tokens, idx, options, env)

        self.md.add_render_rule("fence", rule)
        self.md.add_render_rule("code_block", rule)

    def _fence(self, tokens, idx, options, env):
        tok = tokens[idx]
        lang = (tok.info or "").strip().split(" ")[0] if tok.type == "fence" else ""
        code = tok.content.rstrip("\n")
        t = T[self.lang]
        label = esc(lang or "text")
        return (
            f'<div class="code"><div class="code-bar"><span class="code-lang">{label}</span>'
            f'<button type="button" class="copy" data-copied="{esc(t["copied"])}">{esc(t["copy"])}</button></div>'
            f"<pre><code>{highlight(code, lang)}</code></pre></div>\n"
        )

    def link_target(self, href: str) -> tuple[str, dict[str, str]] | None:
        if href.startswith("#"):
            return href, {"data-local": "1"}
        m = SLUG_LINK_RE.match(href)
        if m:
            slug, anchor = m.group(1), m.group(2)
            if slug == self.slug:
                return f"#{anchor or 'top'}", {"data-local": "1"}
            url = self.links.get(slug)
            if not url:
                return None
            hash_parts = [p for p in (anchor, f"lang={self.lang}") if p]
            return f"{url}#{'&'.join(hash_parts)}", {"data-xbase": url, "data-xanchor": anchor or ""}
        if href.startswith("/"):
            return BASE + href, {"target": "_blank", "rel": "noopener"}
        if re.match(r"^https?://", href):
            return href, {"target": "_blank", "rel": "noopener"}
        warn(f"{self.slug}.{self.lang}.md: link target '{href}' is neither a page slug, an anchor nor an app path")
        return href, {}

    def walk_inline(self, children) -> None:
        stack = []
        for tok in children:
            if tok.type == "link_open":
                href = tok.attrGet("href") or ""
                res = self.link_target(href)
                if res is None:
                    tok.tag = "span"
                    tok.attrs = {"class": "soon", "title": T[self.lang]["coming"], "data-slug": href.split("#")[0]}
                    stack.append(tok)
                    continue
                new_href, extra = res
                tok.attrSet("href", new_href)
                for k, v in extra.items():
                    tok.attrSet(k, v)
                stack.append(tok)
            elif tok.type == "link_close":
                opener = stack.pop() if stack else None
                if opener is not None and opener.tag == "span":
                    tok.tag = "span"

    def process(self, tokens) -> None:
        for i, tok in enumerate(tokens):
            if tok.type == "heading_open":
                inline = tokens[i + 1]
                m = ID_SUFFIX_RE.search(inline.content)
                if m:
                    inline.content = ID_SUFFIX_RE.sub("", inline.content)
                    if inline.children:
                        last = inline.children[-1]
                        if last.type == "text":
                            last.content = ID_SUFFIX_RE.sub("", last.content)
                    tok.attrSet("data-anchor", m.group(1))
                    tok.attrSet("tabindex", "-1")
            if tok.type == "inline" and tok.children:
                self.walk_inline(tok.children)

    def render(self, text: str) -> str:
        tokens = self.md.parse(text)
        self.process(tokens)
        out = self.md.renderer.render(tokens, self.md.options, {})
        out = out.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
        return out

    def inline(self, text: str) -> str:
        tokens = self.md.parseInline(text)
        self.process(tokens)
        return self.md.renderer.render(tokens, self.md.options, {})


def parse_fields(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    key = None
    for line in body.split("\n"):
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            fields[key] = m.group(2).strip()
        elif key and line.strip():
            fields[key] += " " + line.strip()
    return fields


def short_name(name: str) -> str:
    return re.sub(r"\s*\(.*\)\s*$", "", name).strip().lower()


def parse_diagram(f: dict[str, str], where: str) -> dict:
    nodes = [n.strip() for n in f.get("nodes", "").split(";") if n.strip()]
    edges = []
    issues = []
    lookup = {n.lower(): n for n in nodes}
    shorts: dict[str, str] = {}
    for n in nodes:
        shorts.setdefault(short_name(n), n)

    def resolve(ref: str) -> str:
        r = ref.strip()
        if r.lower() in lookup:
            return lookup[r.lower()]
        if r.lower() in shorts:
            return shorts[r.lower()]
        cands = [n for n in nodes if n.lower().startswith(r.lower())]
        if len(cands) == 1:
            return cands[0]
        scored = sorted(
            ((len(os.path.commonprefix([n.lower(), r.lower()])), n) for n in nodes),
            reverse=True,
        )
        if scored and scored[0][0] >= max(10, int(0.6 * len(r))) and (len(scored) == 1 or scored[1][0] < scored[0][0]):
            issues.append(f"edge endpoint '{r}' not in nodes; matched to '{scored[0][1]}' by prefix")
            return scored[0][1]
        issues.append(f"edge endpoint '{r}' not in nodes; added as its own node")
        nodes.append(r)
        lookup[r.lower()] = r
        return r

    for raw in f.get("edges", "").split(";"):
        raw = raw.strip()
        if not raw:
            continue
        if " -> " not in raw and "->" not in raw:
            issues.append(f"edge '{raw}' has no '->'")
            continue
        a, rest = re.split(r"\s*->\s*", raw, maxsplit=1)
        if ": " in rest:
            b, label = rest.split(": ", 1)
        else:
            b, label = rest, ""
        edges.append((resolve(a), resolve(b), label.strip()))
    for msg in issues:
        if where:
            warn(f"{where}: {msg}")
    return {
        "title": f.get("title", ""),
        "kind": f.get("kind", "flow").strip(),
        "nodes": nodes,
        "edges": edges,
        "caption": f.get("caption", ""),
    }


def mm_text(s: str) -> str:
    return s.replace('"', "#quot;").replace("#", "#35;").replace("#35;quot;", "#quot;").replace(";", ",")


def mermaid_source(d: dict) -> str:
    ids = {n: f"n{i + 1}" for i, n in enumerate(d["nodes"])}
    kind = d["kind"]
    if kind == "sequence":
        out = ["sequenceDiagram"]
        for n in d["nodes"]:
            out.append(f"    participant {ids[n]} as {mm_text(n)}")
        for a, b, label in d["edges"]:
            out.append(f"    {ids[a]}->>{ids[b]}: {mm_text(label) or ' '}")
        return "\n".join(out)
    direction = "TB" if kind == "layers" else "LR"
    out = [f"flowchart {direction}"]
    for n in d["nodes"]:
        label = mm_text(n)
        label = re.sub(r"\s+\(", "<br/>(", label, count=1)
        shape = ('(["', '"])') if short_name(n) == "agnes" else ('["', '"]')
        out.append(f"    {ids[n]}{shape[0]}{label}{shape[1]}")
    for a, b, label in d["edges"]:
        if label:
            quoted = '"' + mm_text(label) + '"'
            out.append(f"    {ids[a]} -->|{quoted}| {ids[b]}")
        else:
            out.append(f"    {ids[a]} --> {ids[b]}")
    agnes = [ids[n] for n in d["nodes"] if short_name(n) == "agnes"]
    if agnes:
        out.append("    classDef agnes fill:#ecfdf5,stroke:#047857,stroke-width:2px,color:#064e3b")
        out.append(f"    class {','.join(agnes)} agnes")
    return "\n".join(out)


def diagram_fallback(d: dict, lang: str) -> str:
    t = T[lang]
    chips = "".join(f"<li>{esc(n)}</li>" for n in d["nodes"])
    rows = "".join(
        f'<li><span class="dg-a">{esc(a)}</span><span class="dg-arrow" aria-hidden="true">→</span>'
        f'<span class="dg-b">{esc(b)}</span>{f"<span class=dg-l>{esc(l)}</span>" if l else ""}</li>'
        for a, b, l in d["edges"]
    )
    return (
        f'<div class="dg-fallback"><p class="dg-h">{esc(t["nodes"])}</p><ul class="dg-nodes">{chips}</ul>'
        f'<p class="dg-h">{esc(t["edges"])}</p><ol class="dg-edges">{rows}</ol></div>'
    )


def render_diagram(fields: dict, lang: str, where: str) -> str:
    t = T[lang]
    try:
        d = parse_diagram(fields, where)
        if not d["nodes"]:
            raise ValueError("no nodes")
        src = mermaid_source(d)
        body = (
            f'<div class="dg-canvas"><pre class="mermaid" data-pending="1">{esc(src)}</pre></div>'
            f'<div class="dg-fallback-wrap" hidden>{diagram_fallback(d, lang)}</div>'
        )
        title, caption = d["title"], d["caption"]
        open_btn = f'<button type="button" class="dg-open" hidden data-close="{esc(t["close"])}">{esc(t["open_full"])}</button>'
    except Exception as exc:
        warn(f"{where}: diagram could not be parsed ({exc}); rendered as a field list")
        title, caption = fields.get("title", ""), fields.get("caption", "")
        rows = "".join(
            f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in fields.items() if k not in ("title", "caption")
        )
        body = f'<dl class="dg-raw">{rows}</dl>'
        open_btn = ""
    return (
        f'<figure class="figure diagram"><div class="fig-head"><span class="eyebrow">{esc(t["diagram"])}</span>'
        f'<span class="fig-title">{esc(title)}</span>{open_btn}</div>{body}'
        f"{f'<figcaption>{esc(caption)}</figcaption>' if caption else ''}</figure>"
    )


ICON_CAMERA = '<svg viewBox="0 0 24 24" width="28" height="28" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8.5A2.5 2.5 0 0 1 5.5 6h1.6l1.4-2h7l1.4 2h1.6A2.5 2.5 0 0 1 21 8.5v9A2.5 2.5 0 0 1 18.5 20h-13A2.5 2.5 0 0 1 3 17.5z"/><circle cx="12" cy="13" r="3.5"/></svg>'

_IMG_CACHE: dict[str, str] = {}


SHOW_PLACEHOLDERS = False


def shot_image(slug: str, n: int) -> str | None:
    for ext in ("png", "jpg", "jpeg", "webp"):
        p = SHOTS / f"{slug}-{n}.{ext}"
        if p.exists():
            key = str(p)
            if key not in _IMG_CACHE:
                try:
                    from PIL import Image
                except ImportError:
                    sys.exit(
                        "Screenshots found in site/shots but Pillow is missing: add `--with pillow` to the uv command."
                    )
                src = Image.open(p)
                if src.format == "JPEG" and src.width <= 1600:
                    _IMG_CACHE[key] = "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()
                    return _IMG_CACHE[key]
                img = src.convert("RGB")
                if img.width > 1600:
                    img = img.resize((1600, round(img.height * 1600 / img.width)), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=82, optimize=True, progressive=True)
                _IMG_CACHE[key] = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            return _IMG_CACHE[key]
    return None


def render_screenshot(fields: dict, slug: str, n: int, lang: str) -> str:
    t = T[lang]
    path = fields.get("path", "/")
    img = shot_image(slug, n)
    crop = fields.get("crop", "")
    crop_html = f'<p class="shot-ph-crop"><span>{esc(t["crop"])}</span> {esc(crop)}</p>' if crop else ""
    caption = fields.get("caption", "")
    if not img and not SHOW_PLACEHOLDERS:
        return ""
    if img:
        inner = f'<img src="{img}" alt="{esc(caption or path)}" loading="lazy" decoding="async">'
    else:
        inner = (
            f'<div class="shot-ph"><div class="shot-ph-in">{ICON_CAMERA}'
            f'<p class="shot-ph-label">{esc(t["shot_coming"])}</p>'
            f'<p class="shot-ph-path">{esc(path)}</p>'
            f'<p class="shot-ph-state"><span>{esc(t["state"])}</span> {esc(fields.get("state", ""))}</p>'
            f"{crop_html}"
            f"</div></div>"
        )
    return (
        f'<figure class="figure shot"><div class="shot-stage"><div class="shot-window">'
        f'<div class="shot-bar"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>'
        f'<span class="addr"><span class="addr-host">your-agnes</span>{esc(path)}</span></div>'
        f'<div class="shot-body">{inner}</div></div></div>'
        f"{f'<figcaption>{esc(caption)}</figcaption>' if caption else ''}</figure>"
    )


def render_chart(fields: dict, lang: str) -> str:
    t = T[lang]
    rows = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in fields.items() if k not in ("title", "caption"))
    cap = fields.get("caption", "")
    return (
        f'<figure class="figure diagram"><div class="fig-head"><span class="eyebrow">{esc(t["chart"])}</span>'
        f'<span class="fig-title">{esc(fields.get("title", ""))}</span></div><dl class="dg-raw">{rows}</dl>'
        f"{f'<figcaption>{esc(cap)}</figcaption>' if cap else ''}</figure>"
    )


def badge_html(word: str) -> str:
    cls = BADGES.get(word, "neutral")
    return f'<span class="badge badge--{cls}"><i aria-hidden="true"></i>{esc(word)}</span>'


def render_cards(cards: list[dict], r: Renderer, lang: str, pillar: bool) -> str:
    t = T[lang]
    out = []
    for c in cards:
        title_link = re.fullmatch(r"\[(.+)\]\((.+)\)", c["title"].strip())
        title_html = r.inline(c["title"])
        cls = "card"
        if title_link and "<a " in title_html:
            cls += " card--link"
        req = ""
        if c["requires"]:
            req = f'<p class="card-req"><span>{esc(t["requires"])}</span> {r.inline(c["requires"])}</p>'
        arrow = '<span class="card-arrow" aria-hidden="true">→</span>' if "card--link" in cls else ""
        out.append(
            f'<article class="{cls} card--{BADGES.get(c["badge"], "neutral")}"><div class="card-top">{badge_html(c["badge"])}{arrow}</div>'
            f'<h4 class="card-title">{title_html}</h4><p class="card-text">{r.inline(c["text"])}</p>{req}</article>'
        )
    grid = "cards cards--pillars" if pillar else "cards"
    return f'<div class="{grid}">{"".join(out)}</div>'


def split_sections(body: list[str]) -> list[dict]:
    sections: list[dict] = [{"heading": None, "lines": []}]
    in_fence = False
    for line in body:
        if is_fence(line):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            sections.append({"heading": line, "lines": []})
        else:
            sections[-1]["lines"].append(line)
    return sections


def extract_divider(lines: list[str]) -> tuple[list[str], bool]:
    in_fence = False
    for i, line in enumerate(lines):
        if is_fence(line):
            in_fence = not in_fence
        if not in_fence and DIVIDER_RE.match(line.strip()):
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            start = j if j >= 0 and lines[j].strip() == "---" else i
            return lines[:start] + lines[i + 1 :], True
    return lines, False


class Stats:
    def __init__(self):
        self.cards = 0
        self.diagrams = 0
        self.screenshots = 0
        self.charts = 0
        self.code = 0


def process_lines(
    lines: list[str], page: dict, r: Renderer, store: dict, stats: Stats, shot_counter: list[int], shotlist: list
) -> list[str]:
    lang = page["lang"]
    slug = page["slug"]
    out: list[str] = []
    blist = list(blocks(lines))
    pos = 0
    k = 0
    while k < len(blist):
        kind, a, b = blist[k]
        out.extend(lines[pos:a])
        pos = a
        if kind == "fence":
            info = lines[a].strip()[3:].strip()
            if info in SPECIAL_FENCES:
                body = "\n".join(lines[a + 1 : b - 1])
                fields = parse_fields(body)
                where = f"{page['file']}:{page['body_offset'] + a + 1 + page.get('_sec_offset', 0)}"
                if info == "diagram":
                    stats.diagrams += 1
                    frag = render_diagram(fields, lang, where)
                elif info == "screenshot":
                    stats.screenshots += 1
                    shot_counter[0] += 1
                    n = shot_counter[0]
                    frag = render_screenshot(fields, slug, n, lang)
                    if lang == "en":
                        shotlist.append(
                            {
                                "slug": slug,
                                "n": n,
                                "path": fields.get("path", ""),
                                "state": fields.get("state", ""),
                                "crop": fields.get("crop", ""),
                                "caption_en": fields.get("caption", ""),
                            }
                        )
                else:
                    stats.charts += 1
                    frag = render_chart(fields, lang)
                key = f"XQXBLOCK{len(store)}XQX"
                store[key] = frag
                out.extend(["", key, ""])
            else:
                stats.code += 1
                out.extend(lines[a:b])
            pos = b
            k += 1
            continue
        if kind in ("item", "para"):
            text = joined(lines, a, b, strip_list=(kind == "item"))
            m = CARD_RE.match(text)
            if m:
                cards = []
                end = b
                while k < len(blist):
                    kind2, a2, b2 = blist[k]
                    if kind2 not in ("item", "para"):
                        break
                    t2 = joined(lines, a2, b2, strip_list=(kind2 == "item"))
                    m2 = CARD_RE.match(t2)
                    if m2:
                        ctext = m2.group(3)
                        parts = REQ_LABEL_RE.split(ctext, maxsplit=1)
                        requires = parts[2].strip() if len(parts) == 3 else ""
                        cards.append(
                            {"title": m2.group(1), "badge": m2.group(2), "text": parts[0].strip(), "requires": requires}
                        )
                    elif kind2 == "para" and REQ_PARA_RE.match(t2) and cards and not cards[-1]["requires"]:
                        cards[-1]["requires"] = REQ_LABEL_RE.sub("", t2, count=1).strip()
                    else:
                        break
                    end = b2
                    k += 1
                stats.cards += len(cards)
                pillar = slug == FRONT and any(re.fullmatch(r"\[(.+)\]\((.+)\)", c["title"].strip()) for c in cards)
                key = f"XQXBLOCK{len(store)}XQX"
                store[key] = render_cards(cards, r, lang, pillar)
                out.extend(["", key, ""])
                pos = end
                continue
            if NEAR_CARD_RE.match(text):
                warn(
                    f"{page['file']}:{page['body_offset'] + a + 1 + page.get('_sec_offset', 0)}: looks like a card but does not match '**Title** · Badge — text': {text[:90]}"
                )
        k += 1
    out.extend(lines[pos:])
    return out


def fill(html_text: str, store: dict) -> str:
    for key, frag in store.items():
        html_text = html_text.replace(f"<p>{key}</p>", frag).replace(key, frag)
    return html_text


def render_body(page: dict, r: Renderer, stats: Stats, shotlist: list) -> tuple[str, list[dict]]:
    lang = page["lang"]
    t = T[lang]
    sections = split_sections(page["body"])
    shot_counter = [0]
    toc: list[dict] = []
    parts_biz: list[str] = []
    parts_build: list[str] = []
    builder = False
    divider_html = ""
    sec_offset = 0
    for sec in sections:
        lines, found = extract_divider(sec["lines"])
        page["_sec_offset"] = sec_offset + (1 if sec["heading"] else 0)
        store: dict[str, str] = {}
        processed = process_lines(lines, page, r, store, stats, shot_counter, shotlist)
        sec_offset += len(sec["lines"]) + (1 if sec["heading"] else 0)
        inner = fill(r.render("\n".join(processed)), store)
        head = ""
        sid = None
        if sec["heading"]:
            text = sec["heading"][3:]
            m = ID_SUFFIX_RE.search(text)
            sid = m.group(1) if m else slugify(text)
            text = ID_SUFFIX_RE.sub("", text)
            head = f'<h2 data-anchor="{esc(sid)}" tabindex="-1">{r.inline(text)}</h2>'
            toc.append({"id": sid, "text": plain(text), "builder": builder})
        cls = "section"
        if sid:
            cls += f" section--{sid}"
        block = f'<section class="{cls}">{head}{inner}</section>'
        (parts_build if builder else parts_biz).append(block)
        if found:
            builder = True
            divider_html = (
                f'<div class="divider-band" role="separator" aria-label="{esc(t["divider_title"])}">'
                f'<div class="divider-in"><span class="divider-mark" aria-hidden="true">&lt;/&gt;</span>'
                f'<div><p class="divider-title">{esc(t["divider_title"])}</p><p class="divider-sub">{esc(t["divider_sub"])}</p></div></div></div>'
            )
    body = "".join(parts_biz)
    if divider_html:
        body += divider_html + f'<div class="builder-zone">{"".join(parts_build)}</div>'
    else:
        body += "".join(parts_build)
    return body, toc


TRUST_ICONS = [
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4.5 6v5.5c0 4.6 3.1 8.4 7.5 9.5 4.4-1.1 7.5-4.9 7.5-9.5V6z"/><path d="m9 12 2.2 2.2L15.5 10"/></svg>',
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3.5h7l4.5 4.5v12.5H7z"/><path d="M14 3.5V8h4.5"/><path d="M9.5 13h6M9.5 16.5h4"/></svg>',
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="6.5" rx="1.6"/><rect x="4" y="13.5" width="16" height="6.5" rx="1.6"/><path d="M7.5 7.25h.01M7.5 16.75h.01M11 7.25h5M11 16.75h5"/></svg>',
]


def page_link(target: str, links: dict, current: str, lang: str, label: str, cls: str = "") -> str:
    if target == current:
        return f'<a class="{cls}" href="#top" data-local="1">{esc(label)}</a>'
    url = links.get(target)
    if not url:
        return f'<span class="soon {cls}" title="{esc(T[lang]["coming"])}">{esc(label)}</span>'
    return f'<a class="{cls}" href="{esc(url)}#lang={lang}" data-xbase="{esc(url)}" data-xanchor="">{esc(label)}</a>'


def render_hero(page: dict, r: Renderer) -> str:
    lang = page["lang"]
    t = T[lang]
    slug = page["slug"]
    chips = []
    if page["in_agnes"]:
        chips.append(
            f'<span class="where"><span class="where-k">{esc(t["in_agnes"])}</span><span class="where-v">{r.inline(page["in_agnes"])}</span></span>'
        )
    if page["status"]:
        chips.append(badge_html(page["status"]))
    meta = f'<div class="hero-meta">{"".join(chips)}</div>' if chips else ""
    outcome = f'<p class="lead">{r.inline(page["outcome"])}</p>' if page["outcome"] else ""
    req = ""
    if page["requires"]:
        req = f'<div class="req-note"><span class="req-k">{esc(t["requires"])}</span><span class="req-v">{r.inline(page["requires"])}</span></div>'
    if slug == FRONT:
        trust = ""
        if page["trust"]:
            items = []
            for i, item in enumerate(page["trust"]):
                m = re.match(r"^\*\*(.+?)\*\*,?\s*(.*?)\s*(\[[^\]]+\]\([^)]+\))?\s*$", item)
                if m:
                    head, rest, link = m.group(1), m.group(2), m.group(3)
                    rest = rest[0].upper() + rest[1:] if rest else rest
                else:
                    head, rest, link = item, "", None
                    warn(f"{page['file']}: trust point did not match '**Bold**, text [link](slug)': {item[:80]}")
                link_html = f'<p class="trust-link">{r.inline(link)}</p>' if link else ""
                items.append(
                    f'<li class="trust"><span class="trust-ic">{TRUST_ICONS[i % 3]}</span>'
                    f'<p class="trust-h">{r.inline(head)}</p><p class="trust-t">{r.inline(rest)}</p>{link_html}</li>'
                )
            trust = f'<ul class="trusts">{"".join(items)}</ul>'
        return (
            f'<header class="hero hero--front"><div class="hero-in">'
            f'<h1 class="wordmark-h1" data-anchor="top" tabindex="-1">{esc(page["h1"])}<span class="dot" aria-hidden="true">.</span></h1>'
            f'<p class="promise">{r.inline(page["outcome"] or "")}</p>{trust}</div></header>'
        )
    return (
        f'<header class="hero"><div class="hero-in">{meta}'
        f'<h1 data-anchor="top" tabindex="-1">{esc(page["h1"])}</h1>{outcome}{req}</div></header>'
    )


def render_toc(toc: list[dict], lang: str) -> str:
    t = T[lang]
    items = []
    builder_started = False
    for e in toc:
        if e["builder"] and not builder_started:
            builder_started = True
            items.append(f'<li class="toc-sep" aria-hidden="true">{esc(t["builders_toc"])}</li>')
        items.append(
            f'<li><a href="#{esc(e["id"])}" data-local="1" data-toc="{esc(e["id"])}">{esc(e["text"])}</a></li>'
        )
    return (
        f'<nav class="toc" aria-label="{esc(t["toc"])}"><details class="toc-d"><summary>{esc(t["toc"])}</summary>'
        f"<ol>{''.join(items)}</ol></details></nav>"
    )


def render_pane(page: dict, links: dict, stats: Stats, shotlist: list, hidden: bool) -> str:
    lang = page["lang"]
    t = T[lang]
    slug = page["slug"]
    r = Renderer(slug, lang, links)
    hero = render_hero(page, r)
    body, toc = render_body(page, r, stats, shotlist)
    extra_top = ""
    if slug == TECH:
        extra_top = (
            f'<aside class="callout callout--agent"><span class="callout-ic" aria-hidden="true">'
            f'<svg viewBox="0 0 24 24"><path d="M12 4v10m0 0 4-4m-4 4-4-4"/><path d="M5 15v3.5A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5V15"/></svg></span>'
            f'<div><p class="callout-h">{esc(t["load_title"])}</p><p>{t["load_text"]}</p></div></aside>'
        )
    cta = ""
    if slug == FRONT:
        cta = (
            f'<section class="cta-band"><div class="cta-in"><div><p class="eyebrow">{esc(t["cta_eyebrow"])}</p>'
            f'<p class="cta-title">{esc(t["cta_title"])}</p><p class="cta-text">{esc(t["cta_text"])}</p></div>'
            f"{page_link(TECH, links, slug, lang, t['cta_button'] + ' →', 'pill')}</div></section>"
        )
    footer = (
        f'<footer class="foot"><div class="foot-in"><p>{esc(t["footer"])}</p><p class="foot-links">'
        f'{page_link(FRONT, links, slug, lang, t["front"])}<span aria-hidden="true">·</span>'
        f"{page_link(TECH, links, slug, lang, t['tech'])}</p></div></footer>"
    )
    hid = " hidden" if hidden else ""
    return (
        f'<div class="pane" data-pane="{lang}" lang="{lang}"{hid}>{hero}'
        f'<div class="layout">{render_toc(toc, lang)}<main class="main" id="main-{lang}">{extra_top}{body}</main></div>'
        f"{cta}{footer}</div>"
    )


def crumb(page: dict, lang: str) -> str:
    return T[lang]["overview"] if page["slug"] == FRONT else page["h1"]


def build_html(slug: str, en: dict, cs: dict, links: dict, shotlist: list) -> tuple[str, dict]:
    stats = {"en": Stats(), "cs": Stats()}
    pane_en = render_pane(en, links, stats["en"], shotlist, hidden=False)
    pane_cs = render_pane(cs, links, stats["cs"], [], hidden=True)
    css = (ASSETS / "page.css").read_text(encoding="utf-8")
    js = (ASSETS / "page.js").read_text(encoding="utf-8")
    if slug == FRONT:
        wordmark = '<a class="wordmark" href="#top" data-local="1">Agnes<span class="dot">.</span></a>'
    elif links.get(FRONT):
        url = esc(links[FRONT])
        wordmark = f'<a class="wordmark" href="{url}#lang=en" data-xbase="{url}" data-xanchor="">Agnes<span class="dot">.</span></a>'
    else:
        wordmark = '<span class="wordmark">Agnes<span class="dot">.</span></span>'
    crumbs = "".join(
        f'<span class="crumb-page" data-l="{lang}"{" hidden" if lang == "cs" else ""}>{esc(crumb(p, lang))}</span>'
        for lang, p in (("en", en), ("cs", cs))
    )
    titles = {
        "en": f"{en['h1']} · Agnes" if slug != FRONT else "Agnes · Product overview",
        "cs": f"{cs['h1']} · Agnes" if slug != FRONT else "Agnes · Přehled produktu",
    }
    head = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{esc(titles["en"])}</title>
<meta name="description" content="{esc(plain(en["outcome"] or ""))}">
<link rel="stylesheet" href="/_static/fonts/fonts.css">
<style>{css}</style>
</head>
<body>
<div class="page" id="top">
<a class="skip" href="#main" data-local="1"><span data-l="en">{esc(T["en"]["skip"])}</span><span data-l="cs" hidden>{esc(T["cs"]["skip"])}</span></a>
<div class="topbar"><div class="topbar-in">
<nav class="crumbs" aria-label="Breadcrumb">{wordmark}<span class="sep" aria-hidden="true">›</span>{crumbs}</nav>
<div class="lang-switch" role="group" aria-label="{esc(T["en"]["lang_label"])} / {esc(T["cs"]["lang_label"])}">
<button type="button" data-set-lang="en" aria-pressed="true" title="English">EN</button><button type="button" data-set-lang="cs" aria-pressed="false" title="Čeština">CZ</button>
</div></div></div>
{pane_en}
{pane_cs}
</div>
<script>window.__PAGE__ = {json.dumps({"titles": titles, "slug": slug}, ensure_ascii=False)};</script>
<script src="/_static/mermaid.min.js"></script>
<script>{js}</script>
</body>
</html>
"""
    return head, {k: vars(v) for k, v in stats.items()}


def md_special(info: str, fields: dict, lang: str) -> list[str]:
    t = T[lang]
    if info == "diagram":
        d = parse_diagram(dict(fields), "")
        out = [f"**{t['diagram']}: {d['title']}**", ""]
        out += [f"- {a} → {b}" + (f": {l}" if l else "") for a, b, l in d["edges"]]
        if d["caption"]:
            out += ["", f"*{d['caption']}*"]
        return out
    if info == "screenshot":
        out = [f"*Screenshot `{fields.get('path', '')}`: {fields.get('caption', '')}*"]
        return out
    out = [f"**{t['chart']}: {fields.get('title', '')}**", ""]
    out += [f"- {k}: {v}" for k, v in fields.items() if k != "title"]
    return out


def md_link_rewrite(text: str, slug: str, lang: str, links: dict) -> str:
    def repl(m: re.Match) -> str:
        label, href = m.group(1), m.group(2)
        sm = SLUG_LINK_RE.match(href)
        if sm:
            target, anchor = sm.group(1), sm.group(2)
            if target == slug:
                return f"[{label}](#{anchor})" if anchor else label
            url = links.get(target)
            if not url:
                return label
            parts = [p for p in (anchor, f"lang={lang}") if p]
            return f"[{label}]({url}#{'&'.join(parts)})"
        if href.startswith("/"):
            return f"[{label}]({BASE}{href})"
        return m.group(0)

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", repl, text)


def build_md(page: dict, links: dict) -> str:
    lines = page["raw"].rstrip("\n").split("\n")
    out = []
    i = 0
    in_fence = False
    while i < len(lines):
        line = lines[i]
        if is_fence(line) and not in_fence:
            info = line.strip()[3:].strip()
            if info in SPECIAL_FENCES:
                j = i + 1
                while j < len(lines) and not is_fence(lines[j]):
                    j += 1
                out += md_special(info, parse_fields("\n".join(lines[i + 1 : j])), page["lang"])
                i = j + 1
                continue
            in_fence = True
            out.append(line)
            i += 1
            continue
        if is_fence(line) and in_fence:
            in_fence = False
            out.append(line)
            i += 1
            continue
        if not in_fence:
            line = ID_SUFFIX_RE.sub("", line) if HEADING_RE.match(line) else line
            line = md_link_rewrite(line, page["slug"], page["lang"], links)
        out.append(line)
        i += 1
    return "\n".join(out).rstrip() + "\n"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    links = load_links()
    shotlist: list[dict] = []
    report = []
    for slug in SLUGS:
        en_path, cs_path = PAGES / f"{slug}.en.md", PAGES / f"{slug}.cs.md"
        if not en_path.exists() or not cs_path.exists():
            warn(f"{slug}: missing EN or CS source; skipped")
            continue
        en = parse_page(en_path, slug, "en")
        cs = parse_page(cs_path, slug, "cs")
        assign_ids(en, cs)
        html_text, stats = build_html(slug, en, cs, links, shotlist)
        md_text = build_md(en, links) + "\n---\n\n" + build_md(cs, links)
        (OUT / f"{slug}.html").write_text(html_text, encoding="utf-8")
        (OUT / f"{slug}.md").write_text(md_text, encoding="utf-8")
        for lang in ("en", "cs"):
            s = stats[lang]
            for kind in ("diagrams", "screenshots", "cards"):
                if stats["en"][kind] != stats["cs"][kind] and lang == "cs":
                    warn(f"{slug}: {kind} count differs EN {stats['en'][kind]} vs CS {stats['cs'][kind]}")
        report.append((slug, len(html_text.encode()), len(md_text.encode()), stats))
    (OUT / "shotlist.json").write_text(json.dumps(shotlist, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{'slug':26} {'html':>9} {'md':>8}  cards(en/cs) diagrams screenshots code")
    for slug, hsize, msize, st in report:
        e, c = st["en"], st["cs"]
        print(
            f"{slug:26} {hsize / 1024:8.1f}K {msize / 1024:7.1f}K  {e['cards']:>4}/{c['cards']:<4}   "
            f"{e['diagrams']}/{c['diagrams']}      {e['screenshots']}/{c['screenshots']}         {e['code']}/{c['code']}"
        )
    print(f"shotlist: {len(shotlist)} screenshots -> {OUT / 'shotlist.json'}")
    if WARNINGS:
        print(f"\n{len(WARNINGS)} warning(s):")
        for w in dict.fromkeys(WARNINGS):
            print(f"  - {w}")


if __name__ == "__main__":
    main()
