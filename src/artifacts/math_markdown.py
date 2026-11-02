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

STYLE_LINK = '<link rel="stylesheet" href="__STATIC_BASE__/katex.min.css">'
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


def _inline(_renderer: Any, tokens: list[Token], idx: int, *_: Any) -> str:
    return f'<span class="math-inline">{html_lib.escape(tokens[idx].content)}</span>'


def _display(_renderer: Any, tokens: list[Token], idx: int, *_: Any) -> str:
    return f'<div class="math-display">{html_lib.escape(tokens[idx].content)}</div>\n'


def install(md: MarkdownIt) -> None:
    md.use(
        dollarmath_plugin,
        allow_labels=False,
        allow_space=False,
        allow_digits=False,
        allow_blank_lines=False,
        double_inline=True,
    )
    md.inline.ruler.before("escape", "math_bracket", _bracket_rule)
    md.add_render_rule("math_inline", _inline)
    md.add_render_rule("math_inline_double", _display)
    md.add_render_rule("math_block", _display)
    md.add_render_rule("math_block_label", _display)


def has_math(tokens: list[Token]) -> bool:
    for token in tokens:
        if token.type in MATH_TOKEN_TYPES:
            return True
        if token.children and has_math(token.children):
            return True
    return False
