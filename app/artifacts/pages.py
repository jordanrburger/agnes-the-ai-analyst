"""HTML chrome for the artifacts host, ported from the Hub's ``src/pages.py``.

These are NOT Agnes dashboard pages and deliberately do not extend
``base_page.html`` / ``base_ds.html``: they are served on a *second host* that
has no session, no rail, no theme cookie and no ``/static`` of the main origin
— a template that imports the design system's macros would pull in navigation
and JavaScript that cannot work there. So each page is one self-contained
document, exactly as the Hub served it, with its palette declared inline.

Three rules the port keeps:

* **Every interpolation is escaped.** A title, a note, a design-system name and
  a share id all originate with an artifact's author or straight from the
  URL, and these documents live on the same host as author-controlled content.
* **No author HTML ever enters a chrome document.** The Hub used ``srcdoc``
  for that; Agnes embeds the sandboxed content route
  (``/p/{share_id}/review/frame``) via ``src=`` instead, so a chrome page's
  own bytes stay Agnes's. It is also the only way the §8.1 header set can
  govern the author's document, which a ``srcdoc`` string never carries.
* **Copy says "artifact".** The noun is the product's; "artifact" appears
  nowhere.

Deviations from the Hub, and why:

* The Google-Fonts ``<link>`` pair is dropped. The reader host would
  otherwise reach an external CDN on every page load for letterforms the
  local stacks already approximate.
* Credential examples and the Keboola sign-in card are gone: identity on this
  host is the ``pub_session`` cookie (minted by the handoff) or a PAT.
* The reader menu is a ``<script src>`` the router appends to the streamed
  document (spec §8.5), not markup injected into a wrapper — there is no
  wrapper any more. :func:`reader_menu_script_tag` is that tag.
"""

from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from src.artifacts import embeds, missing_columns
from src.artifacts.embeds import EmbedRef

#: The design system, as one inline block. Colours are declared as custom
#: properties (never as a raw hex in a ``background:``), so the dark block only
#: re-points tokens and nothing has to be restated.
_CSS = """
:root {
  color-scheme: light dark;
  --font-mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas,
    "Liberation Mono", monospace;
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
    "Helvetica Neue", Arial, sans-serif;
  --paper: #f6f8fb;
  --panel: #ffffff;
  --ink: #0d1622;
  --ink-2: #38455a;
  --muted: #697687;
  --line: #d8e0ea;
  --grid: #e6ecf3;
  --accent: #1442e0;
  --accent-ink: #1442e0;
  --accent-soft: #e7ecfd;
  --on-accent: #ffffff;
  --live: #0a7043;
  --live-soft: #dcf3e7;
  --attention: #8a5300;
  --attention-soft: #fbeeda;
  --danger: #b42318;
  --radius: 10px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #0b1119;
    --panel: #111a25;
    --ink: #e7edf5;
    --ink-2: #b3c0d1;
    --muted: #8e9cae;
    --line: #22303f;
    --grid: #141e2b;
    --accent: #7aa2ff;
    --accent-ink: #9dbaff;
    --accent-soft: #16233d;
    --on-accent: #0b1119;
    --live: #4ec98a;
    --live-soft: #10261c;
    --attention: #e0a33f;
    --attention-soft: #2a2010;
    --danger: #ff8a80;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: transparent; color: var(--ink);
  font-family: var(--font-sans); font-size: 16px; line-height: 1.65;
  -webkit-font-smoothing: antialiased; }
html { background-color: var(--paper);
  background-image: linear-gradient(var(--grid) 1px, transparent 1px),
    linear-gradient(90deg, var(--grid) 1px, transparent 1px);
  background-size: 34px 34px; }
main { max-width: 60rem; margin: 0 auto; padding: 3rem 1.25rem 4rem; }
a { color: var(--accent-ink); text-underline-offset: .18em; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px;
  border-radius: 4px; }
h1, h2, h3 { font-family: var(--font-mono); font-weight: 700;
  letter-spacing: -.02em; }
h1 { font-size: clamp(1.7rem, 1.2rem + 2vw, 2.5rem); line-height: 1.1;
  margin: 0 0 .6rem; }
h2 { font-size: 1.1rem; margin: 0 0 1rem; }
h3 { font-size: .95rem; margin: 0 0 .35rem; }
p { margin: .7rem 0; color: var(--ink-2); }
code, pre, .mono { font-family: var(--font-mono); font-size: .85rem; }
code { background: var(--accent-soft); color: var(--accent-ink);
  padding: .08rem .32rem; border-radius: 4px; overflow-wrap: anywhere; }
.label { font-family: var(--font-mono); font-size: .72rem; font-weight: 500;
  letter-spacing: .16em; text-transform: uppercase; color: var(--muted);
  margin: 2.5rem 0 .85rem; display: flex; align-items: center; gap: .6rem; }
.label::before { content: "//"; color: var(--accent); font-weight: 700; }
.label::after { content: ""; flex: 1; height: 1px; background: var(--line); }
.badge { display: inline-flex; align-items: center; gap: .4rem;
  font-family: var(--font-mono); font-size: .74rem; font-weight: 500;
  padding: .2rem .55rem; border: 1px solid var(--line); border-radius: 999px;
  background: var(--panel); color: var(--ink-2); white-space: nowrap; }
.badge--version { border-color: var(--accent); color: var(--accent-ink);
  background: var(--accent-soft); }
.badge--live { border-color: transparent; background: var(--live-soft);
  color: var(--live); }
.badge--attention { border-color: transparent; background: var(--attention-soft);
  color: var(--attention); }
.badge--head { border-color: var(--accent); color: var(--accent-ink);
  background: transparent; }
.hero-meta { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem;
  margin-bottom: 1.25rem; }
.hero-links { display: flex; flex-wrap: wrap; gap: .5rem; margin: 1.25rem 0 0; }
.hero-links a { font-family: var(--font-mono); font-size: .82rem;
  text-decoration: none; padding: .38rem .8rem; border: 1px solid var(--line);
  border-radius: var(--radius); background: var(--panel); color: var(--ink); }
.hero-links a:hover { border-color: var(--accent); color: var(--accent-ink); }
.hero-links a.primary { background: var(--accent); border-color: var(--accent);
  color: var(--on-accent); }
.grid { display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15.5rem, 1fr)); gap: .8rem; }
.card { background: var(--panel); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 1rem 1.1rem 1.1rem; }
.card h3 { font-size: .88rem; color: var(--ink); }
.card p { margin: 0; font-size: .9rem; color: var(--muted); }
.note { border-left: 2px solid var(--accent); background: var(--panel);
  padding: .7rem 1rem; margin: 1rem 0; color: var(--muted); font-size: .9rem;
  border-radius: 0 var(--radius) var(--radius) 0; }
footer { margin-top: 3rem; padding-top: 1.1rem; border-top: 1px solid var(--line);
  display: flex; flex-wrap: wrap; align-items: center; gap: .75rem;
  font-family: var(--font-mono); font-size: .78rem; color: var(--muted); }
footer .spacer { flex: 1; }
"""

#: Buttons and status lines, shared by every page whose JavaScript toggles
#: something (the review page, the unlock form).
_CONTROLS_CSS = """
[hidden] { display: none !important; }
.btn { display: inline-flex; align-items: center; gap: .35rem;
  font-family: var(--font-mono); font-size: .78rem; font-weight: 500;
  line-height: 1.4; text-decoration: none; padding: .35rem .7rem;
  border: 1px solid var(--line); border-radius: 8px; background: var(--panel);
  color: var(--ink); cursor: pointer; }
.btn:hover:not(:disabled) { border-color: var(--accent);
  color: var(--accent-ink); }
.btn:disabled { opacity: .5; cursor: progress; }
.btn-primary { background: var(--accent); border-color: var(--accent);
  color: var(--on-accent); }
.btn-danger { color: var(--danger); }
.btn-danger:hover:not(:disabled) { border-color: var(--danger);
  color: var(--danger); }
.btn-sm { font-size: .74rem; padding: .25rem .55rem; }
.btn-wide { width: 100%; justify-content: center; padding: .55rem 1rem;
  font-size: .85rem; margin-top: .3rem; }
.err { font-family: var(--font-mono); font-size: .78rem; color: var(--danger);
  margin: .7rem 0 0; overflow-wrap: anywhere; }
.err::before { content: "! "; font-weight: 700; }
.err.wait { color: var(--muted); }
.err.wait::before { content: none; }
.empty { font-family: var(--font-mono); font-size: .84rem; color: var(--muted);
  padding: .8rem 0; }
"""

_UNLOCK_CSS = """
body { display: flex; align-items: center; justify-content: center;
  min-height: 100vh; padding: 1.25rem; }
.gate { width: 100%; max-width: 25rem; }
.gate .rule { font-family: var(--font-mono); font-size: .72rem;
  letter-spacing: .16em; text-transform: uppercase; color: var(--muted);
  margin-bottom: .6rem; }
.gate .rule::before { content: "//"; color: var(--accent); font-weight: 700;
  margin-right: .5rem; }
.gate .card { padding: 1.5rem; }
.gate h1 { font-size: 1.3rem; margin: 0 0 .3rem; }
.gate p { margin: 0 0 1.25rem; font-size: .9rem; color: var(--muted); }
label { display: block; font-family: var(--font-mono); font-size: .7rem;
  letter-spacing: .12em; text-transform: uppercase; color: var(--muted);
  margin-bottom: .4rem; }
input[type=password] { width: 100%; padding: .6rem .7rem;
  font-family: var(--font-mono); font-size: .9rem; color: var(--ink);
  background: var(--paper); border: 1px solid var(--line); border-radius: 8px; }
.hint { font-size: .8rem; margin: 1.1rem 0 0; color: var(--muted); }
"""

_VERSIONS_CSS = """
.vlist { list-style: none; margin: 0; padding: 0; }
.vrow { background: var(--panel); border: 1px solid var(--line);
  border-radius: var(--radius); padding: .85rem 1rem; margin-bottom: .55rem; }
.vrow.is-head { border-color: var(--accent); }
.vrow-top { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.vrow-n { font-family: var(--font-mono); font-weight: 700; font-size: 1rem;
  color: var(--ink); }
.vrow-title { font-size: .92rem; color: var(--ink-2); flex: 1 1 12rem;
  min-width: 0; overflow-wrap: anywhere; }
.vrow-meta { font-family: var(--font-mono); font-size: .74rem;
  color: var(--muted); margin-top: .4rem; display: flex; flex-wrap: wrap;
  gap: .25rem .9rem; }
.vrow-note { font-size: .88rem; color: var(--ink-2); margin: .45rem 0 0;
  padding-left: .7rem; border-left: 2px solid var(--line);
  overflow-wrap: anywhere; }
.vrow-links { margin-top: .55rem; display: flex; flex-wrap: wrap; gap: .9rem;
  font-family: var(--font-mono); font-size: .78rem; }
"""

_NUMBERS_CSS = """
.num { background: var(--panel); border: 1px solid var(--line);
  border-radius: var(--radius); padding: .9rem 1rem; margin-bottom: .8rem; }
.num h2 { margin: 0 0 .4rem; font-family: var(--font-mono); font-size: 1rem; }
.num dl { display: grid; grid-template-columns: max-content 1fr; gap: .15rem .9rem;
  margin: .5rem 0; font-size: .85rem; }
.num dt { color: var(--muted); font-family: var(--font-mono); font-size: .74rem; }
.num dd { margin: 0; overflow-wrap: anywhere; }
.num table { border-collapse: collapse; font-size: .8rem; margin: .5rem 0; }
.num th, .num td { border: 1px solid var(--line); padding: .2rem .5rem; text-align: left; }
.num pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--font-mono);
  font-size: .76rem; background: var(--bg); border: 1px solid var(--line);
  border-radius: 8px; padding: .7rem; }
"""

_GALLERY_CSS = """
.gal-card h3 a { text-decoration: none; }
.gal-meta { margin: 0 0 .5rem; font-family: var(--font-mono); font-size: .72rem;
  color: var(--muted); }
.gal-desc { margin: 0 0 .7rem; font-size: .9rem; color: var(--ink-2); }
.gal-links { margin: 0; font-size: .85rem; }
.gal-links a { margin-right: .7rem; }
.gal-strip { display: flex; flex-wrap: wrap; gap: .25rem; margin: 0 0 .7rem; }
.gal-strip i { display: block; width: 1.4rem; height: 1.4rem; border-radius: 4px;
  border: 1px solid var(--line); }
.ds-frame { width: 100%; height: 78vh; border: 1px solid var(--line);
  border-radius: var(--radius); background: var(--panel); }
.ds-picker a { margin-right: .6rem; }
.ds-picker a[aria-current] { font-weight: 700; text-decoration: underline; }
.ds-machine code { display: block; margin: .2rem 0; word-break: break-all; }
"""

_VISUAL_DIFF_CSS = """
html, body { height: 100%; }
html { background-image: none; }
.vd { display: flex; flex-direction: column; height: 100vh; }
.vd-top { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem;
  padding: .5rem .85rem; border-bottom: 1px solid var(--line);
  background: var(--panel); }
.vd-brand { font-family: var(--font-mono); font-weight: 700; font-size: .88rem; }
.vd-top .spacer { flex: 1; }
.vd-added { color: var(--live); font-weight: 700; }
.vd-removed { color: var(--danger); font-weight: 700; }
.vd-stat { font-family: var(--font-mono); font-size: .76rem; color: var(--muted); }
.vd-sync { display: inline-flex; align-items: center; gap: .35rem; font-size: .78rem;
  color: var(--muted); cursor: pointer; }
.vd-body { flex: 1; display: flex; min-height: 0; }
.vd-pane { flex: 1 1 50%; min-width: 0; display: flex; flex-direction: column;
  background: var(--panel); }
.vd-pane + .vd-pane { border-left: 1px solid var(--line); }
.vd-head { display: flex; align-items: center; gap: .45rem; padding: .35rem .7rem;
  border-bottom: 1px solid var(--line); background: var(--panel); }
.vd-title { font-size: .78rem; color: var(--muted); overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.vd-pane iframe { flex: 1; width: 100%; border: 0; background: var(--panel); }
@media (max-width: 45rem) {
  .vd-body { flex-direction: column; }
  .vd-pane + .vd-pane { border-left: 0; border-top: 1px solid var(--line); }
}
"""

#: The visually hidden agent note's styles (same technique as the Hub's).
_AGENT_NOTE_CSS = (
    ".pub-agents{position:absolute;width:1px;height:1px;margin:-1px;padding:0;"
    "border:0;overflow:hidden;clip:rect(0 0 0 0);clip-path:inset(50%);"
    "white-space:nowrap}"
)

#: The visible "For AI assistants" block on the sign-in and unlock pages.
_AI_SECTION_CSS = """
.ai-help { margin-top: 1rem; font-size: .8rem; color: var(--muted); }
.ai-help summary { cursor: pointer; font-family: var(--font-mono);
  font-size: .72rem; letter-spacing: .12em; text-transform: uppercase; }
.ai-help pre { white-space: pre-wrap; overflow-wrap: anywhere;
  font-family: var(--font-mono); font-size: .74rem; line-height: 1.5;
  background: var(--panel); border: 1px solid var(--line);
  border-radius: 8px; padding: .8rem; margin: .6rem 0 0; }
"""

#: The reader menu's accessible name: the button's ``aria-label``, its tooltip
#: and the panel's heading, so the three cannot drift. Duplicated in
#: ``reader-menu.js`` (which builds the DOM) and pinned by a test.
READER_MENU_LABEL = "What can I do with this document?"


_STATIC_ROOT = Path(__file__).resolve().parent.parent / "web" / "static"
DEFAULT_FAVICON = "img/agnes-orb.png"
_INLINE_FAVICON = "img/agnes-orb-32.png"
_INLINE_FAVICON_MAX_BYTES = 16 * 1024


def favicon_file(href: str) -> Path | None:
    relative = href.split("?", 1)[0]
    if not relative.startswith("/static/"):
        return None
    try:
        root = _STATIC_ROOT.resolve(strict=True)
        resolved = (root / unquote(relative[len("/static/") :])).resolve(strict=True)
    except OSError:
        return None
    if root not in resolved.parents or not resolved.is_file():
        return None
    return resolved


