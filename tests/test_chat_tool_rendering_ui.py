"""Wave-1 tool-rendering guards: the reader sees labels, tables and buttons —
never raw JSON or raw markdown source — and JSON stays one click away.

Follows the pattern of tests/test_chat_sources_ui.py: content assertions pin
the call shapes that are easy to undo by accident; node-executed tests run the
shipped functions, not copies.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")
WORKSPACE_CLAUDE_MD = Path("app/initial_workspace_default/CLAUDE.md")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


# ── next_actions: the trailer is chrome, not content ─────────────────────────








def test_the_template_carries_the_trailer_for_the_sandbox_only():
    """The LIVE sandbox prompt renders from config/claude_md_template.txt
    (app/main.py hands render_claude_md(is_sandbox=True) to WorkdirManager);
    the bundled CLAUDE.md is the fallback. Both must carry the contract, or
    the buttons never appear on a normally-deployed instance. The template's
    copy is sandbox-gated: a terminal session has nothing that lifts the
    fence, so mandating it there would put raw wire format on every answer.
    (Found by /agnes-review on the first cut of this change.)"""
    tpl = Path("config/claude_md_template.txt").read_text(encoding="utf-8")
    assert "```next_actions" in tpl, "the rendered sandbox prompt must mandate the trailer"
    section_start = tpl.index("## Offer the next step")
    guard_open = tpl.rindex("{% if is_sandbox %}", 0, section_start)
    guard_close = tpl.index("{% endif %}", section_start)
    body = tpl[guard_open:guard_close]
    assert "```next_actions" in body, "the section must sit inside an is_sandbox guard"
    assert "{% if" not in body[len("{% if is_sandbox %}") :], "no nested guard — the whole section is sandbox-only"


# ── push sinks: the trailer must never reach Slack as raw wire format ────────


def test_strip_next_actions_block_removes_the_fence_and_keeps_the_prose():
    from app.chat.sources import strip_next_actions_block

    content = "Done.\n\n```next_actions\n- Break it down by country\n```"
    assert strip_next_actions_block(content) == "Done."
    assert strip_next_actions_block("just prose") == "just prose"
    assert strip_next_actions_block("") == ""
    # An unterminated opener is not a block — same rule as the sources fence.
    half = "Done.\n\n```next_actions\n- half"
    assert strip_next_actions_block(half) == half
    # An ordinary code block survives.
    kept = "See:\n\n```sql\nSELECT 1\n```"
    assert strip_next_actions_block(kept) == kept


# ── tool labels: a reader-facing verb, never a raw tool id ───────────────────






# ── tool results: JSON is one click away, never the primary rendering ───────
















# ── streaming: markdown renders as it arrives ────────────────────────────────
















# ── turn-stopping events: visible in the transcript, not only the status bar ─








# ── Long-message collapse: a cap for extremes, not for ordinary answers ──────


def _collapse_threshold_px() -> str:
    """The one number both surfaces must agree on, as it appears in chat.js."""
    m = re.search(r"COLLAPSE_THRESHOLD_PX = (\d+)", _read(CHAT_JS))
    assert m, "COLLAPSE_THRESHOLD_PX must stay a plain literal"
    return m.group(1)












# ── tool cards: header line by default, one click to the JSON ───────────────
# A tool card is a <details> collapsed to its header line (status, name,
# args-or-error, timing); expanding shows the formatted-JSON args and result.
# NOTHING opens a card on its own, a failure included: a failed call used to
# open itself, which put its ARGS dump on screen above the answer (#1974). Its
# diagnosis lives in the body, one click away — briefly it was copied onto the
# header line too, which turned every failed row into red prose and printed the
# message twice on an open card.
# Any card expanded during a turn folds back the moment that turn ends.




















# ── live segmentation: blocks render AT their position in the turn (#1504) ──
# Tokens used to keep appending into the one pre-block bubble, so a turn that
# went text → tool → text displayed as [all text][all blocks]. Now every
# inline block (tool card, approval card, question card) SEALS the streaming
# bubble; the next token opens a fresh bubble below the block, and finalize
# renders only the text after the last seal.








# ── the trailer is a system-prompt contract, not only project memory ─────────


def test_the_sandbox_system_prompt_carries_the_next_actions_contract():
    """Why this exists at all, given the CLAUDE.md sections above already say
    it: an admin Workspace Prompt override (src/initial_workspace.py::
    resolve_prompt) REPLACES the shipped template wholesale, so on such an
    instance the section is simply gone and no template edit can bring the
    chips back. The system prompt is the surface an override cannot reach.
    NOT justified as a compliance fix — a 3-arm A/B against a real model
    could not distinguish it from the CLAUDE.md wording alone."""
    src = Path("app/chat/runner.py").read_text(encoding="utf-8")
    assert "_NEXT_ACTIONS_CONTRACT" in src
    start = src.index('_NEXT_ACTIONS_CONTRACT = """')
    contract = src[start : src.index('"""\n', start + len('_NEXT_ACTIONS_CONTRACT = """'))]
    assert "```next_actions" in contract
    assert "exactly TWO" in contract, "a fixed count is what makes compliance checkable"
    # It must reach the CLI as an append to the stock preset — assigning
    # `system_prompt` outright would replace Claude Code's own preset.
    assert 'options_kwargs["system_prompt"] = {' in src
    assert '"preset": "claude_code"' in src
    assert '"append": "\\n\\n".join(append_parts)' in src, (
        "the contract and the restored transcript must COMPOSE — an earlier shape "
        "had the restore branch own the append slot, so one silently replaced the other"
    )
    assert "append_parts = [_NEXT_ACTIONS_CONTRACT]" in src
    # A sandbox image older than the wheel's SDK pin has no `system_prompt`
    # field; passing it is a TypeError that kills every turn. Before this
    # change the append slot was reached only by the rare restore path, so
    # the guard was optional. It is not any more.
    assert 'if "system_prompt" in getattr(ClaudeAgentOptions, "__dataclass_fields__", {}):' in src


