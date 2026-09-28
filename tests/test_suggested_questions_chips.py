"""Suggested-question chips (issue #2983) — the shared client component
``app/web/static/js/suggested_questions.js`` and the two places it is used:
the Ask Agnes page (js/artifact_ask.js) and the web chat's Discuss
conversation (js/chat.js).

The component is executed under node against a minimal DOM stub (no
headless browser in CI); the hook points are static-source guards in the
style of tests/test_chat_artifact_subject_line.py.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COMPONENT = Path("app/web/static/js/suggested_questions.js")
CSS = Path("app/web/static/css/suggested_questions.css")
ASK_JS = Path("app/web/static/js/artifact_ask.js")
ASK_HTML = Path("app/web/templates/artifact_ask.html")
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_HTML = Path("app/web/templates/chat.html")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


# ---------------------------------------------------------------------------
# the component, executed
# ---------------------------------------------------------------------------

_DOM_STUB = """
"use strict";
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.hidden = false; this._text = ""; this._listeners = {}; this.className = ""; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); this.children = []; }
  set innerHTML(v) { throw new Error("innerHTML used"); }
  replaceChildren(...nodes) { this.children = nodes; }
  appendChild(n) { this.children.push(n); return n; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  click() { (this._listeners.click || []).forEach((fn) => fn({})); }
}
globalThis.window = globalThis;
globalThis.document = { createElement: (tag) => new El(tag) };
"""


def _run(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = _DOM_STUB + COMPONENT.read_text(encoding="utf-8") + "\n" + script
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_render_builds_one_button_per_question_with_text_only():
    """Author text: a chip is a <button> whose label is set with textContent —
    the stub throws on innerHTML — so markup in a question stays literal."""
    got = _run(
        """
        const box = new El("div"); box.hidden = true;
        const n = window.AgnesSuggestedQuestions.render(box, ["Why <b>this</b>?", "How much?"], () => {});
        process.stdout.write(JSON.stringify({
          n, hidden: box.hidden,
          chips: box.children.map((c) => ({ tag: c.tagName, type: c.type, cls: c.className, text: c.textContent })),
        }));
        """
    )
    assert got["n"] == 2 and got["hidden"] is False
    assert got["chips"] == [
        {"tag": "button", "type": "button", "cls": "sq-chip", "text": "Why <b>this</b>?"},
        {"tag": "button", "type": "button", "cls": "sq-chip", "text": "How much?"},
    ]


def test_a_click_hands_the_chip_text_to_on_pick():
    got = _run(
        """
        const box = new El("div");
        const picked = [];
        window.AgnesSuggestedQuestions.render(box, ["Why?", "How much?"], (t) => picked.push(t));
        box.children[1].click();
        process.stdout.write(JSON.stringify({ picked }));
        """
    )
    assert got["picked"] == ["How much?"]


@pytest.mark.parametrize("questions", ["[]", "null", '["", "   "]', '[3, null, {"q": "x"}]', '"Why?"'])
def test_nothing_usable_empties_and_hides_the_container(questions):
    got = _run(
        f"""
        const box = new El("div"); box.hidden = false; box.children = [new El("button")];
        const n = window.AgnesSuggestedQuestions.render(box, {questions}, () => {{}});
        process.stdout.write(JSON.stringify({{ n, hidden: box.hidden, count: box.children.length }}));
        """
    )
    assert got == {"n": 0, "hidden": True, "count": 0}


def test_clear_empties_and_hides_after_a_render():
    """The page calls this once the conversation has its first message."""
    got = _run(
        """
        const box = new El("div");
        window.AgnesSuggestedQuestions.render(box, ["Why?"], () => {});
        const before = { hidden: box.hidden, count: box.children.length };
        window.AgnesSuggestedQuestions.clear(box);
        process.stdout.write(JSON.stringify({ before, hidden: box.hidden, count: box.children.length }));
        """
    )
    assert got == {"before": {"hidden": False, "count": 1}, "hidden": True, "count": 0}


def test_a_missing_container_is_a_no_op():
    got = _run(
        """
        const n = window.AgnesSuggestedQuestions.render(null, ["Why?"], () => {});
        window.AgnesSuggestedQuestions.clear(null);
        process.stdout.write(JSON.stringify({ n }));
        """
    )
    assert got == {"n": 0}


def test_the_component_never_touches_inner_html():
    code = re.sub(r"/\*.*?\*/", "", COMPONENT.read_text(encoding="utf-8"), flags=re.DOTALL)  # comments say the word
    assert "innerHTML" not in code and "insertAdjacentHTML" not in code
    assert ".textContent = " in code


# ---------------------------------------------------------------------------
# the Ask Agnes page
# ---------------------------------------------------------------------------


def test_the_ask_page_reads_the_json_and_shows_chips_only_while_empty():
    src = ASK_JS.read_text(encoding="utf-8")
    assert "page.dataset.suggestedQuestions" in src
    assert "JSON.parse(" in _slice(src, "var suggested = [];", "function pickSuggested(")
    render = _slice(src, "  function render() {", "\n  }\n")
    # One condition decides both the empty-state note and the chips.
    assert "var conversationEmpty = !restored.length && !st.msgs.length && !st.stream && !st.busy;" in render
    assert "syncSuggested(conversationEmpty);" in render
    sync = _slice(src, "function syncSuggested(", "\n  }\n")
    assert "window.AgnesSuggestedQuestions.render(suggestedBox, suggested, pickSuggested)" in sync
    assert "window.AgnesSuggestedQuestions.clear(suggestedBox)" in sync


def test_an_ask_page_chip_puts_the_question_in_the_composer_and_sends_it():
    src = ASK_JS.read_text(encoding="utf-8")
    pick = _slice(src, "function pickSuggested(", "\n  }\n")
    assert "composer.value = text;" in pick
    assert "form.requestSubmit();" in pick
    assert "preview.state.busy" in pick  # never while a turn is in flight
    assert "innerHTML" not in pick


def test_the_ask_template_carries_the_container_component_and_styles():
    html = ASK_HTML.read_text(encoding="utf-8")
    assert 'data-suggested-questions="{{ (pub.chat_suggested_questions or []) | tojson }}"' in html
    container = _slice(html, 'id="ask-suggested"', ">")
    assert "sq-chips" in container and "hidden" in container
    # Above the composer: the container precedes the form in the markup.
    assert html.index('id="ask-suggested"') < html.index('id="ask-form"')
    assert "js/suggested_questions.js" in html and "css/suggested_questions.css" in html
    # The component loads before the page script that calls it.
    scripts = _slice(html, "{% block scripts %}", "{% endblock %}")
    assert scripts.index("js/suggested_questions.js") < scripts.index("js/artifact_ask.js")


# ---------------------------------------------------------------------------
# the web chat's Discuss conversation
# ---------------------------------------------------------------------------


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _fn(name: str) -> str:
    return _slice(_chat(), f"function {name}(", "\n}\n")


def test_chat_renders_the_subjects_questions_for_an_unstarted_session():
    body = _fn("_syncArtifactStarterChips")
    assert "subject.suggested_questions" in body
    assert 'subject.kind === "artifact"' in body
    # A titled session has turns; a known-started one too: no chips.
    assert "(meta && meta.title) || _sessionHasTurns" in body
    assert "chips.render(box, questions," in body
    assert "innerHTML" not in body


def test_a_chat_chip_puts_the_question_in_the_composer_and_sends_it():
    body = _fn("_syncArtifactStarterChips")
    assert "_setComposerText(ta, text)" in body
    assert "submitUserMessage(text);" in body
    assert "chips.clear(box);" in body


def test_chat_draws_chips_on_open_and_clears_them_once_started():
    src = _chat()
    open_body = _slice(src, "async function openSession(", "\n}\n")
    assert "_syncArtifactStarterChips(meta);" in open_body
    assert "_syncArtifactStarterChips(null);" in _fn("_markConversationStarted")


def test_the_fixed_starter_prefill_stays_the_fallback():
    """With no questions, `/chat?artifact=` keeps today's behaviour: the
    fixed starter is pre-filled — never sent."""
    src = _chat()
    deep_link = _slice(src, "const _artifactId = _takeArtifactIdFromUrl();", "initChatOnboarding(")
    assert "if (_artifactId && currentChatId && !_artifactStarterChipsShown()) _prefillArtifactStarter();" in deep_link
    assert "Summarize this artifact and its key numbers." in src
    assert "!box.hidden" in _fn("_artifactStarterChipsShown")


def test_the_chat_template_carries_the_container_and_loads_the_component_first():
    html = CHAT_HTML.read_text(encoding="utf-8")
    container = _slice(html, 'id="chat-suggested"', ">")
    assert "sq-chips" in container and "hidden" in container
    # Under the "Discussing" line.
    assert html.index('id="chat-subject"') < html.index('id="chat-suggested"')
    assert "css/suggested_questions.css" in html
    assert html.index("js/suggested_questions.js") < html.index("js/chat.js")


# ---------------------------------------------------------------------------
# design system
# ---------------------------------------------------------------------------


def test_css_uses_design_tokens_only():
    css = CSS.read_text(encoding="utf-8")
    assert "var(--ds-" in css
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "raw hex colour"
    assert "var(--primary)" not in css
    # Class selectors only — no bare tag rule leaks app-wide.
    assert not re.search(r"^(button|div|p|a)\s*[{,]", css, flags=re.MULTILINE)