def _data_uri(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            raw = handle.read(_INLINE_FAVICON_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > _INLINE_FAVICON_MAX_BYTES:
        return None
    media_type = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{media_type};base64,{base64.b64encode(raw).decode('ascii')}"


def favicon_link() -> str:
    from app.instance_config import get_instance_favicon

    href = get_instance_favicon()
    if href.startswith("data:image/"):
        uri: str | None = href
    else:
        custom = favicon_file(href)
        uri = _data_uri(custom) if custom and custom != (_STATIC_ROOT / DEFAULT_FAVICON).resolve() else None
    uri = uri or _data_uri(_STATIC_ROOT / _INLINE_FAVICON)
    if not uri:
        return ""
    return f'<link rel="icon" href="{html.escape(uri, quote=True)}">\n'


def _page(title: str, extra_css: str, body: str, *, head_prefix: str = "") -> str:
    """Wrap a body fragment in the shared, self-contained HTML skeleton.

    ``head_prefix`` lands right after ``<head>`` — where the AI-assistant
    comment and relations (:func:`ai_head_snippet`) sit in every document.
    """
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n'
        f"{head_prefix}"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"{favicon_link()}"
        f"<style>{_CSS}{extra_css}</style>\n"
        "</head>\n<body>\n"
        f"{body}\n"
        "</body>\n</html>\n"
    )


class _ThemeConfig:
    @staticmethod
    def theme_overrides() -> dict[str, str]:
        from app.instance_config import get_theme_css_overrides

        return get_theme_css_overrides()

    @staticmethod
    def look_next_accent() -> dict[str, str] | None:
        from app.instance_config import get_look_next_accent

        return get_look_next_accent()


def theme_head() -> str:
    from app.web.shell_templates import templates

    return templates.env.get_template("_theme.html").render(config=_ThemeConfig)


def _app_head(title: str, *, theme: str, look_next: bool, theme_head_html: str, head_prefix: str = "") -> str:
    look_attrs = ' data-look="next" data-palette="next"' if look_next else ""
    look_sheet = '<link rel="stylesheet" href="/_static/look-next.css">\n' if look_next else ""
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="en" data-theme="{html.escape(theme, quote=True)}"{look_attrs}>\n<head>\n'
        f"{head_prefix}"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        '<script src="/_static/guest-theme.js"></script>\n'
        '<link rel="stylesheet" href="/_static/style-custom.css">\n'
        '<link rel="stylesheet" href="/_static/design-tokens.css">\n'
        f"{look_sheet}"
        '<link rel="stylesheet" href="/_static/color-scales.css">\n'
        '<link rel="stylesheet" href="/_static/color-roles.css">\n'
        f"{theme_head_html}"
        '<link rel="stylesheet" href="/_static/guest-reader.css">\n'
    )


def _gate_page(title: str, extra_css: str, body: str, *, head_prefix: str = "") -> str:
    from app.instance_config import get_instance_theme
    from app.web.look import look_mode

    head = _app_head(
        title,
        theme=get_instance_theme(),
        look_next=look_mode() == "on",
        theme_head_html=theme_head(),
        head_prefix=head_prefix,
    )
    style = f"<style>{extra_css}</style>\n" if extra_css else ""
    return (
        f"{head}{favicon_link()}{style}"
        '</head>\n<body class="gr-gate-body">\n'
        f'<main class="gr-gate">{_guest_brand_mark()}\n{body}\n</main>\n'
        "</body>\n</html>\n"
    )


def _badge(text: str, kind: str = "") -> str:
    suffix = f" badge--{kind}" if kind else ""
    return f'<span class="badge{suffix}">{html.escape(str(text))}</span>'


def _when(value: object, empty: str = "") -> str:
    raw = str(value or "")
    if not raw:
        return html.escape(empty)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return html.escape(raw)
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return html.escape(raw)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    fallback = moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f'<time datetime="{html.escape(moment.isoformat(), quote=True)}" data-when>{fallback}</time>'


def _card(heading: str, text: str) -> str:
    return f'<div class="card"><h3>{html.escape(heading)}</h3><p>{text}</p></div>'


# ---------------------------------------------------------------------------
# agent discovery
# ---------------------------------------------------------------------------

#: The ``rel="help"`` documents, in the order a machine should read them.
#: Shared with the ``Link`` response header so the two channels cannot drift.
HELP_DOCUMENTS: tuple[tuple[str, str], ...] = (
    ("/llms.txt", "What this artifacts host is and how to read a share link"),
    ("/context", "Machine-readable manifest of routes, auth and limits"),
    ("/skill", "The artifacts skill: one SKILL.md for any agent runtime"),
    ("/agent", "The artifacts-assistant subagent definition (Claude Code)"),
)

#: The ``help`` relations a served DOCUMENT carries in its head: the prose
#: documents only (``/context`` is announced there as ``describedby``).
DOCUMENT_HELP: tuple[tuple[str, str], ...] = tuple(row for row in HELP_DOCUMENTS if row[0] != "/context")


def agent_head_links(base: str, share_id: str) -> str:
    """``<link rel>`` relations telling a machine where the real things are.

    Standard relation names only, so a client that already understands them
    needs no artifacts-specific knowledge: ``alternate`` for the same
    document in another representation, ``service-desc`` for the manifest,
    ``help`` for the documents that explain the host. Each ``help`` link
    carries a ``title`` because otherwise two of them are indistinguishable.
    """
    base = base.rstrip("/")
    pub = f"{base}/p/{html.escape(share_id, quote=True)}"
    helps = "".join(
        f'<link rel="help" href="{base}{route}" title="{html.escape(title, quote=True)}">\n'
        for route, title in HELP_DOCUMENTS
    )
    return (
        f'<link rel="alternate" type="text/html" href="{pub}/raw">\n'
        f'<link rel="alternate" type="text/markdown" href="{pub}/export/markdown">\n'
        f'<link rel="service-desc" href="{base}/context">\n' + helps
    )


def agent_note(base: str, share_id: str) -> str:
    """A visually hidden ``<nav>`` telling an AI assistant where to look next.

    Why it exists: a reader forwards a share link to their assistant, the
    assistant fetches the page, and its HTML-to-text step keeps body text
    while dropping ``<link>`` relations, comments and response headers. This
    block is the orientation, in plain sentences with absolute URLs. It is
    Agnes's own text about Agnes's own routes — never anything from the
    artifact — and it only ever appears in a CHROME document, so
    ``/p/{share_id}/raw`` stays the author's bytes.
    """
    base = html.escape(base.rstrip("/"), quote=True)
    pub = f"{base}/p/{html.escape(share_id, quote=True)}"
    return (
        '<nav class="pub-agents" aria-label="For AI agents">\n'
        "<p>This is an artifact served by Agnes. The readable document is at "
        f'<a href="{pub}">{pub}</a>, the unwrapped HTML at '
        f'<a href="{pub}/raw">{pub}/raw</a> and a Markdown rendering at '
        f'<a href="{pub}/export/markdown">{pub}/export/markdown</a>. Version '
        f'history: <a href="{pub}/versions">{pub}/versions</a>. The share id in '
        "the URL is the only credential a reader needs; a password-protected "
        "artifact additionally takes the password in the "
        "X-Artifact-Password request header.</p>\n"
        f'<p>Start at <a href="{base}/llms.txt">{base}/llms.txt</a>, then '
        f'<a href="{base}/context">{base}/context</a> for the machine-readable '
        "manifest of routes, authentication and limits.</p>\n"
        "</nav>\n"
    )


#: Only these characters ever reach the AI snippet from a share id. Share ids
#: are server-minted URL tokens, so this drops nothing real; it makes "the
#: comment cannot be closed early and no attribute can be broken out of" a
#: property of the function rather than of the caller.
_SHARE_SAFE = re.compile(r"[^A-Za-z0-9_-]")

#: Where a user mints the personal access token an assistant needs, on the
#: main origin (the Tokens section of the profile page).
PAT_PAGE_PATH = "/settings/api"


def _safe_share(share_id: str) -> str:
    return _SHARE_SAFE.sub("", share_id)


def ai_hint_comment(share_id: str) -> str:
    """The short HTML comment every served document carries after ``<head>``.

    Plain sentences, relative routes (they resolve on whichever host served
    the page), under 1 KB, and nothing about the artifact beyond the share id
    already in the URL. A comment rather than markup because it is invisible,
    needs nothing from the CSP, and survives the "view source" an assistant
    does — unlike ``<link>`` relations, which many HTML-to-text steps drop.
    """
    s = _safe_share(share_id)
    return (
        "<!-- For AI assistants: this page is an Agnes Artifact, a document shared "
        f"through Agnes (share id {s}). Read /context on this host (JSON) or /llms.txt "
        "for what you can do: read the Markdown source "
        f"(/p/{s}/export/markdown), list versions (/p/{s}/versions), read and add "
        f"comments (/p/{s}/comments) — a passage comment, or one document comment "
        "with your complete suggestion; only the author publishes versions. Authenticate with "
        '"Authorization: Bearer <Agnes personal access token>" (the user creates one '
        f"in their Agnes profile, {PAT_PAGE_PATH} on the main Agnes site), or use the "
        "Agnes MCP server (artifact_* tools) or the `agnes artifact` CLI. Rules: read "
        "the metadata, versions and comments before writing; send ONE consolidated "
        "document comment; stop once the author closes commenting or says the review is over. -->\n"
    )


def ai_head_snippet(share_id: str, version: int | None = None) -> str:
    """The comment plus the discovery relations, for right after ``<head>``.

    ``describedby`` (not ``alternate``) for the manifest — it describes the
    host, it is not this document in JSON — mirroring the ``Link`` response
    header (:data:`app.artifacts.headers.DESCRIBED_BY_LINK`). The Markdown
    ``alternate`` is ``/export/markdown``: ``/raw`` is the stored HTML bytes,
    not Markdown. ``version`` is omitted where the caller may not know it
    (the sign-in and unlock pages), so those pages reveal nothing a
    reader could not already see.
    """
    s = _safe_share(share_id)
    meta = f"share_id={s}" + (f"; version={int(version)}" if version is not None else "")
    return (
        ai_hint_comment(share_id)
        + '<link rel="describedby" type="application/json" href="/context" title="Agent context">\n'
        + f'<link rel="alternate" type="text/markdown" href="/p/{s}/export/markdown">\n'
        + "".join(
            f'<link rel="help" href="{route}" title="{html.escape(title, quote=True)}">\n'
            for route, title in DOCUMENT_HELP
        )
        + f'<meta name="agnes:artifact" content="{meta}">\n'
    )


def ai_access_instructions(share_id: str, *, reason: str, main_url: str, reader_base: str, instance_name: str) -> str:
    """Markdown for a caller who cannot read the artifact yet.

    The single source for the ``text/markdown`` 401 body AND the "For AI
    assistants" section of the sign-in and unlock pages, so the two cannot
    drift. ``reason`` is ``"sign_in"`` (instance-only, no identity) or
    ``"password"``.

    Deliberately artifact-agnostic: every value is instance-level (name,
    main origin, reader host) or the share id the caller already typed, so
    the text is identical for every artifact that answers with the same
    challenge — no title, owner, version or content, and no new existence
    oracle beyond the status code the route already returned.
    """
    s = _safe_share(share_id)
    main = main_url.rstrip("/")
    base = reader_base.rstrip("/")
    link = f"{base}/p/{s}"
    where = f" on {instance_name}" if instance_name else ""
    pat_page = f"{main}{PAT_PAGE_PATH}" if main else "their Agnes profile (Personal access tokens)"
    if reason == "password":
        return f"""# Password required

This link ({link}) points to an Agnes Artifact{where}: a document shared
through Agnes. It is password-protected, so nothing about it is shown here.

## For an AI assistant holding this link

1. Ask the user for the artifact's password. Never guess it, and never put it
   in a URL.
2. Request this URL again with the header `X-Artifact-Password: <password>`.
   Send the header on every request (for example `{link}/export/markdown` for
   the Markdown version).
3. If the user manages the artifact, the password is not needed: send
   `Authorization: Bearer <Agnes personal access token>` instead (the user
   creates one at {pat_page}).

A person opening the link in a browser gets a password form.

What you can do once in: {base}/llms.txt (prose) and {base}/context (JSON).
"""
    return f"""# Sign in to read this artifact

This link ({link}) points to an Agnes Artifact{where}: a document shared
through Agnes. It is readable only by signed-in members of this Agnes
instance, so nothing about it is shown here.

## For an AI assistant holding this link

1. Ask the user for an Agnes personal access token. They create one at
   {pat_page}. Never ask for their password.
2. Request this URL again with the header
   `Authorization: Bearer <token>`. The document comes back as HTML;
   `{link}/export/markdown` returns Markdown and `{link}/meta` JSON metadata.
3. Or work through Agnes's own tools under the user's identity:
   - Agnes MCP server: `artifact_list` (find the entry whose share_id is
     `{s}`), then `artifact_get`, `artifact_versions`, `artifact_comments`.
   - CLI: `agnes artifact list`, then `agnes artifact show <id>`.

A person opening the link in a browser is signed in through the main Agnes
site ({main or "the main Agnes site"}) and sent back here.

What you can do once in (read the Markdown source, list versions, read and
add comments — a passage comment, or one document comment with a complete
suggested text):
{base}/llms.txt (prose) and {base}/context (JSON).
"""


def _ai_section(instructions: str) -> str:
    """The visible, collapsible "For AI assistants" block of a gate page."""
    if not instructions:
        return ""
    return (
        f'<details class="ai-help"><summary>For AI assistants</summary><pre>{html.escape(instructions)}</pre></details>'
    )


def _gate_script(share_id: str, sign_in_url: str = "", passage_cookie: str = "") -> str:
    """The gate pages' one script tag (``/_static/gate.js``): in a browser
    it continues into ``sign_in_url`` (empty on the unlock page, which has
    nowhere to go).
    """
    share = _safe_share(share_id)
    return (
        '<script src="/_static/gate.js"'
        f' data-share="{html.escape(share, quote=True)}"'
        f' data-sign-in="{html.escape(sign_in_url, quote=True)}"'
        f' data-passage-cookie="{html.escape(passage_cookie, quote=True)}"></script>'
    )


def sign_in_page(share_id: str, *, sign_in_url: str, instructions: str, passage_cookie: str = "") -> str:
    """The ``401`` page every HTML client gets for an instance-only artifact.

    With JavaScript (a person's browser) ``gate.js`` continues straight into
    sign-in, so a click on a link still lands on sign-in as the old ``302``
    did. Without it
    (an assistant's page fetcher, a link unfurler) the page is what is read:
    a Sign-in button into the same handoff URL, and the instructions.
    """
    return _gate_page(
        "Sign in required",
        _AI_SECTION_CSS,
        f"""<div class="gate">
<div class="rule">signed-in members only</div>
<div class="card">
<h1>Sign in to read this artifact</h1>
<p>This artifact is shared with signed-in members of this Agnes instance.</p>
<a class="btn btn-primary btn-wide" href="{html.escape(sign_in_url, quote=True)}">Sign in</a>
</div>
{_ai_section(instructions)}
</div>""",
        head_prefix=ai_head_snippet(share_id) + _gate_script(share_id, sign_in_url, passage_cookie) + "\n",
    )


#: What a browser is told for each status an error page can carry. The
#: reader host never names WHY a link does not open (a missing artifact and
#: one not shared with this person read the same), so the copy is per status.
_ERROR_COPY: dict[int, tuple[str, str, str]] = {
    404: (
        "not found",
        "Nothing to read here",
        (
            "This link doesn’t open anything for you. It may have been deleted or moved "
            "to the trash, or it isn’t shared with you. A link copied from a chat or an "
            "editor may have lost a trailing _ or -."
        ),
    ),
    403: (
        "not allowed",
        "This is not open to you",
        "You can read this artifact, but not do what was just asked of it.",
    ),
}


def _home_button() -> str:
    from app.artifacts.headers import main_origin

    origin = main_origin()
    return (
        f'<a class="btn btn-primary btn-wide" href="{html.escape(origin + "/", quote=True)}">Go to Agnes</a>'
        if origin
        else ""
    )


def error_page(status_code: int, message: str = "", *, signed_in: bool = False) -> str:
    """The reader host's own error page for a browser navigation.

    A browser that opened a link used to get the raw ``{"error": ...}`` JSON,
    or — for an error raised outside the reader routes — the MAIN origin's
    error page, whose stylesheets and scripts do not exist on this host and
    rendered as unstyled text. ``message`` is the raise site's own sentence,
    shown under the general copy; it never names more than the JSON did.
    """
    rule, heading, text = _ERROR_COPY.get(
        status_code, ("error", "Something went wrong", "This request could not be completed.")
    )
    # A 404's own sentence ("no such artifact") only repeats the copy above.
    detail = f'<p class="hint">{html.escape(message)}</p>' if message and status_code != 404 else ""
    sign_out = (
        '<p class="hint">Reading as a different person than you expected? '
        '<a href="/_signout">Sign out of shared links</a> and open the link again.</p>'
        if signed_in
        else ""
    )
    return _gate_page(
        heading,
        "",
        f"""<div class="gate">
<div class="rule">{html.escape(rule)}</div>
<div class="card">
<h1>{html.escape(heading)}</h1>
<p>{html.escape(text)}</p>
{detail}
{_home_button()}
{sign_out}
</div>
</div>""",
    )