def test_no_prompt_surface_keeps_the_conversation_is_over_opt_out():
    """The root cause was a judgement call the model kept making. Naming two
    hard cases in the system prompt is worthless while a workspace prompt
    loaded alongside it still says "skip the block when the conversation is
    clearly over" — the model would simply follow the permissive one, and the
    admin-readable contract would not be the same contract. (Copilot review
    on this PR.)"""
    for path in (
        Path("app/chat/runner.py"),
        Path("config/claude_md_template.txt"),
        WORKSPACE_CLAUDE_MD,
    ):
        flat = re.sub(r"\s+", " ", _read(path))
        assert "conversation is clearly over" not in flat, path
    for path in (Path("config/claude_md_template.txt"), WORKSPACE_CLAUDE_MD):
        flat = re.sub(r"\s+", " ", _read(path))
        assert "Omit it in exactly two cases" in flat, path




def test_structured_output_validation_survives_the_trailer():
    """The contract makes the trailer near-certain on EVERY reply, agent-API
    ones included. Left on, it broke JSON validation twice over: the raw
    parse fails on the trailing fence, and the fence fallback then returns
    the TRAILER's body instead of the JSON."""
    from app.chat.structured_output import validate

    fmt = {"type": "json_schema", "schema": {"type": "object", "required": ["n"]}}
    answer = '{"n": 4}\n\n```next_actions\n- Chart it\n- Break it down\n```'
    ok, parsed, err = validate(answer, fmt)
    assert ok, err
    assert parsed == {"n": 4}

    both = '{"n": 4}\n\n```next_actions\n- Chart it\n```\n\n```sources\ntable: orders\n```'
    ok, parsed, err = validate(both, fmt)
    assert ok, err
    assert parsed == {"n": 4}

    # A fenced JSON answer still parses, and an unfenced one whose own string
    # content holds a fence is still parsed whole (the pre-existing rule).
    ok, parsed, _ = validate('```json\n{"n": 1}\n```', fmt)
    assert ok and parsed == {"n": 1}
    ok, parsed, _ = validate('{"n": 1, "code": "```py\\npass\\n```"}', fmt)
    assert ok and parsed["n"] == 1


# ── tool-call groups: a run of calls is one line, not a wall ────────────────
# A research turn can open with a dozen calls before its first sentence, which
# rendered as two screens of machinery above the answer (#1974). Consecutive
# cards fold into ONE <details>; a run of one is left alone.

