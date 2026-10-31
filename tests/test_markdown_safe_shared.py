"""The one markdown→HTML sanitizer, `components/markdown_safe.js` (ADR-PV-1).

`/chat` and every builder page that hosts `builder_shell.js` render markdown
through `AgnesMarkdown.render`. A second copy of the sanitizer is how the two
used to drift — the builder preview showed raw markdown while chat rendered
it — and a second `marked.parse()` → `innerHTML` path is a stored-XSS sink
(a co-presence peer's message renders through the same code). These tests
pin: chat.js keeps no sanitizer of its own; every shell page loads the parser,
the module and the sheet in an order that works; the blocklist did not shrink
in the move; and the module, run for real under node over the real vendored
`marked`, strips the known bypass corpus.

There is no jsdom here, so the DOM is a small hand-rolled shim. It is only
honest if it exercises the sanitizer's real walk, so it implements exactly
the surface the module touches — `createElement("template")`, `innerHTML`
parse/serialize, `content.querySelectorAll("*")` (document order, static),
`tagName`, `attributes`, `removeAttribute`, `remove()` — and refuses any
other selector rather than silently matching nothing.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "web" / "static" / "js" / "components" / "markdown_safe.js"
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"
MARKED = ROOT / "app" / "web" / "static" / "vendor" / "marked.min.js"
STATIC_JS = ROOT / "app" / "web" / "static" / "js"
TEMPLATES = ROOT / "app" / "web" / "templates"

# The blocklist as it stood in chat.js before the move, SMIL/foreignObject
# included. The module may grow it; it may never drop one.
_OLD_BLOCKLIST = {
    "script", "iframe", "object", "embed", "link", "meta",
    "style", "base", "form", "frame", "frameset", "template",
    "animate", "animatetransform", "animatemotion", "set", "foreignobject",
}  # fmt: skip


def _code_lines(src: str) -> str:
    """Source with whole-line comments dropped — the files explain `marked.parse()` in prose."""
    return "\n".join(ln for ln in src.splitlines() if not re.match(r"\s*(//|\*|/\*)", ln))


# ── contract ──────────────────────────────────────────────────────────────


def test_no_second_markdown_to_html_path():
    """`marked` is parsed in exactly one place; anything else rendering
    markdown into innerHTML goes through `AgnesMarkdown.render`."""
    offenders = []
    for path in [*STATIC_JS.rglob("*.js"), *TEMPLATES.rglob("*.html")]:
        if path == MODULE:
            continue
        code = _code_lines(path.read_text(encoding="utf-8"))
        if re.search(r"\bmarked\.parse(Inline)?\(|\bmarked\(", code):
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, f"marked parsed outside markdown_safe.js: {offenders}"


def test_the_blocklist_survived_the_move():
    block = re.search(r"_DANGEROUS_TAGS = new Set\(\[(.*?)\]\)", MODULE.read_text(encoding="utf-8"), re.DOTALL)
    assert block, "_DANGEROUS_TAGS moved — re-point this guard"
    tags = set(re.findall(r'"([a-z]+)"', block.group(1)))
    missing = _OLD_BLOCKLIST - tags
    assert not missing, f"{sorted(missing)} dropped from the blocklist"
    assert "svg" not in tags, "blocking <svg> closes the chart channel"


# ── executable ────────────────────────────────────────────────────────────

_DOM_SHIM = r"""
const VOID = new Set(['area','base','br','col','embed','hr','img','input','link','meta','source','track','wbr']);
class Text { constructor(t) { this.text = t; this.parent = null; } }
class El {
  constructor(tag) { this.tagName = tag; this.attributes = []; this.children = []; this.parent = null; }
  removeAttribute(name) { this.attributes = this.attributes.filter((a) => a.name !== name); }
  remove() { if (this.parent) { this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; } }
}
class Frag {
  constructor() { this.children = []; }
  querySelectorAll(sel) {
    if (sel !== '*') throw new Error('shim supports querySelectorAll("*") only, got ' + sel);
    const out = [];
    const walk = (n) => { for (const c of n.children) if (c instanceof El) { out.push(c); walk(c); } };
    walk(this);
    return out;
  }
}
const esc = (v) => v.replace(/&/g, '&amp;').replace(/"/g, '&quot;');
function serialize(n) {
  return n.children.map((c) => {
    if (c instanceof Text) return c.text;
    const attrs = c.attributes.map((a) => ` ${a.name}="${esc(a.value)}"`).join('');
    if (VOID.has(c.tagName.toLowerCase())) return `<${c.tagName}${attrs}>`;
    return `<${c.tagName}${attrs}>${serialize(c)}</${c.tagName}>`;
  }).join('');
}
function parse(html, root) {
  const stack = [root];
  const top = () => stack[stack.length - 1];
  const add = (n) => { n.parent = top(); top().children.push(n); };
  const tok = /<!--[\s\S]*?-->|<\/([A-Za-z][\w:-]*)\s*>|<([A-Za-z][\w:-]*)((?:\s+[^\s"'>\/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?)*)\s*(\/?)>|([^<]+|<)/g;
  let m;
  while ((m = tok.exec(html))) {
    if (m[1]) {
      const i = stack.map((n) => n.tagName && n.tagName.toLowerCase()).lastIndexOf(m[1].toLowerCase());
      if (i > 0) stack.length = i;
    } else if (m[2]) {
      const el = new El(m[2]);
      const ar = /([^\s"'>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
      let a;
      while ((a = ar.exec(m[3] || ''))) el.attributes.push({ name: a[1], value: a[2] ?? a[3] ?? a[4] ?? '' });
      add(el);
      if (!m[4] && !VOID.has(m[2].toLowerCase())) stack.push(el);
    } else if (m[5]) add(new Text(m[5]));
  }
}
global.window = global;
global.location = { href: 'https://agnes.test/review', origin: 'https://agnes.test' };
global.document = {
  createElement(tag) {
    if (tag !== 'template') throw new Error('shim creates <template> only');
    const content = new Frag();
    return {
      content,
      set innerHTML(h) { content.children = []; parse(h, content); },
      get innerHTML() { return serialize(content); },
    };
  },
};
"""


def _node(body: str, *, with_marked: bool = True) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    load = (
        f"const m = require({json.dumps(str(MARKED))});\nwindow.marked = {{ parse: m.parse || m.marked.parse }};\n"
        if with_marked
        else ""
    )
    script = _DOM_SHIM + load + MODULE.read_text(encoding="utf-8") + "\n" + body
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


_CORPUS = {
    "onerror": "<img src=x onerror=alert(1)>",
    "javascript_href": '<a href="javascript:alert(1)">x</a>',
    "smil_animate": '<svg><animate attributeName="href" values="javascript:x"/></svg>',
    "smil_set": '<svg><set attributeName="onload" to="alert(1)"/></svg>',
    "srcset": '<img srcset="x">',
    "foreign_object": "<svg><foreignObject><script>1</script></foreignObject></svg>",
    "style_url": '<span style="background:url(//evil/x)">x</span>',
    "markdown_js_link": "[click](javascript:alert(1))",
}


def test_the_bypass_corpus_is_stripped():
    out = _node(
        f"console.log(JSON.stringify(Object.fromEntries(Object.entries({json.dumps(_CORPUS)}).map(([k, v]) => [k, AgnesMarkdown.render(v)]))));"
    )
    assert "onerror" not in out["onerror"] and "<img" in out["onerror"], out["onerror"]
    assert "javascript:" not in out["javascript_href"] and "<a>x</a>" in out["javascript_href"]
    assert "animate" not in out["smil_animate"].lower() and "<svg>" in out["smil_animate"]
    assert "<set" not in out["smil_set"].lower()
    assert "srcset" not in out["srcset"] and "<img" in out["srcset"]
    assert "foreignobject" not in out["foreign_object"].lower() and "script" not in out["foreign_object"]
    assert "style" not in out["style_url"] and "<span>x</span>" in out["style_url"]
    assert "javascript:" not in out["markdown_js_link"]


def test_ordinary_markdown_and_a_chart_svg_come_through():
    out = _node(
        r"""
console.log(JSON.stringify({
  md: AgnesMarkdown.render('# Title\n\n- **one**\n- [link](https://example.com/x)\n'),
  svg: AgnesMarkdown.render('<svg viewBox="0 0 1 1"><path d="M 0 0 L 1 1"/></svg>'),
  empty: AgnesMarkdown.render(null),
}));
"""
    )
    assert "<h1>Title</h1>" in out["md"] and "<strong>one</strong>" in out["md"]
    assert 'href="https://example.com/x"' in out["md"]
    assert '<path d="M 0 0 L 1 1">' in out["svg"], "the chart channel must stay open"
    assert out["empty"] == ""


def test_decorate_runs_after_the_sanitizer_on_the_fragment():
    """The decorator sees the sanitized fragment and what it adds is not re-walked —
    chat's icon pass relies on exactly that order."""
    out = _node(
        r"""
let seen = null;
const html = AgnesMarkdown.render('<img src=x onerror=alert(1)>', (frag) => {
  seen = frag.querySelectorAll('*').flatMap((el) => el.attributes.map((a) => a.name));
  frag.querySelectorAll('*')[0].attributes.push({ name: 'data-decorated', value: '1' });
});
console.log(JSON.stringify({ seen, html }));
"""
    )
    assert "onerror" not in out["seen"], "decorate must receive the already-sanitized fragment"
    assert 'data-decorated="1"' in out["html"], "the decorated fragment is what gets serialized"


def test_what_parse_options_emit_is_sanitized_too():
    """Chat's answer renderer hands marked options that emit a fenced chart as
    raw ``<svg>`` markup. That markup is parsed into the same inert template
    and walked by the same sanitizer as any other — an options object is not
    a way around it."""
    out = _node(
        r"""
const renderer = new m.Renderer();
renderer.code = () => '<svg onload="alert(1)"><set attributeName="onload" to="alert(1)"/><path d="M 0 0"/></svg>\n';
const html = AgnesMarkdown.render('```svg\nx\n```\n', null, { renderer });
console.log(JSON.stringify({ html }));
"""
    )
    assert "<svg" in out["html"] and "<path" in out["html"], "the options' output must still render"
    assert "onload" not in out["html"], "an event handler the options emit must be stripped"
    assert "<set" not in out["html"], "SMIL the options emit must be stripped"


def test_an_image_from_another_host_is_not_loaded():
    out = _node(
        r"""
console.log(JSON.stringify({
  md: AgnesMarkdown.render('![p](https://evil.example.com/px.png?leak=1)'),
  relative: AgnesMarkdown.render('![q](//evil.example.com/px.png)'),
  raw: AgnesMarkdown.render('<video poster="https://evil.example.com/v.png" src="https://evil.example.com/v.mp4"></video><table background="https://evil.example.com/t.png"></table><svg><image href="https://evil.example.com/i.png"/><rect fill="url(https://evil.example.com/p.svg#g)" filter="url( https://evil.example.com/f.svg#f)"/><rect fill="\\75rl(https://evil.example.com/e.svg#e)"/><g xml:base="https://evil.example.com/"><image href="pixel.png"/></g><path clip-path="url(#c1)"/><path clip-path="url(\'#c2\')"/><path mask="url( #c3)"/></svg><span style="background:\\75rl(https://evil.example.com/s.png)">s</span><span style="background-image:image-set(&quot;https://evil.example.com/i1.png&quot; 1x)">i</span><span style="background-image:-webkit-image-set(&quot;https://evil.example.com/i2.png&quot; 1x)">j</span><span style="color: rgb(1, 2, 3)">k</span>'),
  ping: AgnesMarkdown.render('<a href="/safe" ping="https://evil.example.com/collect">x</a><img src="/favicon.ico" attributionsrc="https://evil.example.com/collect">'),
  own: AgnesMarkdown.render('![c](/api/files/c.png) ![d](https://agnes.test/d.png) [l](https://example.com/x)'),
}));
"""
    )
    assert "evil.example.com" not in out["md"] and 'alt="p"' in out["md"], out["md"]
    assert "evil.example.com" not in out["relative"], out["relative"]
    assert "evil.example.com" not in out["raw"], out["raw"]
    assert 'clip-path="url(#c1)"' in out["raw"], "a chart's same-document reference must stay"
    assert "clip-path=\"url('#c2')\"" in out["raw"] and 'mask="url( #c3)"' in out["raw"]
    assert 'style="color: rgb(1, 2, 3)"' in out["raw"], "a style that loads nothing must stay"
    assert '<a href="/safe">x</a>' in out["ping"] and "evil.example.com" not in out["ping"], out["ping"]
    assert 'src="/api/files/c.png"' in out["own"] and 'src="https://agnes.test/d.png"' in out["own"]
    assert 'href="https://example.com/x"' in out["own"], "a link to another host stays a link"


def test_is_safe_url_is_the_same_allowlist():
    out = _node(
        "console.log(JSON.stringify(['https://a.example/x', '/rel', 'javascript:x', ' JavaScript:x', 'data:x']"
        ".map((u) => AgnesMarkdown.isSafeUrl(u))));"
    )
    assert out == [True, True, False, False, False]


def test_missing_marked_fails_at_load_time():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _DOM_SHIM + MODULE.read_text(encoding="utf-8")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
    assert out.returncode != 0, "a page without marked must fail loudly, not render escaped text"
    assert "window.marked is not loaded" in out.stderr