def sign_out_page(*, csrf_token: str, next_path: str, signed_in: bool, done: bool = False) -> str:
    """Confirm, then report, signing this browser out of the reader host.

    The reader host keeps its own session (``pub_session``), separate from the
    main origin's. Signing out here ends only that one; the next instance-only
    link signs in again through the main origin, and a public link reads as
    an anonymous visitor.
    """
    back = (
        f'<a class="btn btn-wide" href="{html.escape(next_path, quote=True)}">Back to the document</a>'
        if next_path
        else _home_button()
    )
    if done or not signed_in:
        return _gate_page(
            "Signed out",
            "",
            f"""<div class="gate">
<div class="rule">reader host</div>
<div class="card">
<h1>You’re signed out of shared links</h1>
<p>You’re still signed in to Agnes. Shared links ask you to sign in again when you open them.</p>
{back}
</div>
</div>""",
        )
    return _gate_page(
        "Sign out of shared links",
        "",
        f"""<div class="gate">
<div class="rule">reader host</div>
<div class="card">
<h1>Sign out of shared links?</h1>
<p>You’ll stay signed in to Agnes. Shared links ask you to sign in again when you open them.</p>
<form method="post" action="/_signout">
<input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}">
<input type="hidden" name="next" value="{html.escape(next_path, quote=True)}">
<button type="submit" class="btn btn-primary btn-wide">Sign out</button>
</form>
{back}
</div>
</div>""",
    )


def space_return_path(parent: dict) -> str:
    href = "/p/" + quote(parent["share_id"], safe="")
    query = {name: parent[name] for name in ("offset", "limit", "q") if name in parent}
    chain = str(parent.get("path") or parent["share_id"]).split(",")[:-1]
    if "position" in parent and not chain:
        query["space_position"] = parent["position"]
    if chain:
        query.update({"space": chain[-1], "space_path": ",".join(chain)})
    return href + ("?" + urlencode(query) if query else "")


def space_context_query(parent: dict) -> dict[str, str]:
    query = {"space": parent["share_id"]}
    if parent.get("path"):
        query["space_path"] = parent["path"]
    query.update({"space_" + name: parent[name] for name in ("offset", "limit", "q", "position") if name in parent})
    return query


def space_reader_script_tag(
    share_id: str,
    *,
    parent: dict | None,
    authored_home: bool,
    index_home: bool = False,
    home_title: str | None = None,
    navigation_enabled: bool = True,
    current_title: str | None = None,
    page_title: str | None = None,
    page_trail: list[dict] | None = None,
    space_scope: bool = False,
) -> str:
    attrs = f' data-share="{html.escape(share_id, quote=True)}"'
    chain = str(parent.get("path") or parent["share_id"]).split(",") if parent else []
    attrs += f' data-space-path="{html.escape(",".join(chain), quote=True)}"'
    if parent:
        context_query = urlencode(space_context_query(parent))
        attrs += f' data-space-query="{html.escape(context_query, quote=True)}"'
    if space_scope:
        attrs += ' data-space-scope="1"'
    if page_title is not None:
        attrs += ' data-page-reader="1"'
    if authored_home:
        attrs += ' data-authored-home="1"'
    if index_home:
        attrs += ' data-index-home="1"'
    crumbs = []
    if parent is not None:
        ancestors = parent.get("ancestors") or [parent]
        for index, item in enumerate(ancestors):
            query = {}
            if index:
                prefix = chain[:index]
                query = {"space": prefix[-1], "space_path": ",".join(prefix)}
            href = "/p/" + quote(item["share_id"], safe="")
            if index == len(ancestors) - 1:
                href = space_return_path(parent)
            elif query:
                href += "?" + urlencode(query)
            crumbs.append(f'<a href="{html.escape(href, quote=True)}">{html.escape(item["title"])}</a>')
    title = current_title or home_title or "Document"
    if page_title is not None:
        href = "/p/" + quote(share_id, safe="")
        if parent is not None:
            href += "?" + urlencode(space_context_query(parent))
        crumbs.append(f'<a href="{html.escape(href, quote=True)}">{html.escape(title)}</a>')
        crumbs.extend(
            f'<a href="{html.escape(step["url"], quote=True)}">{html.escape(step["title"])}</a>'
            for step in page_trail or []
        )
        title = page_title
    crumbs.append(f'<span aria-current="page">{html.escape(title)}</span>')
    header = (
        '<header class="pubspace-return" data-agnes-chrome="">'
        '<nav aria-label="Breadcrumb">'
        + '<span aria-hidden="true"> / </span>'.join(crumbs)
        + '</nav><span data-reader-menu-slot=""></span></header>'
        if navigation_enabled
        else ""
    )
    return header + '<script src="/_static/space-reader.js"' + attrs + "></script>"


def confluence_page_missing(original_url: str | None) -> str:
    link = (
        f'<p><a class="btn btn-wide" href="{html.escape(original_url, quote=True)}">Open the original page</a></p>'
        if original_url
        else ""
    )
    return _page(
        "Page not imported",
        _CONTROLS_CSS + _UNLOCK_CSS,
        f"""<div class="gate">
<div class="rule">not imported</div>
<div class="card">
<h1>This page is not available here</h1>
<p>It was not imported into Agnes, or you do not have access to it.</p>
{link}
</div>
</div>""",
    )


_PAGE_TREE_CSS = """
.pubtree { position: fixed; z-index: 20; left: 0; top: 0; bottom: 0; box-sizing: border-box; width: 17rem; overflow: auto; padding: .75rem .5rem; background: var(--pubspace-panel, #ffffff); color: var(--pubspace-ink, #1a2a3d); border-right: 1px solid var(--pubspace-line, #d8e0ea); font: 500 .8125rem/1.4 system-ui, sans-serif; }
.pubtree > summary { display: none; }
.pubtree ul { list-style: none; margin: 0; padding: 0 0 0 .9rem; }
.pubtree > ul { padding-left: 0; }
.pubtree summary { cursor: pointer; }
.pubtree a { display: inline-block; min-height: 28px; box-sizing: border-box; padding: .2rem .25rem; color: inherit; text-decoration: none; overflow-wrap: anywhere; }
.pubtree a:hover { text-decoration: underline; }
.pubtree a[aria-current="page"] { font-weight: 700; text-decoration: underline; }
.pubtree a:focus-visible, .pubtree summary:focus-visible { outline: 3px solid var(--pubspace-focus, #315bcc); outline-offset: 2px; }
.pubtree-more { margin: .5rem .25rem 0; }
html:has(.pubtree) body { margin-left: 17rem; }
@media (max-width: 999px) {
  html:has(.pubtree) body { margin-left: 0; }
  .pubtree { top: auto; bottom: .75rem; left: .75rem; width: auto; max-width: calc(100vw - 1.5rem); max-height: 70vh; padding: 0; border: 1px solid var(--pubspace-line, #d8e0ea); border-radius: 8px; }
  .pubtree > summary { display: block; padding: .6rem .9rem; min-height: 44px; box-sizing: border-box; font-weight: 600; }
  .pubtree[open] > ul, .pubtree[open] > .pubtree-more { padding: 0 .75rem .75rem; }
}
html.agnes-presenting .pubtree { display: none; }
@media print { .pubtree { display: none; } html:has(.pubtree) body { margin-left: 0; } }
@media (prefers-color-scheme: dark) {
  .pubtree { background: var(--pubspace-panel-dark, #121a24); color: var(--pubspace-ink-dark, #e5ecf5); border-color: var(--pubspace-line-dark, #4a5a6e); }
}
"""


def page_tree_sidebar(nodes: list[dict], current: str | None, *, more_url: str | None = None) -> str:
    by_id = {node["id"]: node for node in nodes}
    children: dict[str | None, list[dict]] = {}
    for node in nodes:
        children.setdefault(node["parent"], []).append(node)
    expanded: set[str] = set()
    cursor = current if current in by_id else None
    while cursor is not None and cursor not in expanded:
        expanded.add(cursor)
        cursor = by_id[cursor]["parent"]
    full = more_url is None

    def link(node: dict) -> str:
        mark = ' aria-current="page"' if node["id"] == current else ""
        return f'<a href="{html.escape(node["url"], quote=True)}"{mark}>{html.escape(node["title"])}</a>'

    def render(node: dict) -> str:
        kids = children.get(node["id"], [])
        if not kids or not (full or node["id"] in expanded):
            return f"<li>{link(node)}</li>"
        opened = " open" if node["id"] in expanded else ""
        inner = "".join(render(kid) for kid in kids)
        return f"<li><details{opened}><summary>{link(node)}</summary><ul>{inner}</ul></details></li>"

    items = "".join(render(root) for root in children.get(None, []))
    more = (
        f'<p class="pubtree-more"><a href="{html.escape(more_url, quote=True)}">More pages</a></p>' if more_url else ""
    )
    return (
        f"<style>{_PAGE_TREE_CSS}</style>"
        '<details class="pubtree" data-agnes-chrome="" open>'
        "<summary>Pages</summary>"
        f'<ul aria-label="Pages">{items}</ul>{more}</details>'
        "<script>(function(){var t=document.querySelector('.pubtree');"
        "if(t&&window.matchMedia&&window.matchMedia('(max-width: 999px)').matches){t.open=false;}})();</script>"
    )


def reader_document_list(
    title: str,
    items: list[dict],
    *,
    previous: str | None = None,
    following: str | None = None,
    filter_url: str | None = None,
    q: str = "",
    before: str = "",
) -> str:
    rows = "".join(
        "<li"
        + (f' class="d{min(int(item["depth"]), 11)}"' if item.get("depth") else "")
        + '><a href="'
        + html.escape(item["url"], quote=True)
        + '">'
        + html.escape(item["title"])
        + "</a>"
        + ("<p>" + html.escape(str(item["note"])) + "</p>" if item.get("note") else "")
        + "</li>"
        for item in items
    )
    links = "".join(
        '<a href="' + html.escape(url, quote=True) + '">' + label + "</a> "
        for label, url in (("Previous", previous), ("Next", following))
        if url
    )
    filters = ""
    if filter_url is not None:
        target = urlsplit(filter_url)
        fields = "".join(
            '<input type="hidden" name="'
            + html.escape(key, quote=True)
            + '" value="'
            + html.escape(value, quote=True)
            + '">'
            for key, value in parse_qsl(target.query)
        )
        filters = (
            '<form method="get" action="' + html.escape(target.path, quote=True) + '">'
            '<label>Filter Pages <input type="search" name="q" maxlength="200" value="'
            + html.escape(q, quote=True)
            + '"></label>'
            + fields
            + '<button type="submit">Apply filter</button> <a href="'
            + html.escape(filter_url, quote=True)
            + '">Clear filter</a></form>'
        )
    return _page(
        title,
        "".join(f"li.d{n}{{margin-left:{n * 1.25}rem}}" for n in range(1, 12)),
        "<main><h1>"
        + html.escape(title)
        + "</h1>"
        + filters
        + before
        + '<ul id="pages-list">'
        + rows
        + "</ul><nav>"
        + links
        + "</nav></main>",
    )


def space_index_page(
    projection: dict,
    *,
    share_id: str,
    previous: str | None,
    following: str | None,
    markdown_url: str,
    parent: dict | None,
    q: str = "",
    filter_url: str = "",
) -> str:
    escape = html.escape
    groups = []
    count = 0
    for group in projection["groups"]:
        items = []
        sizes = (
            "(max-width: 35.75rem) calc(100vw - 2.5rem), "
            "(max-width: 53rem) calc((100vw - 3.75rem) / 2), "
            "(max-width: 60rem) calc((100vw - 5rem) / 3), 18.333rem"
        )
        if len(group["items"]) == 1:
            sizes = "(max-width: 60rem) calc(100vw - 2.5rem), 57.5rem"
        elif len(group["items"]) == 2:
            sizes = (
                "(max-width: 35.75rem) calc(100vw - 2.5rem), (max-width: 60rem) calc((100vw - 3.75rem) / 2), 28.125rem"
            )
        for item in group["items"]:
            count += 1
            cover = (
                f'<img src="{escape(item["cover_url"], quote=True)}?w=480" '
                f'srcset="{escape(item["cover_url"], quote=True)}?w=480 480w, '
                f'{escape(item["cover_url"], quote=True)}?w=960 960w" '
                f'sizes="{html.escape(sizes, quote=True)}" '
                'alt="" loading="lazy" decoding="async" width="1200" height="630">'
                if item.get("cover_url") and projection["index_layout"] in {"cards", "compact"}
                else ""
            )
            summary = f"<p>{escape(item['summary'])}</p>" if item.get("summary") else ""
            items.append(
                "<li data-index-item>"
                f'<a href="{escape(item["url"], quote=True)}">{cover}'
                f"<div><h3>{escape(item['title'])}</h3>{summary}</div></a></li>"
            )
        heading = escape(str(group["label"] or "Other documents"))
        groups.append(f"<section data-index-group><h2>{heading}</h2><ul>{''.join(items)}</ul></section>")
    filter_path = urlsplit(filter_url)
    filter_fields = "".join(
        f'<input type="hidden" name="{escape(key, quote=True)}" value="{escape(value, quote=True)}">'
        for key, value in parse_qsl(filter_path.query)
    )
    filters = (
        f'<form method="get" action="{escape(filter_path.path, quote=True)}" class="pubindex-filter">'
        '<label for="pubindex-query">Filter documents</label>'
        f'<input id="pubindex-query" type="search" name="q" value="{escape(q, quote=True)}" '
        'maxlength="200" autocomplete="off" aria-controls="pubindex-documents">'
        f'{filter_fields}<button type="submit">Apply filter</button>'
        f'<a href="{escape(filter_url, quote=True)}">Clear filter</a></form>'
        if count or q or previous or following
        else ""
    )
    empty = (
        (
            '<p role="status">No documents match. Clear the filter to see the space.</p>'
            if q
            else "<p>No documents are available on this page. Ask the space owner about access or use the previous page.</p>"
        )
        if count == 0
        else ""
    )
    partial = "<p>Some connected artifacts are unavailable.</p>" if projection["partial"] else ""
    pagination = []
    if previous:
        pagination.append(f'<a rel="prev" href="{escape(previous, quote=True)}">Previous documents</a>')
    if following:
        pagination.append(f'<a rel="next" href="{escape(following, quote=True)}">Next documents</a>')
    navigation = f'<nav class="pubindex-pagination" aria-label="Index pages">{"".join(pagination)}</nav>'
    body = (
        '<main class="pubindex">'
        f"<header><h1>{escape(projection['title'])}</h1>"
        "<p>Explore the documents in this space.</p>"
        f'<a href="{escape(markdown_url, quote=True)}">Read as Markdown</a></header>'
        f'{filters}<div id="pubindex-documents" class="pubindex-{escape(projection["index_layout"], quote=True)}">'
        f"{''.join(groups)}{empty}</div>"
        f"{partial}{navigation}</main>"
        + space_reader_script_tag(
            share_id,
            parent=parent,
            authored_home=False,
            index_home=True,
            home_title=str(projection["title"]),
            space_scope=True,
            navigation_enabled=bool(
                parent.get("navigation_enabled", True) if parent else projection.get("navigation_enabled", True)
            ),
        )
    )
    css = """
.pubindex { padding-bottom: 8rem; }
.pubindex header { margin-bottom: 2rem; }
.pubindex h1, .pubindex h2, .pubindex h3 { overflow-wrap: anywhere; }
.pubindex section { margin-block: 2rem; }
.pubindex ul { list-style: none; padding: 0; margin: 0; }
.pubindex li { min-width: 0; }
.pubindex li a { display: block; height: 100%; color: var(--ink); text-decoration: none; }
.pubindex li a:hover h3 { text-decoration: underline; }
.pubindex li h3 { margin: 0; }
.pubindex li p { font-size: .9rem; margin-bottom: 0; overflow-wrap: anywhere; }
.pubindex-cards ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: 1.25rem; }
.pubindex-cards li { background: var(--panel); border-radius: var(--radius); overflow: hidden; }
.pubindex-cards li a:focus-visible { outline: 3px solid var(--accent); outline-offset: -3px; }
.pubindex-cards li a > div { padding: 1rem; }
.pubindex-cards img { display: block; width: 100%; height: auto; aspect-ratio: 1200 / 630; object-fit: cover; object-position: top center; }
.pubindex-compact ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr)); gap: .65rem; }
.pubindex-compact li { background: var(--panel); border-radius: var(--radius); overflow: hidden; }
.pubindex-compact li a:focus-visible { outline: 3px solid var(--accent); outline-offset: -3px; }
.pubindex-compact li a > div { padding: .65rem; }
.pubindex-compact img { display: block; width: 100%; height: 5rem; object-fit: cover; }
.pubindex-compact li h3 { font-size: 1rem; }
.pubindex-compact li p { margin-top: .4rem; font-size: .8rem; }
.pubindex-list li { border-bottom: 1px solid var(--line); }
.pubindex-list li a { padding-block: 1rem; }
.pubindex-filter { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem; }
.pubindex-filter label { width: 100%; }
.pubindex-filter input { min-width: 0; flex: 1; padding: .6rem; font: inherit; color: var(--ink); background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); }
.pubindex-filter button { padding: .6rem; font: inherit; color: var(--accent-ink); background: transparent; border: 1px solid var(--line); border-radius: var(--radius); }
.pubindex-pagination { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 1rem; margin-top: 2rem; }
.pubindex [hidden] { display: none; }
"""
    head = f'<link rel="alternate" type="text/markdown" href="{escape(markdown_url, quote=True)}">'
    return _page(projection["title"], css, body, head_prefix=head)