#: A DOM small enough to read and complete enough for the shipped group
#: builders to run — same idiom as tests/test_chat_file_preview_ui.py.
_GROUP_HARNESS = """
function mkEl(tag) {
  const node = {
    tag, _cls: new Set(), children: [], parentNode: null, _text: '', open: undefined,
    attrs: {},
    // Real DOM properties the group code reads: `dataset` carries the
    // recovered stamp, `tagName` is how the reload walk tells a text bubble
    // (<article>) from an approval or a system note (both <div>).
    dataset: {},
    get tagName() { return String(tag).toUpperCase(); },
    get className() { return [...node._cls].join(' '); },
    set className(v) { node._cls = new Set(String(v).split(/\\s+/).filter(Boolean)); },
    classList: {
      add: (...c) => c.forEach((x) => node._cls.add(x)),
      remove: (...c) => c.forEach((x) => node._cls.delete(x)),
      contains: (c) => node._cls.has(c),
      toggle: (c, on) => { if (on) node._cls.add(c); else node._cls.delete(c); },
    },
    setAttribute(k, v) { node.attrs[k] = String(v); },
    // The group registers a `toggle` handler to re-derive its Show/Hide label
    // (chat.js -> _buildToolGroup). Recorded rather than ignored so a test can
    // fire it and assert the flip, which is the whole point of the label.
    _listeners: {},
    addEventListener(type, fn) { (node._listeners[type] ||= []).push(fn); },
    dispatch(type) { (node._listeners[type] || []).forEach((fn) => fn()); },
    appendChild(c) {
      if (c.parentNode) c.parentNode.children = c.parentNode.children.filter((k) => k !== c);
      c.parentNode = node; node.children.push(c); return c;
    },
    replaceChildren(...c) { node.children = []; c.forEach((x) => node.appendChild(x)); },
    querySelector(sel) {
      const cls = sel.replace(/^\\./, '');
      for (const k of node.children) {
        if (k._cls.has(cls)) return k;
        const deep = k.querySelector(sel);
        if (deep) return deep;
      }
      return null;
    },
    querySelectorAll(sel) {
      const cls = sel.replace(/^\\./, '');
      const hits = [];
      for (const k of node.children) {
        if (k._cls.has(cls)) hits.push(k);
        hits.push(...k.querySelectorAll(sel));
      }
      return hits;
    },
  };
  Object.defineProperty(node, 'textContent', {
    get() { return node._text; },
    set(v) { node._text = String(v); node.children = []; },
  });
  return node;
}
const document = { createElement: mkEl };
function iconEl(name) { const i = mkEl('svg'); i.className = 'icon-' + name; return i; }
function $() { return mkEl('div'); }
let _currentToolGroup = null;
let _looseToolCard = null;

/** A stand-in tool card in one of the states the real one can be in. */
function card(state, name) {
  const c = mkEl('details');
  c.className = 'cloud-chat-tool ' + state;
  const n = mkEl('span');
  n.className = 'cloud-chat-tool-name';
  n.textContent = name || 'Did a thing';
  c.appendChild(n);
  return c;
}
function head(group, cls) { return group.querySelector(cls).textContent; }
"""


def _group_source() -> str:
    js = _read(CHAT_JS)
    return js[js.index("function _buildToolGroup()") : js.index("function renderToolCallStart(")]














