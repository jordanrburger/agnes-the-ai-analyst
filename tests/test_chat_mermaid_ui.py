"""Diagrams in chat: the palette follows the page, a wide diagram stays
readable, and a half-arrived fence is not called broken.

The rendering half of ` ```mermaid ` support. The sanitizer collision and the
"is it loaded with the page" guards live in tests/test_chat_sources_ui.py and
stay there; what this file adds is the behaviour that made diagrams actually
usable rather than merely present:

  * **Theme.** The palette was read off `dataset.colorScheme`, which nothing
    in this app ever sets — `_theme_resolve.html` writes `data-theme`. So the
    read matched nothing on every instance and every diagram drew in mermaid's
    light palette, dark text on a dark ground included. Fixing the attribute
    is half of it; the other half is that mermaid bakes colours into the
    markup, so a diagram already on screen has to be redrawn when the theme
    changes under it.
  * **Fit.** Mermaid sizes its output for the 900px box it lays out in, so in
    a ~700px bubble a diagram was clipped and scrolled sideways instead of
    simply being drawn smaller.
  * **Truncation.** A turn sealed mid-fence (a tool card lands while the
    diagram is still arriving) parsed as broken and got an error note that
    finalize then silently replaced with the diagram. A self-correcting error
    message is worse than nothing.

Pure helpers are executed under node — the shipped functions, sliced out of
the shipped file, never a copy. Everything else is a content assertion on a
call shape that is easy to undo by accident, following the pattern of the two
sibling chat-UI test modules.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _code_only(text: str) -> str:
    """Source with comments stripped — a rule's own explanation necessarily
    contains the token the rule forbids."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


def _pure_helpers() -> str:
    """The self-contained, DOM-free block of the mermaid section.

    Sliced rather than duplicated: a copy in the test file would keep passing
    after the shipped function changed, which is the one thing these tests
    exist to prevent.
    """
    js = _read(CHAT_JS)
    start = js.index("// ── pure helpers ───")
    end = js.index("// ── theme ───")
    return js[start:end]


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


# ── fit: a diagram shrinks to the column instead of being clipped ───────────


def test_make_responsive_svg_executable():
    """Mermaid lays out in a 900px sandbox and stamps that width on the root
    <svg>. In a narrower bubble the result was a horizontal scrollbar over a
    cropped diagram — the reader lost the shape, which is the entire reason to
    draw one."""
    cases = {
        "fixed_size": '<svg id="a" width="900" height="400" viewBox="0 0 900 400"><g/></svg>',
        "no_height": '<svg width="100%" viewBox="0 0 640 300"><g/></svg>',
        "keeps_style_vars": '<svg width="800" style="--bg: #fff; max-width: 800px;" viewBox="0 0 800 200"><g/></svg>',
        "inner_icon_untouched": ('<svg viewBox="0 0 500 100"><svg class="icon" width="24" height="24"></svg></svg>'),
        "no_viewbox": '<svg width="300" height="100"><g/></svg>',
    }
    script = (
        _pure_helpers()
        + "\nprocess.stdout.write(JSON.stringify(Object.fromEntries("
        + f"Object.entries({json.dumps(cases)}).map(([k, v]) => [k, makeResponsiveSvg(v)]))));\n"
    )
    res = json.loads(_node_run(script))

    assert 'width="100%"' in res["fixed_size"]
    assert 'height="400"' not in res["fixed_size"], "a fixed height defeats the max-width"
    assert "max-width: 900px" in res["fixed_size"], "capped at its natural size on a wide screen"

    assert "max-width: 640px" in res["no_height"]

    assert "--bg: #fff" in res["keeps_style_vars"], (
        "mermaid derives its colours from custom properties in this attribute — "
        "dropping it resolves every derived colour to black"
    )
    assert res["keeps_style_vars"].count("max-width") == 1, "the stale max-width is replaced, not doubled"

    assert '<svg class="icon" width="24" height="24">' in res["inner_icon_untouched"], (
        "only the ROOT tag is rewritten; an inner icon's fixed size IS its layout"
    )

    # No viewBox: the tag is returned untouched. Width and height ARE the sizing
    # in that case (`hasDrawnContent` documents the same case), and there is no
    # max-width to put back — stripping them would leave an <svg> with no
    # intrinsic height, which collapses to the CSS default instead of scaling.
    assert res["no_viewbox"] == '<svg width="300" height="100"><g/></svg>', (
        "a diagram sized by width/height must keep them; .msg-mermaid-stage overflow is the fallback"
    )