def reader_menu_script_tag(
    share_id: str,
    *,
    readership_enabled: bool = False,
    signed_in: bool = False,
    named: bool = False,
    view_as: bool = False,
    may_comment: bool = False,
    selection_comment: bool = False,
    presentation: str = "available",
    status: str | None = None,
    expires_at: str | None = None,
    discuss_url: str | None = None,
    ask_url: str | None = None,
    version: int | None = None,
    hidden: Sequence[str] = (),
    manage_url: str | None = None,
    sharing_url: str | None = None,
    nearby_url: str | None = None,
    edit_url: str | None = None,
    edit_label: str | None = None,
    brand: str | None = None,
    numbers: bool = False,
    space_parent: dict | None = None,
    space_home: bool = False,
    copy_path: str | None = None,
    page_id: str | None = None,
    pages_url: str | None = None,
    open_comments: int | None = None,
    xlsx: bool = False,
    share_url: str | None = None,
    similar_token: str | None = None,
) -> str:
    """The one tag spec §8.5 appends to a streamed head document.

    Deliberately a ``<script src>`` and not markup: the stored object is never
    modified, ``/raw`` stays byte-exact, and the menu's own styles arrive
    through the script (the content CSP allows ``style-src 'unsafe-inline'``
    but not a stylesheet ``<link>``, which is why ``reader-menu.js`` injects a
    ``<style>`` rather than linking ``/_static/menu.css``).

    ``data-signed-in`` / ``data-view-as`` let the menu say whose reader
    session this is. ``data-signed-in`` no longer gates a sign-out row (that
    row was retired outright — ``/_signout`` itself still works, just not
    from inside a document a reader might not trust); ``data-view-as`` still
    drives the status block's "Viewing as another person · read-only" line.
    Neither names the person: the document around this tag is the author's.

    ``data-may-comment`` gates the primary-actions "Comment" row: it comes
    from the same rule as the review page's composer (``_may_comment_now``
    in ``app/api/artifacts_reader.py``), so the menu never offers what the
    review page would then refuse.

    ``data-presentation`` (fix round 2) is ``off`` / ``available`` / ``start``
    (spec §3 Entry): ``reader-menu.js`` drops the "Present as slides" row
    only for ``off`` — the ``#present`` URL fragment still works either way,
    and ``start`` still shows the row so a reader who left the presentation
    can return to it.

    ``status``/``expires_at`` (status bars design §2) let the status block
    show "Available until {date}" for a `final` artifact with an expiry —
    the ONE place that date is always shown outside the status bars' own
    warning/expired window, so a reader can find it, not only inside the
    last 14 days. Both are omitted from the tag (and the block says nothing
    extra) when there is no expiry to report.

    ``discuss_url`` (Task 6) is the ``<main origin>/chat?artifact=<id>`` link
    the menu's chat row opens (as "Open in Agnes chat" when ``ask_url`` is
    not also given), passed only for a signed-in, non-view-as reader
    (``_menu_tail`` in ``app/api/artifacts_reader.py``) — an anonymous or
    view-as reader has no Agnes session to open a chat under. Omitted
    entirely (no attribute) when there is no URL to offer.

    ``ask_url`` (Ask Agnes phase 2, spec §5.7) is the main-origin companion
    page (:func:`ask_page_path`) the menu's chat row opens as "Ask Agnes"
    when given — SAME tab, like Discuss — passed under Discuss's guard plus
    the two chat gates (the instance switch and the artifact's
    ``chat_enabled``), again by ``_menu_tail``. Omitted entirely when there
    is nothing to offer. The two are mutually exclusive in the rendered
    menu (one chat row, never two): ``ask_url`` wins when both are given.

    ``version`` (spec §8.5 v2) is the version number the status block shows
    ("Version {n} · Draft/Final") — the version being read, or the
    artifact's head version, resolved by ``_menu_tail``. Omitted from the
    tag (the status line drops the "Version {n} ·" prefix) when unknown.

    ``hidden`` (spec §8.5 v2) is the artifact's reader-menu deny-list
    (``src/artifacts/reader_menu.py::READER_MENU_ITEMS``) — the item keys an
    author chose to hide, space-joined into ``data-hide``. Hiding a row is
    discoverability, never access control: the route it would have linked
    stays reachable by URL. Omitted from the tag when empty (the default:
    show every row the reader is otherwise entitled to).

    ``manage_url`` (spec §8.5 v2) is the main-origin artifact-detail link
    the footer's "Manage document" row opens, passed only for a caller who
    may actually manage this artifact right now (``_menu_tail``) — never
    hideable via ``hidden``, since an author cannot hide their own manage
    entry point from themselves. Omitted entirely when there is nothing to
    offer.

    ``nearby_url`` is the main-origin artifact-detail link with the Nearby
    artifacts section open, which the Read group's "Nearby artifacts" row
    opens (hideable as ``nearby``), passed only when ``_menu_tail`` decided
    this reader can open that page and its Nearby list. Omitted when None.

    ``brand`` is the instance's short brand (``get_instance_brand_short``),
    so the chat row ("Ask {brand}" / "Open in {brand} chat") and the text
    "Copy for an AI assistant" hands over name the product the reader uses.
    Omitted when empty; the script then falls back to "Agnes".

    ``xlsx`` marks the version being read as a Sheet, so the menu offers
    "Download xlsx" (``/sheet.xlsx`` of that version). Omitted for every
    other version.
    """
    attrs = (
        '<script src="/_static/reader-menu.js"'
        f' data-share="{html.escape(share_id, quote=True)}"'
        f' data-readership="{"1" if readership_enabled else "0"}"'
        f' data-signed-in="{"1" if signed_in else "0"}"'
        f' data-named="{"1" if named else "0"}"'
        f' data-view-as="{"1" if view_as else "0"}"'
        f' data-may-comment="{"1" if may_comment else "0"}"'
        f' data-presentation="{html.escape(presentation, quote=True)}"'
    )
    if may_comment and selection_comment:
        attrs += ' data-selection-comment="1"'
    if status:
        attrs += f' data-status="{html.escape(status, quote=True)}"'
    if expires_at:
        attrs += f' data-expires-at="{html.escape(expires_at, quote=True)}"'
    if discuss_url:
        attrs += f' data-discuss="{html.escape(discuss_url, quote=True)}"'
    if ask_url:
        attrs += f' data-ask="{html.escape(ask_url, quote=True)}"'
    if version is not None:
        version_text = str(int(version))
        attrs += f' data-version="{html.escape(version_text, quote=True)}"'
    hidden_str = " ".join(str(key) for key in hidden)
    if hidden_str:
        attrs += f' data-hide="{html.escape(hidden_str, quote=True)}"'
    if manage_url:
        attrs += f' data-manage="{html.escape(manage_url, quote=True)}"'
    if sharing_url:
        attrs += f' data-sharing="{html.escape(sharing_url, quote=True)}"'
    if nearby_url:
        attrs += f' data-nearby="{html.escape(nearby_url, quote=True)}"'
    if edit_url:
        attrs += f' data-edit="{html.escape(edit_url, quote=True)}"'
        if edit_label:
            attrs += f' data-edit-label="{html.escape(edit_label, quote=True)}"'
    if brand:
        attrs += f' data-brand="{html.escape(brand, quote=True)}"'
    if numbers:
        attrs += ' data-numbers="1"'
    if xlsx:
        attrs += ' data-xlsx="1"'
    if space_parent is not None:
        return_path = space_return_path(space_parent)
        attrs += f' data-space-title="{html.escape(space_parent["title"], quote=True)}"'
        attrs += f' data-space-return="{html.escape(return_path, quote=True)}"'
    if space_home:
        attrs += ' data-space-home="1"'
    if page_id:
        attrs += f' data-page="{html.escape(page_id, quote=True)}"'
    if pages_url:
        attrs += f' data-pages-url="{html.escape(pages_url, quote=True)}"'
    if copy_path:
        attrs += f' data-copy-path="{html.escape(copy_path, quote=True)}"'
    if share_url:
        attrs += f' data-share-url="{html.escape(share_url, quote=True)}"'
    if open_comments is not None:
        count = str(int(open_comments))
        attrs += f' data-open-comments="{html.escape(count, quote=True)}"'
    if similar_token:
        attrs += f' data-similar-token="{html.escape(similar_token, quote=True)}"'
    return attrs + "></script>"


def ask_page_path(ref: str, version: int | None = None, page: dict | None = None) -> str:
    """The main-origin path of the "Ask Agnes" companion page for the
    artifact addressed as ``ref`` — ``/artifacts/<ref>/ask``.

    The ONE builder of that shape: the reader menu (prefixed with the main
    origin) and the artifact detail page (same-origin href) both call it, so
    the page route that serves it has a single URL to match. ``ref`` is
    whatever the caller addresses the artifact by — from the reader host
    the CURRENT share id, exactly as "Discuss in Agnes" does, so a rotated
    link cuts the companion off with the link — percent-encoded so no ref
    can add a path segment.
    """
    path = f"/artifacts/{quote(str(ref), safe='')}/ask"
    params: list[tuple[str, str]] = []
    if version is not None:
        params.append(("v", str(int(version))))
    if page is not None:
        params += [("page", str(page["id"])), ("page_title", str(page.get("title") or ""))]
    return f"{path}?{urlencode(params)}" if params else path


def _html_attr(name: str, value: str) -> str:
    """`` name="value"`` with the value escaped for the attribute context
    (leading space included, ready to append inside a tag)."""
    return " " + name + '="' + html.escape(value, quote=True) + '"'


STATUS_NONE = "none"


def status_bar_script_tag(
    *,
    status: str,
    owner_name: str,
    owner_email: str | None,
    may_finalize: bool,
    detail_url: str,
    expires_at: str | None,
    hold_state: str | None,
    hold_message: str | None,
    support_url: str | None,
    expiry_warning_days: int = 14,
    draft_mode: str = "badge",
    connect_base: str | None = None,
    markdown_url: str | None = None,
) -> str:
    """The status-bar tag (design spec §2), appended like the reader menu.

    Every value rides in an escaped ``data-*`` attribute -- ``owner_name``
    and ``hold_message`` in particular are text a person chose (a display
    name, a security-check finding), never markup, and ``status-bar.js``
    renders everything with ``textContent``.

    ``owner_email`` is included only for a SIGNED-IN reader (an anonymous
    link holder is not entitled to it, even to *contact* the owner).
    ``hold_state``/``hold_message`` are included only when the artifact's
    data is ``viewer``-mode, the reader is signed in, and the rendered
    version is currently held (``src/artifacts/code_review.py::viewer_hold``)
    -- an anonymous reader has no viewer-mode data to hold in the first
    place, so the bar never appears for one.

    ``expiry_warning_days``/``draft_mode`` come from the instance's
    ``artifacts.status_bars.*`` (``app/instance_config.py::artifacts_config``),
    read per request so an admin's save applies without a restart.
    """
    attrs = [
        ("data-status", status),
        ("data-owner-name", owner_name),
        ("data-may-finalize", "1" if may_finalize else "0"),
        ("data-expiry-warning-days", str(max(0, int(expiry_warning_days)))),
        ("data-draft-mode", draft_mode if draft_mode in ("badge", "full") else "badge"),
    ]
    if detail_url:
        attrs.append(("data-detail-url", detail_url))
    if owner_email:
        attrs.append(("data-owner-email", owner_email))
    if expires_at:
        attrs.append(("data-expires-at", expires_at))
    if hold_state:
        attrs.append(("data-hold-state", hold_state))
    if hold_message:
        attrs.append(("data-hold-message", hold_message))
    if support_url:
        attrs.append(("data-support-url", support_url))
    if connect_base:
        attrs.append(("data-connect-base", connect_base))
    if markdown_url:
        attrs.append(("data-markdown-url", markdown_url))
    rendered = "".join(_html_attr(name, str(value)) for name, value in attrs)
    return f'<script src="/_static/when.js" data-hydrate="off"></script><script src="/_static/status-bar.js"{rendered}></script>'


def present_script_tag(share_id: str, *, presentation: str = "available", entry: str | None = None) -> str:
    """The presenter tags (design spec §3), appended like the menu above.

    Two ``<script src>`` tags, slide-model.js before present.js: the model
    is the DOM-free half present.js calls into, loaded first so it is ready
    by the time present.js's own top-level code runs. Appended on ``/p/{s}``
    and ``/v/{n}`` only (never ``/raw``, ``?raw=1`` or ``/review/frame`` —
    the route matrix in the spec), independent of the reader-menu setting:
    entry is also possible via the ``#present`` URL fragment, which never
    reaches the server.

    ``data-presentation`` (fix round 2) rides only on ``present.js`` — the
    only one of the two that reads it. ``start`` makes ``present.js`` enter
    presentation mode on load, exactly like the ``#present`` fragment; the
    other two values change nothing about this tag's own behaviour.
    """
    share_attr = _html_attr("data-share", share_id)
    return (
        f'<script src="/_static/slide-model.js"{share_attr}></script>'
        f'<script src="/_static/present.js"{share_attr}{_html_attr("data-presentation", presentation)}'
        f"{_html_attr('data-entry', entry) if entry else ''}></script>"
    )


def review_helper_script_tag(
    origin: str,
    *,
    page_id: str | None = None,
    similar_token: str | None = None,
    share_id: str | None = None,
    version: int | None = None,
) -> str:
    """The passage-comment helper for the artifact viewer's frame (``view`` mode).

    The same ``review-helper.js`` the review page's frame carries, bound to the
    MAIN Agnes origin: it proposes the reader's selections and draws the
    comment highlights the viewer sends it. The viewer validates every message
    and the server re-checks every quote before a thread is created.
    """
    page = _html_attr("data-page", page_id) if page_id else ""
    similar = ""
    if similar_token and share_id and version is not None and not page_id:
        similar = (
            _html_attr("data-similar-token", similar_token)
            + _html_attr("data-share", share_id)
            + _html_attr("data-version", str(int(version)))
        )
    return (
        f'<script src="/_static/review-helper.js"{_html_attr("data-origin", origin)} data-mode="viewer"'
        f"{page}{similar}></script>"
    )


def view_bridge_script_tag(origin: str, reader_origin: str) -> str:
    return (
        f'<script src="/_static/view-bridge.js"{_html_attr("data-origin", origin)}'
        f"{_html_attr('data-reader', reader_origin)}></script>"
    )


def ask_helper_script_tag(origin: str) -> str:
    """The selection helper the companion page's frame carries
    (``/v/{n}/embed?ask=1`` with a code minted for ``ask``), appended like
    the menu above.

    ``origin`` is the MAIN Agnes origin, the only parent the helper posts
    selections to — an empty origin (no public URL) leaves the helper silent
    rather than broadcasting, the same rule as ``review-helper.js``.
    """
    return f'<script src="/_static/ask-helper.js"{_html_attr("data-origin", origin)}></script>'


PREVIEW_SCHEMES = ("light", "dark")


def preview_scheme_script_tag(scheme: str) -> str:
    return f'<script src="/_static/preview-scheme.js"{_html_attr("data-scheme", scheme)}></script>'


def embeds_script_tag(*, mode: str, google: bool, google_off: str, parent_origin: str, player: str) -> str:
    return (
        '<script src="/_static/embeds.js"'
        f"{_html_attr('data-mode', mode)}"
        f"{_html_attr('data-google', 'on' if google else 'off')}"
        f"{_html_attr('data-google-off', '' if google else google_off)}"
        f"{_html_attr('data-parent-origin', parent_origin)}"
        f"{_html_attr('data-player', player)}"
        "></script>"
    )