def test_a_step_sits_tighter_to_its_prose_than_two_messages_do():
    """`.cloud-chat-messages` is a flex column with a uniform `gap:
    var(--space-5)` (20px) that cannot be targeted per pair. With a positive
    8px margin a step sat 28px from the sentence above it — WIDER than the 20px
    between two separate messages — which is backwards: a step belongs to the
    turn it sits inside.

    Hence the NEGATIVE margin, which claws 8px back off the container gap and
    lands at 12px. It looks like a mistake and is not; this pins it so a tidy-up
    cannot quietly restore the inversion."""
    css = _read(CHAT_CSS)
    for sel in (".cloud-chat-tool {", ".cloud-chat-tool-group {"):
        rule = css[css.index(sel) :]
        rule = rule[: rule.index("}")]
        assert "margin: calc(var(--space-2) * -1) auto;" in rule, (
            f"{sel} lost the negative margin — a step would space wider than a message again"
        )
    # The premise: the gap it is compensating for.
    assert "gap: var(--space-5);" in css

    # And the place that gap does NOT exist. Inside the group body a step is an
    # ordinary block child, so the compensation has nothing to compensate for
    # and collapsed every row into the one above it — measured at -8px on each
    # boundary, header included. The override has to reset all FOUR sides; when
    # it reset only the horizontal pair the vertical margins stayed negative.
    grouped = css[css.index(".cloud-chat-tool-group-body > .cloud-chat-tool {") :]
    grouped = grouped[: grouped.index("}")]
    assert "margin: 0;" in grouped, (
        "grouped steps must reset all four margins — the negative vertical pair overlaps them"
    )
    assert "margin-left" not in grouped, "the horizontal-only reset is what left the overlap"

    step = css[css.index(".cloud-chat-tool--step {") :]
    step = step[: step.index("}")]
    assert "padding: 0" in step
    flat = re.sub(r"\s+", " ", css)
    for state, token in (
        ("is-running", "--ds-accent-info-ink"),
        ("is-done", "--ds-accent-success-ink"),
        ("is-error", "--ds-accent-danger-line"),
    ):
        assert f".cloud-chat-tool.{state} .cloud-chat-tool-icon {{ color: var({token}); }}" in flat, (
            f"{state} has no way to show itself once the status edge is gone"
        )
        assert flat.count(f".{state} .cloud-chat-tool-icon {{ color:") == 1, (
            f"two rules colour the {state} icon at the same specificity — one of them is dead, "
            "and which one depends only on file order"
        )


def test_every_shrink_to_content_payload_still_stops_at_the_column():
    """`display: inline-block` takes the element's INTRINSIC width. Three tool
    payloads use it so a short one does not paint a full-width band — and every
    one of them also holds content that does not wrap (`white-space: pre`, long
    JSON strings, long command lines). Without `max-width` the block grows past
    the reading column on one long line instead of scrolling inside its own
    `overflow`, which is the whole point of the scroll region.

    The code panel had this from the start; the console block and the JSON
    payload did not, which is the inconsistency this pins. (Review on #2049.)"""
    css = _read(CHAT_CSS)
    for sel in (
        ".cloud-chat-messages .cloud-chat-tool pre.code-block-wrap {",
        ".cloud-chat-tool-console {",
        ".cloud-chat-tool-result.is-json pre {",
    ):
        rule = css[css.index(sel) :]
        rule = rule[: rule.index("\n}")]
        assert "display: inline-block;" in rule, f"{sel} no longer shrinks to content — re-point this guard"
        assert "max-width: 100%;" in rule, f"{sel} shrinks to content but is unbounded — a long line escapes the column"


def test_tool_group_css_uses_ds_tokens_only():
    css = _read(CHAT_CSS)
    # Anchored on the group's own last rule rather than on ".cloud-chat-tool-head
    # {", which now also matches inside ".cloud-chat-tool--step > .cloud-chat-tool-head {"
    # further up the file and sliced the block to nothing.
    block = css[css.index(".cloud-chat-tool-group {") : css.index(".cloud-chat-tool-group-body > .cloud-chat-tool")]
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", block) is None, "raw hex — the group is --ds-* like everything else"
    assert "var(--primary)" not in block, "the design system's token is --ds-primary"
    assert "--ds-accent-danger-line" in block
    # Success takes -ink, not -line, for the same reason the CARD's is-done does
    # (see the WCAG 1.4.11 note above .cloud-chat-tool.is-running): the group
    # icon is the only thing carrying the run's status, and success-line
    # measures 3.30:1 — over the 3:1 floor, but by too little for the state a
    # reader sees on almost every turn. The group was left behind when the card
    # was fixed; -line here would be that regression coming back.
    assert "--ds-accent-success-ink" in block
    assert "--ds-accent-success-line" not in block


# ── the composer must not grow over the transcript ─────────────────────────






# ── approval card vs its tool row: either may arrive first ───────────────────




