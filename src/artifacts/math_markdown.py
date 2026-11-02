"""Formula support for rendered Markdown artifacts.

The dialect is ``$...$`` and ``\\(...\\)`` inline, ``$$...$$`` and ``\\[...\\]``
display. The server renders the formula source as an escaped element that the
page script typesets with KaTeX from the element's text.
"""

import html as html_lib
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.dollarmath import dollarmath_plugin

MATH_TOKEN_TYPES = frozenset({"math_inline", "math_inline_double", "math_block", "math_block_label"})
MAX_FORMULA_CHARS = 4000

STYLE_LINK = (
    '<link rel="stylesheet" href="__STATIC_BASE__/katex.min.css">\n'
    '<style>span.math-display { display: block; margin: 1rem 0; overflow-x: auto; }</style>'
)
SCRIPT = (
    '<script src="__STATIC_BASE__/katex.min.js"></script>\n'
    "<script>\n"
    "  (function () {\n"
    "    if (!window.katex) { return; }\n"
    "    document.querySelectorAll('.math-inline, .math-display').forEach(function (el) {\n"
    "      var tex = el.textContent;\n"
    f"      if (tex.length > {MAX_FORMULA_CHARS}) {{ return; }}\n"
    "      try {\n"
    "        katex.render(tex, el, {\n"
    "          displayMode: el.classList.contains('math-display'),\n"
    "          trust: false, throwOnError: false, maxExpand: 1000, maxSize: 10, strict: 'ignore'\n"
    "        });\n"
    "      } catch (e) { el.textContent = tex; }\n"
    "    });\n"
    "  })();\n"
    "</script>\n"
)

_DELIMITERS = {"(": ("\\)", "math_inline"), "[": ("\\]", "math_inline_double")}


def _bracket_rule(state: Any, silent: bool) -> bool:
    src = state.src
    pos = state.pos
    if src[pos] != "\\" or pos + 1 >= state.posMax:
        return False
    found = _DELIMITERS.get(src[pos + 1])
    if found is None:
        return False
    close, token_type = found
    end = src.find(close, pos + 2, state.posMax)
    if end == -1:
        return False
    content = src[pos + 2 : end]
    if not content.strip():
        return False
    if not silent:
        token = state.push(token_type, "math", 0)
        token.content = content
        token.markup = src[pos : pos + 2]
    state.pos = end + 2
    return True


def _bracket_block_rule(state: Any, start_line: int, end_line: int, silent: bool) -> bool:
    if state.sCount[start_line] - state.blkIndent >= 4:
        return False
    start = state.bMarks[start_line] + state.tShift[start_line]
    if state.src[start : start + 2] != "\\[":
        return False
    first = state.src[start + 2 : state.eMarks[start_line]]
    close = first.find("\\]")
    parts: list[str] = []
    last = start_line
    if close != -1:
        if first[close + 2 :].strip():
            return False
        parts.append(first[:close])
    else:
        parts.append(first)
        line = start_line + 1
        while line < end_line:
            if state.isEmpty(line) or state.sCount[line] < state.blkIndent:
                return False
            text = state.src[state.bMarks[line] + state.tShift[line] : state.eMarks[line]]
            close = text.find("\\]")
            if close != -1:
                if text[close + 2 :].strip():
                    return False
                parts.append(text[:close])
                last = line
                break
            parts.append(text)
            line += 1
        else:
            return False
    content = "\n".join(parts).strip()
    if not content:
        return False
    if silent:
        return True
    token = state.push("math_block", "math", 0)
    token.block = True
    token.content = content
    token.markup = "\\["
    token.map = [start_line, last + 1]
    state.line = last + 1
    return True


def _inline(_renderer: Any, tokens: list[Token], idx: int, *_: Any) -> str:
    return f'<span class="math-inline">{html_lib.escape(tokens[idx].content)}</span>'


def _display_span(_renderer: Any, tokens: list[Token], idx: int, *_: Any) -> str:
    return f'<span class="math-display">{html_lib.escape(tokens[idx].content)}</span>'


def _display(_renderer: Any, tokens: list[Token], idx: int, *_: Any) -> str:
    return f'<div class="math-display">{html_lib.escape(tokens[idx].content)}</div>\n'


_CLOSERS = {"\\(": "\\)", "\\[": "\\]"}


def _source(token: Token) -> str:
    opener = token.markup or "$"
    return opener + token.content + _CLOSERS.get(opener, opener)


def _alt_text(renderer: Any, tokens: list[Token], options: Any, env: Any) -> str:
    result = ""
    for token in tokens:
        if token.type == "text":
            result += token.content
        elif token.type == "image":
            result += renderer.renderInlineAsText(token.children or [], options, env)
        elif token.type == "softbreak":
            result += "\n"
        elif token.type in ("math_inline", "math_inline_double"):
            result += _source(token)
    return result


def _swap_heading_math(state: Any) -> None:
    for index, token in enumerate(state.tokens):
        if token.type != "inline" or not token.children:
            continue
        if index == 0 or state.tokens[index - 1].type != "heading_open":
            continue
        if not any(child.type in MATH_TOKEN_TYPES for child in token.children):
            continue
        swapped = []
        for child in token.children:
            if child.type in MATH_TOKEN_TYPES:
                text = Token("text", "", 0)
                text.content = child.content
                swapped.append(text)
            else:
                swapped.append(child)
        token.meta = {**(token.meta or {}), "math_children": token.children}
        token.children = swapped


def _restore_heading_math(state: Any) -> None:
    for token in state.tokens:
        if token.type == "inline" and token.meta and "math_children" in token.meta:
            token.children = token.meta.pop("math_children")


def _without_wraparound(rule: Any) -> Any:
    def wrapped(state: Any, silent: bool) -> bool:
        if state.pos != 0:
            return bool(rule(state, silent))
        original = state.src
        state.src = " " + original
        state.pos = 1
        state.posMax += 1
        try:
            matched = bool(rule(state, silent))
        finally:
            state.src = original
            state.posMax -= 1
            state.pos = max(state.pos - 1, 0)
        return matched

    return wrapped


def install(md: MarkdownIt) -> None:
    md.use(
        dollarmath_plugin,
        allow_labels=False,
        allow_space=False,
        allow_digits=False,
        allow_blank_lines=False,
        double_inline=True,
    )
    for rule in md.inline.ruler.__rules__:
        if rule.name == "math_inline":
            md.inline.ruler.at("math_inline", _without_wraparound(rule.fn))
    md.inline.ruler.before("escape", "math_bracket", _bracket_rule)
    md.block.ruler.before(
        "fence", "math_bracket_block", _bracket_block_rule, {"alt": ["paragraph", "reference", "blockquote", "list"]}
    )
    md.add_render_rule("math_inline", _inline)
    md.add_render_rule("math_inline_double", _display_span)
    md.add_render_rule("math_block", _display)
    md.add_render_rule("math_block_label", _display)
    renderer = md.renderer
    renderer.renderInlineAsText = lambda tokens, options, env: _alt_text(renderer, tokens, options, env)  # type: ignore[method-assign]
    md.core.ruler.before("anchor", "math_heading_swap", _swap_heading_math)
    md.core.ruler.after("anchor", "math_heading_restore", _restore_heading_math)


def has_math(tokens: list[Token]) -> bool:
    for token in tokens:
        if token.type in MATH_TOKEN_TYPES:
            return True
        if token.type != "image" and token.children and has_math(token.children):
            return True
    return False