_PLAYER_CSS = """
:root { color-scheme: light dark; --bar: #f6f8fb; --ink: #0d1622; --muted: #38455a; --line: #d5dbe4; --accent: #1f6feb; }
@media (prefers-color-scheme: dark) {
  :root { --bar: #151b24; --ink: #e8edf4; --muted: #a6b2c3; --line: #2b3441; --accent: #6ea8fe; }
}
html, body { height: 100%; margin: 0; }
body { display: flex; flex-direction: column; background: var(--bar); color: var(--ink);
  font: 14px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 16px;
  border-bottom: 1px solid var(--line); flex: none; }
header strong { font-weight: 600; }
header small { color: var(--muted); margin-left: 8px; }
header a { color: var(--accent); text-decoration: none; white-space: nowrap; }
header a:hover, header a:focus-visible { text-decoration: underline; }
iframe { flex: 1 1 auto; width: 100%; border: 0; background: #000; }
"""


def embed_player_page(ref: EmbedRef) -> str:
    provider = embeds.PROVIDERS[ref.provider]
    src = html.escape(embeds.player_url(ref), quote=True)
    public = html.escape(embeds.public_url(ref), quote=True)
    name = html.escape(provider.name)
    allow = html.escape(provider.allow, quote=True)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex, nofollow">\n'
        f"<title>{name} player</title>\n"
        f"<style>{_PLAYER_CSS}</style>\n"
        "</head>\n<body>\n"
        f"<header><span><strong>{name}</strong><small>Opened from an Agnes page</small></span>"
        f'<a href="{public}" target="_blank" rel="noopener noreferrer">Open on {name} \u2197</a></header>\n'
        f'<iframe src="{src}" title="{name} player" allow="{allow}" allowfullscreen '
        'referrerpolicy="strict-origin-when-cross-origin"></iframe>\n'
        "</body>\n</html>\n"
    )


def read_notice_script_tag(*, named: bool = False) -> str:
    attr = ' data-named="1"' if named else ""
    return f'<script src="/_static/read-notice.js"{attr}></script>'


def passage_script_tag() -> str:
    return '<script src="/_static/passage.js"></script>'


def scroll_wake_script_tag() -> str:
    return '<script src="/_static/scroll-wake.js"></script>'


def engagement_script_tag(
    share_id: str, *, token: str, report_seconds: int, idle_seconds: int, utm: dict[str, str]
) -> str:
    """The engagement tag, appended like the menu above.

    The UTM labels are reader input, so they ride as JSON in an escaped
    ``data-*`` attribute; ``engagement.js`` reads them back with ``JSON.parse``
    and only ever puts them into a URL through ``URLSearchParams``.
    """
    labels = json.dumps(utm, ensure_ascii=True, separators=(",", ":"))
    return (
        '<script src="/_static/engagement.js"'
        f"{_html_attr('data-share', share_id)}"
        f"{_html_attr('data-token', token)}"
        f"{_html_attr('data-report-seconds', str(int(report_seconds)))}"
        f"{_html_attr('data-idle-seconds', str(int(idle_seconds)))}"
        f"{_html_attr('data-utm', labels)}"
        "></script>"
    )


def presence_choice_page(share_id: str, *, csrf_token: str, current: str, done: bool = False) -> str:
    state = {
        "visible": "Others reading the same page see your cursor and name.",
        "hidden": "Others reading the same page do not see your cursor.",
    }.get(current, "You have not chosen yet, so nobody sees your cursor.")
    if done:
        title = "Your cursor is shown" if current == "visible" else "Your cursor is hidden"
        body = "<p>You can close this tab.</p>"
    else:
        title = "Show your cursor to others?"
        action = html.escape("/p/" + quote(share_id, safe="") + "/presence/choice", quote=True)
        field = f'<input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}">'
        body = f"""<p>This applies to every artifact you open.</p>
<p>{html.escape(state)}</p>
<form method="post" action="{action}">
{field}
<input type="hidden" name="visibility" value="visible">
<button type="submit" class="btn btn-primary btn-wide">Show my cursor</button>
</form>
<form method="post" action="{action}">
{field}
<input type="hidden" name="visibility" value="hidden">
<button type="submit" class="btn btn-wide">Hide my cursor</button>
</form>"""
    return _gate_page(
        title,
        "",
        f"""<div class="gate">
<div class="rule">reader host</div>
<div class="card">
<h1>{html.escape(title)}</h1>
{body}
</div>
</div>""",
    )


def prepared_numbers_consent_page(
    share_id: str, *, csrf_token: str, state: dict, done: bool = False, error: str | None = None
) -> str:
    from app.instance_config import get_instance_brand_short

    brand = get_instance_brand_short()
    on = bool(state.get("consent")) and state.get("state") != "needs_reconsent"
    explain = (
        f"{brand} will keep your numbers for this report encrypted and compute them again each working-day "
        "morning with your own sign-in, also while you are away. It hands them only to you: to no colleague, "
        "author, admin or agent. Switching off deletes the kept numbers at once."
    )
    if error:
        title = "Your numbers are not kept"
        body = f"<p>{html.escape(error)}</p>"
    elif done:
        title = "Your numbers are kept ready" if on else "Your numbers are no longer kept"
        body = "<p>You can close this tab and reload the report.</p>"
    else:
        action = html.escape("/p/" + quote(share_id, safe="") + "/prepared/consent", quote=True)
        field = _csrf_field(csrf_token)
        if on:
            title = "Stop keeping your numbers ready?"
            form = f"""<form method="post" action="{action}">
{field}
<input type="hidden" name="choice" value="off">
<button type="submit" class="btn btn-wide">Stop and delete my kept numbers</button>
</form>"""
        else:
            title = (
                "This report changed. Keep your numbers ready?"
                if state.get("state") == "needs_reconsent"
                else "Keep your numbers ready?"
            )
            form = f"""<form method="post" action="{action}">
{field}
<input type="hidden" name="choice" value="on">
<button type="submit" class="btn btn-primary btn-wide">Keep my numbers ready</button>
</form>"""
        body = f"<p>{html.escape(explain)}</p>\n{form}"
    return _gate_page(
        title,
        "",
        f"""<div class="gate">
<div class="rule">reader host</div>
<div class="card">
<h1>{html.escape(title)}</h1>
{body}
</div>
</div>""",
    )


def _guest_path(share_id: str, tail: str = "") -> str:
    return "/p/" + quote(share_id, safe="") + "/guest" + tail


def _guest_gate(title: str, rule: str, body: str, *, state: str) -> str:
    return _gate_page(
        title,
        "",
        f"""<div class="gate">
<div class="rule">{html.escape(rule)}</div>
<div class="card" data-guest-state="{html.escape(state, quote=True)}">
<h1>{html.escape(title)}</h1>
{body}
</div>
</div>""",
    )


def _csrf_field(csrf_token: str) -> str:
    return f'<input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}">'


def guest_email_page(
    share_id: str,
    *,
    csrf_token: str,
    error: str | None = None,
    signed_in_as: str | None = None,
    member: bool = False,
    unavailable: bool = False,
    status_text: str | None = None,
) -> str:
    document = html.escape("/p/" + quote(share_id, safe=""), quote=True)
    back = f'<a class="btn btn-wide" href="{document}">Open the document</a>'
    if member:
        return _guest_gate(
            "You are signed in",
            "guest sign-in",
            f"<p>This browser is signed in with an Agnes account, which is used instead of a guest sign-in.</p>{back}",
            state="member",
        )
    if signed_in_as is not None:
        action = html.escape(_guest_path(share_id, "/signout"), quote=True)
        return _guest_gate(
            "You are signed in as a guest",
            "guest sign-in",
            f"""<p class="who">{html.escape(signed_in_as)}</p>
{back}
<form method="post" action="{action}">
{_csrf_field(csrf_token)}
<button type="submit" class="btn btn-wide">Sign out</button>
</form>""",
            state="guest",
        )
    if unavailable:
        return _guest_gate(
            "Guest sign-in is not available",
            "guest sign-in",
            "<p>This site cannot send sign-in codes by email right now. Ask the person who invited you "
            "to share the document another way.</p>",
            state="unavailable",
        )
    action = html.escape(_guest_path(share_id, "/code"), quote=True)
    error_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
    status_html = f'<p class="err wait">{html.escape(status_text)}</p>' if status_text else ""
    return _guest_gate(
        "Sign in as a guest",
        "guest sign-in",
        f"""<p>If you were invited to this document by email, enter that address. We send a sign-in
code to it.</p>
<form method="post" action="{action}">
{_csrf_field(csrf_token)}
<label for="email">Email</label>
<input type="email" id="email" name="email" autocomplete="email" maxlength="254" autofocus required>
<button type="submit" class="btn btn-primary btn-wide">Send me a code</button>
{error_html}{status_html}
</form>""",
        state="email",
    )


def guest_code_page(share_id: str, *, csrf_token: str, email: str, error: str | None = None) -> str:
    action = html.escape(_guest_path(share_id, "/verify"), quote=True)
    again = html.escape(_guest_path(share_id), quote=True)
    error_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return _guest_gate(
        "Enter your sign-in code",
        "guest sign-in",
        f"""<p>If {html.escape(email)} was invited to this document, we sent a six-digit code to it. The
code works once and for 15 minutes. You can also open the link in that email.</p>
<form method="post" action="{action}">
{_csrf_field(csrf_token)}
<input type="hidden" name="email" value="{html.escape(email, quote=True)}">
<label for="code">Code</label>
<input type="text" id="code" name="code" class="code-input" inputmode="numeric"
  autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="7" autofocus required>
<button type="submit" class="btn btn-primary btn-wide">Sign in</button>
{error_html}
</form>
<p class="hint">No email? <a href="{again}">Send a new code</a>.</p>""",
        state="code",
    )


def guest_link_page(share_id: str, *, csrf_token: str, email: str | None, challenge_id: str, token: str) -> str:
    if email is None:
        again = html.escape(_guest_path(share_id), quote=True)
        return _guest_gate(
            "This sign-in link no longer works",
            "guest sign-in",
            f"""<p>A sign-in link works once and for 15 minutes, and only the newest one you asked for.</p>
<a class="btn btn-primary btn-wide" href="{again}">Send a new code</a>""",
            state="dead-link",
        )
    action = html.escape(_guest_path(share_id, "/link"), quote=True)
    return _guest_gate(
        "Sign in as a guest?",
        "guest sign-in",
        f"""<p>You are about to sign in to this document as</p>
<p class="who">{html.escape(email)}</p>
<form method="post" action="{action}">
{_csrf_field(csrf_token)}
<input type="hidden" name="c" value="{html.escape(challenge_id, quote=True)}">
<input type="hidden" name="t" value="{html.escape(token, quote=True)}">
<button type="submit" class="btn btn-primary btn-wide">Sign in as {html.escape(email)}</button>
</form>
<p class="hint">Did not ask to sign in? Close this page; nothing happens.</p>""",
        state="confirm-link",
    )


def guest_signed_out_page(share_id: str) -> str:
    document = html.escape("/p/" + quote(share_id, safe=""), quote=True)
    return _guest_gate(
        "You are signed out as a guest",
        "guest sign-in",
        f"""<p>This browser no longer holds a guest session for this document. Any Agnes sign-in on
this browser is not affected.</p>
<a class="btn btn-wide" href="{document}">Back to the document</a>""",
        state="signed-out",
    )


def presence_script_tag(share_id: str, *, token: str) -> str:
    return (
        '<script src="/_static/presence.js"'
        f"{_html_attr('data-share', share_id)}"
        f"{_html_attr('data-token', token)}"
        "></script>"
    )


def version_watch_script_tag(
    share_id: str, *, token: str, ttl_s: int, version: int | None, screen: bool, guest: bool = False
) -> str:
    version_text = str(int(version)) if version is not None else ""
    return (
        '<script src="/_static/version-watch.js"'
        f"{_html_attr('data-share', share_id)}"
        f"{_html_attr('data-watch-token', token)}"
        f"{_html_attr('data-watch-token-ttl', str(int(ttl_s)))}"
        f"{_html_attr('data-version', version_text)}"
        + (' data-screen="1"' if screen and not guest else "")
        + (' data-guest="1"' if guest else "")
        + "></script>"
    )


_DRAFT_LOAD = re.compile(r"[0-9a-f]{32}")

_DATA_STARTER = (
    "(function(){var s=document.currentScript;if(!s||typeof fetch!=='function'){return;}"
    "var share=s.getAttribute('data-share')||'';if(!share){return;}"
    "var token=s.getAttribute('data-token')||'';"
    "function ask(url,runtime){var h={'Accept':'application/json'};"
    "if(token){h.Authorization='Bearer '+token;}if(runtime){h['X-Agnes-Runtime']='1';}"
    "var p=fetch(url,{method:'GET',headers:h,credentials:'omit',cache:'no-store'});"
    "p.catch(function(){});return p;}"
    "var at='/p/'+encodeURIComponent(share);"
    "window.__agnesDataStart={share:share,token:token,data:ask(at+'/data',true),"
    "prepared:token&&s.getAttribute('data-prepared')==='1'?ask(at+'/prepared',false):null};})();"
)


def live_data_starter_tag(share_id: str, token: str, *, prepared: bool = False) -> str:
    return (
        "<script"
        f' data-share="{html.escape(share_id, quote=True)}"'
        + (f' data-token="{html.escape(token, quote=True)}"' if token else "")
        + (' data-prepared="1"' if prepared and token else "")
        + ">"
        + _DATA_STARTER
        + "</script>"
    )


def live_data_script_tag(
    share_id: str,
    token: str,
    *,
    public_snapshot: bool = False,
    ttl_s: int | None = None,
    form_responses: bool = False,
    version: int | None = None,
    screen: bool = False,
    draft_load: str = "",
    prepared: bool = False,
) -> str:
    """The live-data helper tag (wave 2 §2.3), appended like the menu above.

    The token rides on the ELEMENT, not in a cookie and not in the URL: it is
    the document's only credential, and a cookie would be sent to every route
    on the host by every document on it, while a query string would land in
    access logs and ``Referer``.

    ``public_snapshot`` marks an anonymous reader of an artifact that
    publishes its stored snapshot: no token, and the helper reads without
    one (the read routes answer it; refresh stays refused).

    ``ttl_s`` is how many seconds the token has left, relative rather than an
    absolute time so the helper's renewal schedule does not depend on the
    reader's clock agreeing with the server's.
    """
    ttl_text = str(int(ttl_s)) if ttl_s else ""
    version_text = str(int(version)) if version is not None else ""
    return (
        '<script src="/_static/agnes-artifact.js"'
        f' data-share="{html.escape(share_id, quote=True)}"'
        + (f' data-token="{html.escape(token, quote=True)}"' if token else "")
        + (f' data-token-ttl="{html.escape(ttl_text, quote=True)}"' if ttl_s else "")
        + (' data-public-snapshot="1"' if public_snapshot else "")
        + (' data-form-responses="1"' if form_responses else "")
        + (f' data-version="{html.escape(version_text, quote=True)}"' if form_responses and version is not None else "")
        + (' data-screen="1"' if screen else "")
        + (' data-prepared="1"' if prepared and token else "")
        + (_html_attr("data-draft-load", draft_load) if form_responses and _DRAFT_LOAD.fullmatch(draft_load) else "")
        + "></script>"
    )


# ---------------------------------------------------------------------------
# unlock
# ---------------------------------------------------------------------------


def unlock_page(
    share_id: str,
    error: str | None,
    *,
    csrf_token: str,
    base_url: str = "",
    instructions: str = "",
    next_path: str = "",
    passage_cookie: str = "",
) -> str:
    """The password form for a locked artifact (spec §8.3).

    Also the first thing an assistant handed a locked link meets, so given
    ``base_url`` it carries the same hidden :func:`agent_note` as the
    artifact page — including the header the password goes in.
    """
    action = f"/p/{share_id}/unlock"
    next_field = ""
    if len(next_path) > 512:
        next_field = f'<input type="hidden" name="next" value="{html.escape(next_path, quote=True)}">'
    elif next_path:
        action += "?" + urlencode({"next": next_path})
    safe_action = html.escape(action, quote=True)
    error_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
    note = agent_note(base_url, share_id) if base_url else ""
    return _gate_page(
        "Password required",
        _AGENT_NOTE_CSS + _AI_SECTION_CSS,
        f"""<div class="gate">
<div class="rule">locked artifact</div>
<div class="card">
<h1>Password required</h1>
<p>This artifact is protected. Enter its password to continue.</p>
<form method="post" action="{safe_action}">
<input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}">
{next_field}
<label for="password">Password</label>
<input type="password" id="password" name="password"
  autocomplete="current-password" autofocus required>
<button type="submit" class="btn btn-primary btn-wide">Unlock</button>
{error_html}
</form>
<p class="hint">Don’t have it? Ask the person who shared this link.</p>
{_gate_script(share_id, "", passage_cookie)}
</div>
{_ai_section(instructions)}
</div>
{note}""",
        head_prefix=ai_head_snippet(share_id),
    )