# ── truncation: an unfinished diagram is not a broken one ───────────────────


def test_is_truncated_diagram_executable():
    """Mermaid's jison parsers report end-of-input as token 1; real syntax
    errors fail on a real token. Only that distinction keeps a mid-stream seal
    from printing an error the next frame retracts."""
    cases = {
        "truncated": {"hash": {"token": 1}},
        "real_syntax_error": {"hash": {"token": 27}},
        "no_hash": {"message": "boom"},
        "null": None,
    }
    script = (
        _pure_helpers()
        + "\nprocess.stdout.write(JSON.stringify(Object.fromEntries("
        + f"Object.entries({json.dumps(cases)}).map(([k, v]) => [k, isTruncatedDiagram(v)]))));\n"
    )
    res = json.loads(_node_run(script))
    assert res["truncated"] is True
    assert res["real_syntax_error"] is False, "a genuinely broken diagram must still show its note"
    assert res["no_hash"] is False
    assert res["null"] is False


def test_a_truncated_diagram_gets_no_error_note():
    js = _read(CHAT_JS)
    body = js[js.index("function renderMermaidBlocks") : js.index("function rerenderMermaidForTheme")]
    assert "if (isTruncatedDiagram(err)) continue;" in body, (
        "an incomplete fence must be left alone — finalize renders it a moment later"
    )
    assert "msg-mermaid-error" in body, "a genuinely broken diagram still says so"


def test_the_error_note_is_not_stacked_on_re_render():
    """The same bubble is walked more than once (seal, finalize, history
    reload). Without the guard a broken diagram collected one note per pass."""
    js = _read(CHAT_JS)
    body = js[js.index("function renderMermaidBlocks") : js.index("function rerenderMermaidForTheme")]
    assert 'previousElementSibling.classList.contains("msg-mermaid-error")' in body


def test_an_empty_layout_is_treated_as_a_failure():
    """A degenerate `viewBox="0 0 0 0"` is a silent layout failure. Cached and
    inserted, it is an empty box the reader cannot tell from a bug in Agnes."""
    cases = {
        "degenerate": '<svg viewBox="0 0 0 0"></svg>',
        "drawn": '<svg viewBox="0 0 640 300"><g/></svg>',
        "no_viewbox": '<svg width="300" height="100"></svg>',
        "inner_only": '<svg width="10"><svg viewBox="0 0 0 0"></svg></svg>',
    }
    script = (
        _pure_helpers()
        + "\nprocess.stdout.write(JSON.stringify(Object.fromEntries("
        + f"Object.entries({json.dumps(cases)}).map(([k, v]) => [k, hasDrawnContent(v)]))));\n"
    )
    res = json.loads(_node_run(script))
    assert res["degenerate"] is False
    assert res["drawn"] is True
    assert res["no_viewbox"] is True, "some diagram types are sized by width/height instead"
    assert res["inner_only"] is True, "root tag only — a nested viewBox is not the diagram's"


# ── theme ───────────────────────────────────────────────────────────────────


def test_the_palette_reads_the_attribute_this_app_actually_sets():
    """`dataset.colorScheme` is set by nothing in this codebase. The read
    always came back undefined, so `theme` always resolved to the light
    default — on a dark instance that is dark text on a dark ground."""
    js = _read(CHAT_JS)
    assert "dataset.colorScheme" not in _code_only(js), (
        "nothing writes colorScheme; _theme_resolve.html writes data-theme"
    )
    assert "function _mermaidThemeKey" in js
    assert "document.documentElement.dataset.theme" in js
    resolve = _read(Path("app/web/templates/_theme_resolve.html"))
    assert "el.dataset.theme =" in resolve, "the attribute this keys off must be the one that is written"