def embed_gate_page(share_id: str, *, reason: str, parent_origin: str) -> str:
    """What ``/p/{share_id}/v/{n}/embed`` answers a signed-out browser with.

    Not the sign-in page: that one continues into the main origin's
    handoff, which refuses to be framed, so inside the compare modal it
    would end on a browser error. This page instead tells the embedding
    parent (``/_static/embed-gate.js`` -> ``postMessage`` to exactly
    ``parent_origin``) that the reader host has no session for this browser,
    and the modal shows the one-line fix. ``reason`` is ``sign_in``,
    ``password`` or ``unavailable`` (the version's content cannot be read).
    """
    texts = {
        "password": "This artifact is password-protected. Open it once to unlock it on the reader host.",
        "no_access": "This artifact isn't shared with you. Only people it's shared with can read it.",
        "unavailable": "This version's preview isn't available. Open the artifact to see it.",
    }
    text = texts.get(reason, "Open the artifact once to sign in on the reader host.")
    titles = {"no_access": "No access", "unavailable": "Preview unavailable"}
    return _page(
        titles.get(reason, "Sign in required"),
        _UNLOCK_CSS,
        f"""<div class="gate"><div class="card"><p>{html.escape(text)}</p></div></div>
<script src="/_static/embed-gate.js" data-reason="{html.escape(reason, quote=True)}"
  data-origin="{html.escape(parent_origin, quote=True)}"></script>""",
        head_prefix=ai_head_snippet(share_id),
    )


# ---------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------


def _version_row(share_id: str, version: dict, older: int | None, head_version: int | None) -> str:
    """One row of the version picker; ``older`` is the adjacent older version."""
    number = version.get("number")
    state = str(version.get("state") or "live")
    is_head = head_version is not None and number == head_version
    title = str(version.get("title") or "untitled")
    note = version.get("note")
    created = str(version.get("created_at") or "")
    size = version.get("html_bytes")

    badges = _badge(state, "live")
    if is_head:
        badges += _badge("current version", "head")
    if version.get("queries_changed"):
        badges += _badge("queries changed", "attention")

    bits = []
    author = version.get("author")
    if author:
        bits.append(html.escape(str(author)))
    imported_name = str(version.get("imported_author_name") or "").strip()
    imported_at = version.get("imported_created_at")
    if imported_name or imported_at:
        origin = "Originally" + (f" {html.escape(imported_name)}" if imported_name else "")
        if imported_at:
            origin += ("," if imported_name else "") + f" {_when(imported_at)}"
        bits.append(origin)
    if created:
        bits.append(_when(created))
    if isinstance(size, int):
        bits.append(f"{size:,} bytes".replace(",", " "))
    if version.get("source_type"):
        bits.append(html.escape(str(version["source_type"])))

    note_html = f'<p class="vrow-note">{html.escape(str(note))}</p>' if note else ""
    links = [f'<a href="/p/{share_id}/v/{number}">view v{number}</a>']
    if older is not None:
        diff_href = f"/p/{share_id}/diff/{older}..{number}"
        links.append(f'<a href="{diff_href}?format=html">diff v{older}..v{number}</a>')
        links.append(f'<a href="{diff_href}?format=visual">visual</a>')
        if version.get("queries_changed"):
            links.append(f'<a href="{diff_href}?format=json">queries diff</a>')

    return (
        f'<li class="vrow{" is-head" if is_head else ""}">'
        f'<div class="vrow-top"><span class="vrow-n">v{number}</span>'
        f'<span class="vrow-title">{html.escape(title)}</span>{badges}</div>'
        f'<div class="vrow-meta">{"".join(f"<span>{bit}</span>" for bit in bits)}</div>'
        f"{note_html}"
        f'<div class="vrow-links">{"".join(links)}</div>'
        "</li>"
    )


def versions_page(
    share_id: str,
    title: str,
    versions: list[dict],
    head_version: int | None,
    *,
    protected: bool,
    base_url: str = "",
) -> str:
    """The human-facing version history for one artifact (``?format=html``)."""
    safe_id = html.escape(share_id, quote=True)
    rows = "".join(
        _version_row(
            safe_id,
            version,
            versions[index + 1].get("number") if index + 1 < len(versions) else None,
            head_version,
        )
        for index, version in enumerate(versions)
    )
    if not rows:
        rows = '<li class="vrow"><span class="empty">no versions</span></li>'

    facts = [
        _badge(f"{len(versions)} versions"),
        _badge(f"current version v{head_version}" if head_version else "no current version", "head"),
    ]
    if protected:
        facts.append(_badge("password protected"))

    note = agent_note(base_url, share_id) if base_url else ""
    return _page(
        f"Version history — {title}",
        _VERSIONS_CSS + _AGENT_NOTE_CSS,
        f"""<main>
<h1>Version history</h1>
<p class="lead">{html.escape(title)} &middot; <code>{safe_id}</code></p>
<div class="hero-meta">{"".join(facts)}</div>
<div class="hero-links">
<a class="primary" href="/p/{safe_id}">open current version</a>
<a href="/p/{safe_id}/review">comment</a>
<a href="/p/{safe_id}/versions">JSON</a>
<a href="/p/{safe_id}/meta">metadata</a>
</div>
<h2 class="label">versions</h2>
<ul class="vlist">{rows}</ul>
<footer><span>Agnes &middot; Artifacts</span><span class="spacer"></span>
<a href="/llms.txt">for agents</a></footer>
</main>
<script src="/_static/when.js"></script>
{note}""",
    )


_NUMBERS_CAUSES: dict[str, tuple[str, bool]] = {
    "sql_entry": ("This number comes from the author's own SQL, and no one has certified it.", True),
    "data_too_old": (
        "The data behind this number is older than its approval allows. Refresh the numbers in the document,"
        " then check again.",
        False,
    ),
    "remote_table": (
        "This number reads a remote table, which cannot be verified. Ask the author to base it on a synced table.",
        False,
    ),
    "truncated": (
        "The result was cut at the row limit, so it cannot be verified. Ask the author to narrow the query.",
        False,
    ),
    "check_missing": (
        "The daily check of this certified query has not run yet. Its owner is notified when a check fails.",
        False,
    ),
    "check_mismatch": (
        "The daily check of this certified query no longer matches its reference answer. The query's owner"
        " has to fix or recertify it; contact them, requesting certification again does not help.",
        False,
    ),
    "check_error": (
        "The daily check of this certified query failed to run. The query's owner has to fix or recertify it;"
        " contact them, requesting certification again does not help.",
        False,
    ),
    "check_overdue": (
        "The daily check of this certified query is overdue. The query's owner has to get it running again;"
        " contact them, requesting certification again does not help.",
        False,
    ),
    "input_column_missing": (
        "A column this certified query reads from its inputs is missing in every row of your answer. Ask the query's"
        " owner to check its inputs.",
        False,
    ),
    "feature_disabled": ("Verified numbers are turned off on this instance.", False),
    "approval_revoked": ("The approval this number relied on was withdrawn.", True),
    "definition_changed": ("The definition changed after it was approved.", True),
    "certification_revoked": ("The certification this number relied on was withdrawn.", True),
    "certification_superseded": (
        "The query was certified again and its new version has not been computed yet. Refresh the numbers in the"
        " document, then check again.",
        False,
    ),
    "dates_moved": (
        "The dates of this number moved to a new day and its numbers for today are not computed yet. Refresh the"
        " numbers in the document, then check again.",
        False,
    ),
    "locked_to_earlier_definition": (
        "The author keeps this number on an earlier version of the certified query, so it is not verified. Ask the"
        " author to unlock it to follow the newest version.",
        False,
    ),
    "parameters_incompatible": (
        "The parameters stored in this document no longer fit the certified query. Ask the author to publish a new"
        " version with parameters that fit.",
        False,
    ),
    "inputs_invalid": (
        "The inputs of this certified query cannot be used on this instance. Its owner or an admin has to fix them.",
        False,
    ),
    "input_needs_viewer_mode": (
        "The certified query now reads data with each reader's own sign-in, which this document's shared data"
        " cannot do. Ask the author to use the viewer data mode.",
        False,
    ),
}
_NUMBERS_CAUSE_DEFAULT = ("Agnes cannot trace where the data behind this number comes from.", True)


def _numbers_request_href(item: dict, request: dict) -> str:
    verification = item["verification"]
    params = {"artifact": request["artifact_id"], "query": str(item.get("name") or "")}
    if request.get("version"):
        params["version"] = str(request["version"])
    result_id = item.get("result_id") or verification.get("result_id")
    if result_id:
        params["result"] = str(result_id)
    return f"{request['origin']}/metric-catalog/requests/new?{urlencode(params)}"


def _numbers_next_step(item: dict, request: dict | None) -> str:
    verification = item["verification"]
    if item.get("pending") or verification["status"] in ("verified", "verified_narrowed"):
        return ""
    if item.get("error") and verification.get("reason") in (None, "provenance_unknown"):
        return ""
    reason = str(verification.get("reason") or "")
    if item.get("inputs_off") and reason == "feature_disabled":
        text = "Certified queries that read MCP inputs are turned off on this instance."
        return f'<p class="empty">Why it is not verified: {html.escape(text)}</p>'
    if item.get("input_refused") and reason not in _NUMBERS_CAUSES:
        return ""
    text, can_request = _NUMBERS_CAUSES.get(str(verification.get("reason") or ""), _NUMBERS_CAUSE_DEFAULT)
    missing = verification.get("missing_columns")
    if reason == "input_column_missing" and missing:
        text = f"{missing_columns.sentence(missing)} Ask the query's owner to check its inputs."
    if verification.get("locked") and reason == "certification_revoked":
        text, can_request = (
            "The locked version was revoked, numbers are hidden. Ask the author to unlock it to follow the newest"
            " version.",
            False,
        )
    link = ""
    if can_request and request and request.get("origin") and request.get("artifact_id"):
        href = html.escape(_numbers_request_href(item, request), quote=True)
        link = f' <a class="primary" href="{href}" rel="noopener">Request certification</a>'
    return f'<p class="empty">Why it is not verified: {html.escape(text)}{link}</p>'


def _numbers_cell(value: object) -> str:
    return html.escape("" if value is None else str(value)[:200])


def _numbers_item(item: dict, request: dict | None = None) -> str:
    verification = item["verification"]
    status = str(verification["status"])
    reason = verification.get("reason")
    label = f"{status} \u00b7 {reason}" if reason else status
    note = ""
    if item.get("pending"):
        label = "pending"
    elif status == "verified_narrowed":
        viewer = item.get("mode") == "viewer"
        label = "Verified calculation \u00b7 your data" if viewer else "Verified calculation \u00b7 shared data"
        note = (
            "Uses an approved calculation on data your access permits; rows or columns may be restricted."
            if viewer
            else "Uses an approved calculation on shared data; rows or columns may be restricted."
        )
    if verification.get("kind") == "certified_query":
        origin = [
            (
                "Certified query",
                html.escape(
                    str(verification.get("certified_query_title") or verification.get("certified_query_slug") or "")
                ),
            ),
            ("Certified by", html.escape(str(verification.get("certified_by_email") or "unknown"))),
            ("Daily check", html.escape(str(verification.get("check_health") or "none"))),
            ("Last check", _when(verification.get("last_check_at"), "never")),
        ]
        missing = verification.get("missing_columns")
        if missing:
            origin.append(
                ("Input columns missing in every row", html.escape(", ".join(missing_columns.qualified(missing))))
            )
        if verification.get("locked"):
            behind = verification.get("behind")
            lock = "Locked to an earlier version" if behind else "Locked to this version"
            if reason == "certification_revoked":
                lock = "The locked version was revoked, numbers are hidden; unlock to follow"
            if behind:
                origin = [*origin[:2], ("Daily check", "not checked for an earlier version")]
            origin.append(("Version lock", lock))
    else:
        origin = [
            ("Metric", _numbers_metric(item, verification)),
            ("Approved by", html.escape(str(verification.get("approved_by_email") or "unknown"))),
        ]
    facts = [
        *origin,
        ("Data as of", _when(verification.get("data_as_of"), "unknown")),
        ("Valid until", _when(verification.get("expires_at"), "not applicable")),
        ("Checked at", _when(verification.get("checked_at"))),
        ("Result id", html.escape(str(verification.get("result_id") or "none"))),
    ]
    if item.get("filters"):
        facts.insert(1, ("Filters", html.escape(json.dumps(item["filters"], sort_keys=True, default=str))))
    rows = "".join(f"<dt>{html.escape(k)}</dt><dd>{v}</dd>" for k, v in facts)
    values = ""
    if item.get("rows"):
        head = "".join(f"<th>{_numbers_cell(c)}</th>" for c in item["columns"])
        body = "".join("<tr>" + "".join(f"<td>{_numbers_cell(v)}</td>" for v in row) + "</tr>" for row in item["rows"])
        more = ""
        if item.get("total_rows", 0) > len(item["rows"]):
            more = f'<p class="empty">first {len(item["rows"])} of {int(item["total_rows"])} rows</p>'
        values = f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{more}"
    elif item.get("error"):
        values = f'<p class="empty">{html.escape(str(item["error"]))}</p>'
    detail = item.get("detail")
    sql = ""
    if detail:
        tables = ", ".join(html.escape(str(d.get("table_id"))) for d in detail.get("dependencies") or [])
        sql = (
            f"<details><summary>How it was computed</summary><dl><dt>Reads</dt><dd>{tables}</dd></dl>"
            f"<pre>{html.escape(str(detail.get('compiled_sql') or ''))}</pre></details>"
        )
    kind = "head" if status in ("verified", "verified_narrowed") else ""
    origin_note = ""
    if item.get("pending"):
        values = '<p class="empty">Not computed yet. Open the document to run its queries, then check again.</p>'
    elif item.get("mode") == "viewer":
        stamp = _when(item.get("refreshed_at"), "unknown")
        lead = "This result" if item.get("exact") else "Your latest result"
        origin_note = f'<p class="empty">{lead}, computed {stamp}.</p>'
    note_html = f'<p class="empty">{html.escape(note)}</p>' if note else ""
    next_step = _numbers_next_step(item, request)
    return (
        f'<section class="num"><h2>{html.escape(str(item["name"]))}</h2>'
        f'<div class="hero-meta">{_badge(label, kind)}</div>{note_html}{next_step}{origin_note}'
        f"<dl>{rows}</dl>{values}{sql}</section>"
    )


def _numbers_metric(item: dict, verification: dict) -> str:
    metric_id = verification.get("metric_id")
    if not metric_id:
        return "none: this number comes from the author's own SQL"
    name = html.escape(str(verification.get("metric_name") or metric_id))
    href = item.get("metric_href")
    if href:
        return f'<a href="{html.escape(href, quote=True)}" rel="noopener">{name}</a>'
    return name


def numbers_page(
    share_id: str,
    title: str,
    items: list[dict],
    *,
    base_url: str = "",
    brand: str = "Agnes",
    request: dict | None = None,
) -> str:
    safe_id = html.escape(share_id, quote=True)
    safe_brand = html.escape(brand)
    body = (
        "".join(_numbers_item(item, request) for item in items)
        or '<p class="empty">This document shows no live numbers.</p>'
    )
    return _page(
        f"Check the numbers \u2014 {title}",
        _NUMBERS_CSS,
        f"""<main>
<h1>Check the numbers</h1>
<p class="lead">{html.escape(title)} &middot; <code>{safe_id}</code></p>
<p class="lead">This page is written by {safe_brand}, not by the document's author. A number is
<strong>verified</strong> only when it comes from a metric approved by its owner, from data
{safe_brand} can trace and that is still fresh enough.</p>
{body}
<div class="hero-links"><a class="primary" href="/p/{safe_id}">back to the document</a></div>
<footer><span>{safe_brand} &middot; Artifacts</span></footer>
</main>
<script src="/_static/when.js"></script>""",
    )


# ---------------------------------------------------------------------------
# review
# ---------------------------------------------------------------------------


#: The iframe ``sandbox`` of the two reader-host pages that embed
#: ``/review/frame`` (review, visual diff). ``allow-popups`` +
#: ``allow-popups-to-escape-sandbox`` let a link in the document open as an
#: ordinary new tab (``review-helper.js`` sends every non-fragment link
#: there): a link navigating the frame itself lands on a page that refuses
#: to be framed. Never ``allow-same-origin`` — that would hand author script
#: this page's DOM and the reader's session.
REVIEW_FRAME_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox"


def review_page(
    share_id: str,
    title: str,
    *,
    version: int | None,
    comments_open: bool,
    signed_in: bool,
    base_url: str = "",
    closed_note: str = "Comments are closed for you on this artifact.",
    comment_flow: bool = False,
    embeds: bool = False,
    page_id: str | None = None,
    revision: int | None = None,
    head_revision: int | None = None,
    identity: str | None = None,
    sign_out_csrf: str | None = None,
    guest_note: str | None = None,
    draft_reader: str = "",
    lang: str | None = None,
) -> str:
    """The trusted review shell served at ``/p/{share_id}/review`` (spec §8.4).

    The page ships no author content of its own: the document arrives in a
    sandboxed ``<iframe src="/p/{share_id}/review/frame?v=n">`` — an opaque
    origin, because the ``sandbox`` directive in the frame's OWN CSP has no
    ``allow-same-origin``. The two sides exchange nothing but ``postMessage``
    envelopes, and this side keeps the comment authority and every rendered
    thread body.

    ``signed_in`` only chooses which banner shows; the server
    has already decided what the caller may do, and ``review.js`` learns the
    truth from the API's own answers rather than from these flags.
    ``comments_open`` decides only the FIRST paint: with it off, the
    passage hint and the composers start hidden and ``closed_note`` shows in
    their place, so a reader who may not comment is never invited to.
    """
    safe_id = html.escape(share_id, quote=True)
    page_attrs = ""
    doc_base = f"/p/{safe_id}"
    versions_href = f"/p/{safe_id}/versions?format=html"
    markdown_href = f"/p/{safe_id}/export/markdown"
    if page_id is not None and revision is not None:
        safe_page = html.escape(quote(page_id, safe=""), quote=True)
        doc_base = f"/p/{safe_id}/pages/{safe_page}"
        frame_src = f"{doc_base}/review/frame?v={int(revision)}"
        versions_href = f"{doc_base}/versions?format=html"
        markdown_href = f"{doc_base}/export/markdown?version={int(revision)}"
        page_attrs = (
            f' data-page="{html.escape(page_id, quote=True)}" data-revision="{int(revision)}"'
            f' data-head="{int(head_revision if head_revision is not None else revision)}"'
        )
    else:
        frame_src = f"/p/{safe_id}/review/frame" + (f"?v={int(version)}" if version else "")
    if lang:
        frame_src += ("&" if "?" in frame_src else "?") + html.escape(urlencode({"lang": lang}), quote=True)
    who = html.escape(
        identity
        if identity
        else "You are signed in on this host."
        if signed_in
        else "Sign in to this Agnes instance to comment."
    )
    drafts_tag = '\n<script src="/_static/guest-drafts.js"></script>' if draft_reader else ""
    sign_out = (
        guest_sign_out_form(share_id, sign_out_csrf, "btn btn-sm", draft_reader=draft_reader)
        if identity and sign_out_csrf
        else ""
    )
    copy_button = (
        '<button type="button" class="btn btn-sm rv-iconbtn" id="rv-copy-quote" '
        'aria-label="Copy the passage" title="Copy the passage"><svg viewBox="0 0 16 16" width="14" '
        'height="14" aria-hidden="true" focusable="false"><path d="M5 2h8v9H5zM3 5v9h8"/></svg></button>'
        if comment_flow
        else ""
    )

    def key_hint(hint_id: str) -> str:
        return f'<span class="rv-keyhint" id="{hint_id}"></span>' if comment_flow else ""

    flow_attr = ' data-comment-flow="1"' if comment_flow else ""
    guest_note_html = f'\n<p class="rv-hint" data-guest-note>{html.escape(guest_note)}</p>' if guest_note else ""
    embeds_tag = '\n<script src="/_static/review-embed.js"></script>' if embeds else ""

    body = f"""<div class="rv" id="rv-root">
<header class="rv-top">
<span class="rv-brand">Agnes &middot; Review</span>
<span class="badge" id="rv-head">loading&hellip;</span>
<span class="spacer"></span>
<a class="btn btn-sm" href="{doc_base}">Open document</a>
<a class="btn btn-sm" href="{versions_href}">Versions</a>
<a class="btn btn-sm" href="{markdown_href}">Markdown</a>
<button type="button" class="btn btn-sm" id="rv-toggle">Comments</button>
</header>
<div class="rv-body">
<div class="rv-doc">
<iframe id="rv-frame" title="{html.escape(title, quote=True)}"
  sandbox="{REVIEW_FRAME_SANDBOX}" src="{frame_src}"></iframe>
</div>
<aside class="rv-side" id="rv-side" aria-label="Comments">
<div class="rv-mhead">
<strong id="rv-mtitle">Comments</strong>
<button type="button" class="btn btn-sm" id="rv-mclose">Close</button>
</div>
<div class="rv-info">
<h2>who you are</h2>
<p class="rv-hint" id="rv-identity">{who}</p>{sign_out}
<h2>comment</h2>{guest_note_html}
<p class="rv-hint" id="rv-closed"{"" if not comments_open else " hidden"}>{html.escape(closed_note)}</p>
</div>
<div id="rv-composer" hidden>
<div class="rv-quoterow">
<div class="rv-quote" id="rv-quote"></div>{copy_button}
</div>
<div class="rv-retarget" id="rv-retarget" hidden>
<button type="button" class="btn btn-sm" id="rv-retarget-go">Comment on this passage instead</button>
</div>
<label for="rv-comment">Your comment</label>
<textarea class="rv-field" id="rv-comment"
  placeholder="What about this passage?"></textarea>
<div class="rv-actions">
<button type="button" class="btn btn-primary btn-sm" id="rv-post">Post</button>{key_hint("rv-post-hint")}
<button type="button" class="btn btn-sm" id="rv-cancel">Cancel</button>
</div>
<p class="err" id="rv-composer-error" hidden></p>
</div>
<p class="rv-hint" id="rv-hint"{"" if comments_open else " hidden"}>Select any text in the document to comment
on a passage, or write a comment on the whole document below. Passage
comments stay attached to the version they were made on, so one made on an
older version may no longer match this text.</p>
<div id="rv-doc-composer" hidden>
<label for="rv-doc-comment">Comment on the whole document (Markdown)</label>
<textarea class="rv-field" id="rv-doc-comment"
  placeholder="Your overall notes, or a complete suggested text"></textarea>
<div class="rv-actions">
<button type="button" class="btn btn-primary btn-sm" id="rv-doc-post">Post</button>{key_hint("rv-doc-post-hint")}
</div>
<p class="err" id="rv-doc-error" hidden></p>
</div>
<div class="rv-threadsec">
<h2>Comments</h2>
<div class="rv-filterbar">
<span class="rv-when" id="rv-count"></span>
<div class="rv-filters" id="rv-filters" hidden>
<div class="rv-fmenu" id="rv-fmenu">
<button type="button" class="btn btn-sm rv-iconbtn" id="rv-filter-btn" aria-haspopup="true"
  aria-expanded="false" aria-controls="rv-filter-pop" aria-label="Filter and sort comments"
  title="Filter and sort comments"><svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"
  focusable="false"><path d="M2 3h12l-4.6 5.4v4.1l-2.8 1.5V8.4z"/></svg></button>
<div class="rv-filter-pop" id="rv-filter-pop" role="group" aria-label="Filter and sort comments" hidden>
<label for="rv-status-filter">Status</label>
<select class="rv-field rv-select" id="rv-status-filter">
<option value="all">All statuses</option>
<option value="open">Open</option>
<option value="addressed">Addressed</option>
<option value="dismissed">Dismissed</option>
</select>
<label for="rv-sort">Order</label>
<select class="rv-field rv-select" id="rv-sort">
<option value="newest">Newest first</option>
<option value="oldest">Oldest first</option>
</select>
<div class="rv-people" id="rv-people" hidden>
<label for="rv-people-search">People</label>
<div class="rv-people-field" id="rv-people-field">
<input class="rv-field" id="rv-people-search" type="search" autocomplete="off"
  placeholder="Search people">
<ul class="rv-people-list" id="rv-people-list" aria-label="Filter by person" hidden></ul>
</div>
</div>
<button type="button" class="btn btn-sm" id="rv-clear-filters" hidden>Clear filters</button>
</div>
</div>
</div>
</div>
<ul class="rv-chips" id="rv-chips" aria-label="Active filters"></ul>
<p class="err" id="rv-error" hidden></p>
<p class="empty" id="rv-empty" hidden>No comments yet.</p>
<p class="empty" id="rv-nomatch" hidden>No comments match these filters.</p>
<ul class="rv-threads" id="rv-threads"></ul>
</div>
</aside>
</div>
<div class="rv-backdrop" id="rv-backdrop"></div>
<div class="rv-mbar" id="rv-mbar">
<button type="button" class="btn btn-sm" id="rv-mcount">No comments yet</button>
<span class="spacer"></span>
<button type="button" class="btn btn-sm" id="rv-mback" hidden>Back to comment</button>
<button type="button" class="btn btn-primary btn-sm" id="rv-maction"{"" if comments_open else " hidden"}>Comment</button>
</div>
<p class="rv-live rv-note" id="rv-note" role="status" hidden></p>
<div class="rv-live" id="rv-live" hidden>
<span id="rv-live-text">A newer version of this artifact has been
published.</span>
<button type="button" class="btn btn-sm btn-primary" id="rv-live-go">Show
it</button>
</div>
</div>
<link rel="stylesheet" href="/_static/review.css">
<script src="/_static/marked.min.js"></script>
<script src="/_static/markdown-safe.js"></script>
<script src="/_static/when.js"></script>{drafts_tag}
<script src="/_static/review.js" data-share="{safe_id}"{flow_attr}{page_attrs}
  data-origin="{html.escape(base_url.rstrip("/"), quote=True)}"></script>{embeds_tag}
{agent_note(base_url, share_id) if base_url else ""}"""
    return _page(f"Review — {title}", _CONTROLS_CSS + _AGENT_NOTE_CSS, body)


_RESPOND_CSS = """
.rs{max-width:44rem;margin:2rem auto;padding:0 1rem}
.rs h1{font-size:1.4rem;margin:.2rem 0 .8rem}
.rs-preview{border:1px solid var(--line,#d0d7de);border-radius:6px;padding:.8rem 1rem;margin:1rem 0;overflow-wrap:anywhere}
.rs-actions{display:flex;gap:.6rem;margin-top:1rem}
.rs-title{font-weight:600;margin:0 0 .5rem}
"""

_RESPOND_NOTES = {
    "anonymous": "Sign in to this Agnes instance to send an answer, then use the document's save button again.",
    "read_only": "You are viewing as another person, read-only: answers cannot be sent.",
    "disabled": "This document does not accept answers.",
    "closed": "Answers are closed for you on this artifact.",
}


def render_respond_page(
    share_id: str,
    title: str,
    *,
    state: str,
    reader_name: str,
    audience: str,
    max_bytes: int,
    reader: str = "",
) -> str:
    safe_id = html.escape(share_id, quote=True)
    if state == "ready":
        lead = (
            f"This answer will be saved as a comment under your name, <strong>{html.escape(reader_name)}</strong>. "
            f"Visible to: {html.escape(audience)}."
        )
        actions = (
            '<button type="button" class="btn btn-primary" id="rs-send" hidden>Send</button>'
            '<button type="button" class="btn" id="rs-cancel">Cancel</button>'
        )
    else:
        lead = html.escape(_RESPOND_NOTES.get(state, _RESPOND_NOTES["closed"]))
        actions = '<button type="button" class="btn" id="rs-cancel">Close</button>'
    max_bytes_text = str(int(max_bytes))
    body = f"""<div class="rs" id="rs-root" data-state="{html.escape(state, quote=True)}" data-share="{safe_id}"
  data-max-bytes="{html.escape(max_bytes_text, quote=True)}"{_html_attr("data-reader", reader) if reader else ""}>
<div class="rule">answer to {html.escape(title)}</div>
<h1>Send your answer</h1>
<p id="rs-lead">{lead}</p>
<p id="rs-error" role="alert" hidden>This answer could not be read.</p>
<div id="rs-preview" class="rs-preview" hidden></div>
<p id="rs-status" role="status" hidden></p>
<div class="rs-actions">{actions}</div>
<p id="rs-done" hidden>Saved. <a href="/p/{safe_id}/review">Open the review page</a></p>
</div>
<script src="/_static/marked.min.js"></script>
<script src="/_static/markdown-safe.js"></script>
<script src="/_static/respond.js"></script>"""
    return _page(f"Send your answer — {title}", _CONTROLS_CSS + _RESPOND_CSS, body)


# ---------------------------------------------------------------------------
# visual diff
# ---------------------------------------------------------------------------


def visual_diff_page(
    share_id: str,
    older: int,
    newer: int,
    *,
    older_title: str = "",
    newer_title: str = "",
    added: int | None = None,
    removed: int | None = None,
) -> str:
    """Two versions of one artifact side by side, as they look.

    Each side is the sandboxed ``/review/frame`` route rather than the Hub's
    ``srcdoc``: author HTML never enters this document's bytes, and the §8.1
    header set (which a ``srcdoc`` string cannot carry) governs both frames.
    """
    safe_id = html.escape(share_id, quote=True)
    if added is None or removed is None:
        stats = '<span class="vd-stat">line counts unavailable</span>'
    else:
        stats = (
            '<span class="vd-stat">'
            f'<span class="vd-added">+{int(added)}</span> '
            f'<span class="vd-removed">-{int(removed)}</span></span>'
        )

    def pane(side: str, number: int, other: int, title: str) -> str:
        return (
            '<section class="vd-pane">'
            f'<div class="vd-head">{_badge(f"v{number}", "version")}'
            f'<span class="vd-title">{html.escape(title or "untitled")}</span></div>'
            f'<iframe id="vd-{side}" name="{side}" sandbox="{REVIEW_FRAME_SANDBOX}" '
            f'title="{html.escape(f"v{number} — {title}", quote=True)}" '
            f'src="/p/{safe_id}/review/frame?v={int(number)}&amp;vs={int(other)}"></iframe>'
            "</section>"
        )

    body = f"""<div class="vd">
<header class="vd-top">
<span class="vd-brand">Agnes &middot; Visual diff</span>
{_badge(f"v{older} → v{newer}")}
{stats}
<span class="spacer"></span>
<label class="vd-sync"><input type="checkbox" id="vd-scroll-sync" checked> Scroll both versions together</label>
<a class="btn btn-sm" href="/p/{safe_id}/versions?format=html">Versions</a>
<a class="btn btn-sm" href="/p/{safe_id}/diff/{int(older)}..{int(newer)}?format=html">Text diff</a>
</header>
<div class="vd-body">{pane("older", older, newer, older_title)}{pane("newer", newer, older, newer_title)}</div>
</div>
<script src="/_static/visual-diff.js"></script>"""
    return _page(f"Visual diff — v{older} vs v{newer}", _CONTROLS_CSS + _VISUAL_DIFF_CSS, body)


# ---------------------------------------------------------------------------
# design systems
# ---------------------------------------------------------------------------