def test_every_initialize_and_render_happens_in_one_serialized_place():
    """`mermaid.initialize()` sets a GLOBAL config and `render` is awaited, so
    an initialize from one path landing between another's initialize and its
    render makes the second draw with the first's settings — an export with
    `<foreignObject>` labels back in it, or a live diagram drawn with the
    export's. Every path runs several times per turn (seal, finalize, history
    reload, theme switch), so the overlap is ordinary.

    The guard is structural rather than behavioural: there is exactly ONE
    call site for each, both inside `_renderMermaid`'s critical section, so a
    new render path cannot reintroduce the race without moving them."""
    js = _read(CHAT_JS)
    code = _code_only(js)
    assert code.count("mermaid.initialize(") == 1, "one initialize, inside the lock"
    assert code.count("mermaid.render(") == 1, "one render, inside the lock"
    fn = js[js.index("function _renderMermaid") : js.index("// Rendered SVG, keyed by theme")]
    assert "mermaid.initialize(cfg);" in fn and "await mermaid.render(" in fn
    assert "_mermaidLock.then(" in fn, "each pair queues behind the previous one"
    assert "_mermaidLock = run.then(" in fn, "the chain must survive a rejected render"


def test_a_render_is_cached_under_the_theme_it_was_actually_drawn_in():
    """The theme was sampled before the await. A switch while a render was in
    flight filed a NEW-palette SVG under the OLD theme's key — and served it
    back the next time the user returned to that theme."""
    js = _read(CHAT_JS)
    fn = js[js.index("function _renderMermaid") : js.index("// Rendered SVG, keyed by theme")]
    assert "const themeKey = _mermaidThemeKey();" in fn, "read inside the lock, not by the caller"
    assert "return { svg: makeResponsiveSvg(out.svg), themeKey };" in fn
    for path in ("function renderMermaidBlocks", "function rerenderMermaidForTheme"):
        body = js[js.index(path) :][:2600]
        assert r'_mermaidCacheSet(out.themeKey + "\n" + source' in body, (
            f"{path} must key the cache on the theme the render reports, not one it sampled"
        )


def test_diagrams_finishing_after_a_theme_switch_are_caught_up():
    """The switch's redraw walks the figures in the DOM at that moment. A
    diagram still rendering is not one of them, so without this it stays an
    island in the old palette until the next switch or a reload."""
    js = _read(CHAT_JS)
    body = js[js.index("function renderMermaidBlocks") : js.index("/** Redraw every diagram")]
    assert "if (_mermaidThemeKey() !== lastTheme) rerenderMermaidForTheme();" in body


def test_a_diagram_removed_mid_render_is_not_written_back():
    """Renders are serialized and awaited, so a bubble can be re-rendered or
    dropped while its diagram is still queued."""
    js = _read(CHAT_JS)
    body = js[js.index("function renderMermaidBlocks") : js.index("/** Redraw every diagram")]
    assert body.count("if (!host.isConnected) continue;") >= 2, (
        "checked before the await and again before touching the DOM"
    )


def test_the_export_needs_no_restore_step():
    """The old export set htmlLabels:false, rendered, then put the config back
    — a restore that a concurrent render could land in front of. Serializing
    removes the need for it: each render sets its own config immediately
    before using it, so nothing depends on the config mermaid currently has."""
    js = _read(CHAT_JS)
    dl = js[js.index("function downloadMermaidSvg") : js.index("function openMermaidLightbox")]
    assert "_renderMermaid(source, (cfg) => {" in dl
    assert "mermaid.initialize" not in _code_only(dl), "the export must not touch global config itself"


# ── the toolbar: a diagram worth drawing rarely fits the column ─────────────
# The config no longer has to be restored afterwards — see
# test_the_export_needs_no_restore_step for why serializing removed it.


# ── the prompt: a diagram nobody draws helps nobody ─────────────────────────