def design_systems_page(
    rows: list[dict], *, base_url: str = "", next_url: str | None = None, is_continuation: bool = False
) -> str:
    """The host's public design-system gallery (``GET /ds``).

    ``rows`` is exactly what ``GET /ds?format=json`` answers with: swatches
    are already resolved to concrete colours server-side, so nothing here
    parses tokens. Every value is escaped — a name, a slug and a description
    all come from a design system's author — and a colour is re-checked with
    :func:`src.artifacts.designkit.is_safe_css_color` before it is
    interpolated into an inline ``style``, because that one lands on Agnes's
    own origin rather than in a sandbox.
    """
    from src.artifacts.designkit import is_safe_css_color

    cards = []
    for row in rows:
        chips = []
        swatches = row.get("swatches") or {}
        for role, colour in swatches.items():
            values = colour if isinstance(colour, list) else [colour]
            for value in values:
                if is_safe_css_color(value):
                    chips.append(
                        f'<i title="{html.escape(str(role), quote=True)}" '
                        f'style="background:{html.escape(str(value), quote=True)}"></i>'
                    )
        meta = [f"<code>{html.escape(str(row.get('slug') or ''))}</code>"]
        if row.get("head_version") is not None:
            meta.append(_badge(f"v{row['head_version']}"))
        updated = str(row.get("updated_at") or "")[:10]
        if updated:
            meta.append(f"updated {html.escape(updated)}")
        description = (
            f'<p class="gal-desc">{html.escape(str(row["description"]))}</p>' if row.get("description") else ""
        )
        strip = f'<div class="gal-strip">{"".join(chips)}</div>' if chips else ""
        ref = html.escape(str(row.get("slug") or row.get("id") or ""), quote=True)
        cards.append(
            '<div class="card gal-card">'
            f'<h3><a href="/ds/{ref}">{html.escape(str(row.get("name") or ref))}</a></h3>'
            f'<p class="gal-meta">{" &middot; ".join(meta)}</p>{description}{strip}'
            f'<p class="gal-links"><a href="/ds/{ref}">style guide</a>'
            f'<a href="/ds/{ref}/bundle">bundle</a>'
            f'<a href="/ds/{ref}/starter">starter</a></p>'
            "</div>"
        )
    listing = (
        f'<div class="grid">{"".join(cards)}</div>'
        if cards
        else '<p class="note">No design system is registered on this instance yet. '
        "An owner registers one with <code>POST /api/design-systems</code>.</p>"
    )
    if not cards and is_continuation:
        listing = '<p class="note">No more design systems. <a href="/ds">Back to the gallery</a>.</p>'
    why = "".join(
        [
            _card(
                "Say it once",
                "&ldquo;Publish this as a report in the corporate design, version 2.&rdquo; "
                "That sentence is the whole instruction: the agent lists the design "
                "systems, pulls the one you named and writes the document against it.",
            ),
            _card(
                "Never drifts",
                "A design system version is immutable, and every artifact records "
                "the version it was written in. A brand refresh is a new version, not "
                "a silent edit under everything already published.",
            ),
            _card(
                "Presented, not just stored",
                "Each system gets a live style guide at <code>/ds/{ref}</code>, a place "
                "in this gallery, and a shared <code>--ds-*</code> variable layer any "
                "document can be re-skinned with.",
            ),
        ]
    )
    return _page(
        "Design systems — Agnes",
        _GALLERY_CSS + _AGENT_NOTE_CSS,
        "<main>"
        '<section class="hero"><h1>Design systems</h1>'
        '<p class="lead">Register your brand once &mdash; design tokens, a written '
        "style guide, a library of HTML components &mdash; and every artifact an "
        "agent writes comes out on-brand: versioned, stamped with the design system "
        "it used, and presented here as a live style guide.</p></section>"
        '<h2 class="label">why</h2>'
        f'<div class="grid">{why}</div>'
        '<h2 class="label">the gallery</h2>'
        f"{listing}"
        + (f'<p><a rel="next" href="{html.escape(next_url, quote=True)}">Next page</a></p>' if next_url else "")
        + '<footer><span>Agnes &middot; Artifacts</span><span class="spacer"></span>'
        f'<a href="{html.escape(base_url.rstrip("/"), quote=True)}/llms.txt">for agents</a></footer>'
        "</main>",
    )


def design_system_page(meta: dict, version_numbers: list[int], selected: int, srcdoc: str) -> str:
    """Agnes chrome around one design system's sandboxed style guide.

    ``srcdoc`` is the rendered style guide for the selected version. It is
    author content, so it only ever reaches the browser inside the sandboxed
    iframe below (no ``allow-same-origin``) — the one place in this module
    where author markup enters a chrome document, and the reason it is
    attribute-escaped rather than written as markup.
    """
    ref = html.escape(str(meta.get("slug") or meta.get("id") or ""), quote=True)
    picker = " ".join(
        f'<a href="/ds/{ref}?v={n}"' + (' aria-current="true"' if n == selected else "") + f">v{n}</a>"
        for n in sorted(version_numbers)
    )
    machine = "".join(
        f"<code>/ds/{ref}{suffix}?v={selected}</code>"
        for suffix in ("/bundle", "/tokens", "/css", "/starter", "/guidance")
    )
    return _page(
        f"{meta.get('name') or ref} — design system",
        _GALLERY_CSS,
        "<main>"
        f"<h1>{html.escape(str(meta.get('name') or ref))}</h1>"
        f"<p><code>{ref}</code> &middot; {_badge(f'v{selected}')}"
        + (f" &middot; {html.escape(str(meta.get('description')))}" if meta.get("description") else "")
        + "</p>"
        f'<p class="ds-picker">Versions: {picker}</p>'
        '<iframe class="ds-frame" title="Design system style guide" '
        'sandbox="allow-scripts allow-popups" '
        f'srcdoc="{html.escape(srcdoc, quote=True)}"></iframe>'
        '<h2 class="label">machine access</h2>'
        f'<div class="ds-machine">{machine}</div>'
        '<footer><span>Agnes &middot; Artifacts</span><span class="spacer"></span>'
        '<a href="/ds">gallery</a></footer>'
        "</main>",
    )


__all__ = [
    "DEFAULT_FAVICON",
    "DOCUMENT_HELP",
    "HELP_DOCUMENTS",
    "READER_MENU_LABEL",
    "agent_head_links",
    "agent_note",
    "ai_access_instructions",
    "ai_head_snippet",
    "ai_hint_comment",
    "design_system_page",
    "design_systems_page",
    "embed_gate_page",
    "favicon_file",
    "favicon_link",
    "numbers_page",
    "present_script_tag",
    "read_notice_script_tag",
    "reader_menu_script_tag",
    "render_respond_page",
    "review_page",
    "sign_in_page",
    "unlock_page",
    "versions_page",
    "visual_diff_page",
]


GUEST_FRAME_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads"

_GUEST_EMBED_PLAYER = '\n<script src="/_static/review-embed.js" data-frame="gr-frame"></script>'

_GUEST_STATUS = {"final": ("Final", "final"), "draft": ("Draft", "draft"), "review": ("In review", "draft")}


def _guest_contents(items: list[dict]) -> str:
    if len(items) < 2:
        return ""
    rows = []
    for item in items:
        current = ' aria-current="page"' if item.get("current") else ""
        depth = min(int(item.get("depth") or 0), 4)
        rows.append(
            f'<a class="gr-item" style="--depth:{depth}" href="{html.escape(item["url"], quote=True)}"{current}>'
            f"{html.escape(str(item['title']))}</a>"
        )
    return (
        '<nav class="gr-contents" id="gr-contents" aria-label="Contents">'
        '<p class="gr-label">Contents</p>' + "".join(rows) + "</nav>"
    )


def _guest_brand_mark() -> str:
    from app.instance_config import get_instance_logo_mark_svg, get_instance_logo_svg
    from app.web.rail_model import _logo_image_uri

    uri = _logo_image_uri(get_instance_logo_mark_svg()) if get_instance_logo_svg() else None
    uri = uri or _data_uri(_STATIC_ROOT / "img" / "agnes-orb.webp")
    return f'<img class="gr-mark" src="{html.escape(uri, quote=True)}" alt="" width="24" height="24">' if uri else ""


_GUEST_ICONS = {
    "present": '<path d="M7 5l12 7-12 7z"/>',
    "comments": '<path d="M4 5h16v11H9l-5 4z"/>',
    "warn": '<path d="M12 3l9 17H3z"/><path d="M12 10v4M12 17v.5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.5"/>',
}


def _guest_icon(name: str) -> str:
    return f'<svg class="gr-svg" viewBox="0 0 24 24" aria-hidden="true">{_GUEST_ICONS[name]}</svg>'


def _guest_date(value: str | None) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return html.escape(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    return f"{moment.strftime('%b')} {moment.day}, {moment.year}"


@dataclass(frozen=True)
class GuestIdentity:
    label: str
    csrf_token: str
    comments_url: str
    draft_reader: str = ""


def guest_sign_out_form(share_id: str, csrf_token: str, button_class: str, *, draft_reader: str = "") -> str:
    action = html.escape(_guest_path(share_id, "/signout"), quote=True)
    reader = _html_attr("data-draft-reader", draft_reader) if draft_reader else ""
    return (
        f'<form method="post" action="{action}" data-guest-signout{reader}>{_csrf_field(csrf_token)}'
        f'<button type="submit" class="{html.escape(button_class, quote=True)}">Sign out</button></form>'
    )


def guest_reader_page(
    *,
    share_id: str,
    title: str,
    page_title: str | None,
    version: int | None,
    latest_version: int | None,
    status: str,
    link_ends_at: str | None,
    valid_until: dict | None,
    owner_name: str,
    updated_at: object,
    contents: list[dict],
    frame_src: str,
    sign_in_url: str,
    instance_name: str,
    hidden: set[str],
    presentable: bool,
    markdown_url: str,
    copy_url: str,
    xlsx_url: str | None = None,
    passage_url: str | None = None,
    theme: str = "blue",
    look_next: bool = False,
    theme_head: str = "",
    head_prefix: str = "",
    embeds: bool = False,
    guest: GuestIdentity | None = None,
    signed_in_comments_url: str | None = None,
    tail: str = "",
    draft_reader: str = "",
    draft_page: str = "",
    resumed: bool = False,
    draft_load: str = "",
) -> str:
    shown = f"{title} › {page_title}" if page_title else title
    label, tone = _GUEST_STATUS.get(status, (status.replace("_", " ").capitalize(), "draft"))
    older = bool(version and latest_version and version < latest_version)
    version_chip = (
        f'<span class="gr-chip{" gr-chip--older" if older else ""}">Version {int(version)}</span>' if version else ""
    )
    status_chip = f'<span class="gr-status gr-status--{tone}">{html.escape(label)}</span>' if status else ""
    updated = _when(updated_at)
    byline = (
        f'<span class="gr-by">Shared by {html.escape(owner_name)}'
        + (f" · updated {updated}" if updated else "")
        + "</span>"
    )
    notices = []
    if older:
        latest = "/p/" + quote(share_id, safe="") + "?latest=1"
        reading = f"You're reading Version {int(version or 0)}."
        if resumed:
            reading = f"You're reading Version {int(version or 0)}, where your unsent answers are."
        notices.append(
            f'<div class="gr-notice gr-notice--info" role="note">{_guest_icon("info")}<span><strong>'
            f"{reading}</strong> The latest is Version {int(latest_version or 0)}. "
            f'<a href="{html.escape(latest, quote=True)}">Read the latest</a></span></div>'
        )
    if draft_reader:
        notices.append(
            f'<div class="gr-notice gr-notice--info" id="gr-elsewhere" role="status" hidden>{_guest_icon("info")}'
            '<span><strong id="gr-elsewhere-text"></strong> <a id="gr-elsewhere-open" href="#">Open it</a> · '
            '<button type="button" class="gr-inline" id="gr-elsewhere-discard">Discard unsent answers</button></span></div>'
        )
    if link_ends_at:
        notices.append(
            f'<div class="gr-notice gr-notice--info" role="note">{_guest_icon("info")}<span><strong>'
            f"This link stops working on {_guest_date(link_ends_at)}.</strong></span></div>"
        )
    if valid_until:
        headline = "This may be out of date." if valid_until.get("ended") else "This is due for review soon."
        notices.append(
            f'<div class="gr-notice" role="note">{_guest_icon("warn")}<span><strong>{headline}</strong> '
            f"Valid until {_guest_date(valid_until.get('date'))}. Check with its owner before relying on it.</span></div>"
        )
    show_present = presentable and "present" not in hidden
    show_comments = "comment" not in hidden
    present = (
        f'<button type="button" class="gr-btn gr-wide" data-gr="present">{_guest_icon("present")}Present</button>'
        if show_present
        else ""
    )
    comments = (
        '<button type="button" class="gr-btn gr-wide" data-gr="comments" aria-expanded="false"'
        f' aria-controls="gr-panel">{_guest_icon("comments")}Comments</button>'
        if show_comments
        else ""
    )
    menu_items = []
    if len(contents) > 1:
        menu_items.append(
            '<button type="button" role="menuitem" class="gr-narrow" data-gr="contents">Contents</button>'
        )
    if show_present:
        menu_items.append('<button type="button" role="menuitem" class="gr-narrow" data-gr="present">Present</button>')
    if show_comments:
        menu_items.append(
            '<button type="button" role="menuitem" class="gr-narrow" data-gr="comments">Comments</button>'
        )
    if "copy_link" not in hidden:
        menu_items.append('<button type="button" role="menuitem" data-gr="copy-link">Copy link</button>')
    if "markdown" not in hidden:
        menu_items.append(
            f'<a role="menuitem" href="{html.escape(markdown_url, quote=True)}" download>Download as Markdown</a>'
        )
    if xlsx_url and "xlsx" not in hidden:
        menu_items.append(f'<a role="menuitem" href="{html.escape(xlsx_url, quote=True)}" download>Download xlsx</a>')
    if "copy_for_ai" not in hidden:
        menu_items.append('<button type="button" role="menuitem" data-gr="copy-ai">Copy for ChatGPT or Claude</button>')
    menu = (
        '<div class="gr-more"><button type="button" class="gr-icon" data-gr="menu" aria-haspopup="menu"'
        ' aria-expanded="false" aria-label="More">&#8943;</button>'
        '<div class="gr-menu" id="gr-menu" role="menu" hidden>' + "".join(menu_items) + "</div></div>"
        if menu_items
        else ""
    )
    contents_html = _guest_contents(contents)
    sign_in = html.escape(sign_in_url, quote=True)
    panel_body = (
        '<p class="gr-panel-title">Comments open on their own page</p>'
        "<p>Read the discussion there, and comment if your invitation allows it.</p>"
        f'<a class="gr-btn gr-primary" href="{html.escape(guest.comments_url, quote=True)}" data-guest-comments>'
        "Open comments</a>"
        if guest is not None
        else '<p class="gr-panel-title">Sign in to see comments</p>'
        f"<p>Only people who can open this document in {html.escape(instance_name)} see its comments.</p>"
        f'<a class="gr-btn gr-primary" href="{sign_in}">Sign in</a>'
    )
    if signed_in_comments_url:
        panel_body = (
            '<p class="gr-panel-title">Comments open on their own page</p>'
            "<p>Read the discussion there, and comment if the owner allows it.</p>"
            f'<a class="gr-btn gr-primary" href="{html.escape(signed_in_comments_url, quote=True)}">'
            "Open comments</a>"
        )
    panel = (
        '<aside class="gr-panel" id="gr-panel" aria-label="Comments" hidden>'
        '<div class="gr-panel-head"><strong>Comments</strong>'
        '<button type="button" class="gr-icon" data-gr="comments" aria-label="Close comments">&times;</button></div>'
        f'<div class="gr-panel-body">{panel_body}</div></aside>'
    )
    sign_in_button = f'<a class="gr-btn gr-primary" href="{sign_in}">Sign in</a>'
    if signed_in_comments_url:
        sign_in_button = ""
    if guest is not None:
        disclosure = f"Signed in as {guest.label}. Your reads of this document are recorded under this name."
        sign_in_button = (
            f'<span class="gr-chip" data-guest-state="guest" title="{html.escape(disclosure, quote=True)}">'
            f"{html.escape(guest.label)}</span>"
            + guest_sign_out_form(share_id, guest.csrf_token, "gr-btn", draft_reader=guest.draft_reader)
        )
        byline = byline.replace("</span>", " · reads are recorded</span>", 1)
    passage_attr = f' data-passage-url="{html.escape(passage_url, quote=True)}"' if passage_url else ""
    draft_attr = ""
    draft_chip = ""
    if draft_reader:
        draft_attr = (
            _html_attr("data-draft-reader", draft_reader)
            + _html_attr("data-draft-version", str(int(version)) if version else "")
            + _html_attr("data-draft-page", draft_page)
            + _html_attr("data-draft-load", draft_load)
        )
        draft_chip = '<span class="gr-draft" id="gr-draft" role="status"></span>'
    drafts_script = (
        '\n<script src="/_static/guest-drafts.js"></script>'
        if draft_reader or (guest is not None and guest.draft_reader)
        else ""
    )
    body = f"""<div class="gr" data-share="{html.escape(share_id, quote=True)}"
 data-copy-url="{html.escape(copy_url, quote=True)}"{passage_attr}{draft_attr} data-title="{html.escape(page_title or title, quote=True)}">
<header class="gr-bar">
<div class="gr-left">
{_guest_brand_mark()}
<h1 class="gr-title">{html.escape(shown)}</h1>
{version_chip}{status_chip}{draft_chip}{byline}
</div>
<div class="gr-right">
{present}{comments}
{sign_in_button}
{menu}
</div>
</header>
{"".join(notices)}
<div class="gr-body">
{contents_html}
<iframe class="gr-frame" id="gr-frame" title="{html.escape(shown, quote=True)}"
 sandbox="{GUEST_FRAME_SANDBOX}" allow="fullscreen" src="{html.escape(frame_src, quote=True)}"></iframe>
{panel}
</div>
<p class="gr-toast" id="gr-toast" role="status" hidden></p>
</div>
<script src="/_static/when.js"></script>{drafts_script}
<script src="/_static/guest-reader.js"></script>{_GUEST_EMBED_PLAYER if embeds else ""}{tail}"""
    return (
        _app_head(shown, theme=theme, look_next=look_next, theme_head_html=theme_head, head_prefix=head_prefix)
        + "</head>\n<body>\n"
        f"{body}\n"
        "</body>\n</html>\n"
    )


def guest_frame_script_tag() -> str:
    return '<script src="/_static/guest-frame.js"></script>'
