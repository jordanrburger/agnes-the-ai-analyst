# tests/test_ui_vocabulary_contract.py
"""config/schemas/ui-vocabulary.json is the one list of closed UI vocabularies
(state-panel kinds, AG-UI event types, nav styles, theme values). It must equal
what the Jinja macro, the SSE emitter and the switch registry actually use, so a
React page importing it cannot drift from the server."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO = Path(__file__).parent.parent
VOCAB_PATH = REPO / "config" / "schemas" / "ui-vocabulary.json"


@pytest.fixture(scope="module")
def vocab() -> dict:
    doc = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(doc)
    return doc


def _enum(vocab: dict, name: str) -> set[str]:
    return set(vocab["$defs"][name]["enum"])


def test_state_kinds_match_the_state_macro(vocab):
    html = (REPO / "app/web/templates/macros/_state.html").read_text(encoding="utf-8")
    in_macro = set(re.findall(r"kind == '([a-z_]+)'", html)) | {"empty"}  # `empty` is the macro's default branch
    assert _enum(vocab, "stateKind") == in_macro, (
        f"stateKind enum {sorted(_enum(vocab, 'stateKind'))} != macro branches {sorted(in_macro)}; "
        "update config/schemas/ui-vocabulary.json (and the design spec) together with _state.html"
    )


def test_ag_ui_events_match_the_sse_emitter(vocab):
    src = (REPO / "app/api/agent_sse.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'"type":\s*"([A-Z_]+)"', src))
    assert emitted, "agent_sse.py no longer emits literal AG-UI event types; update this test's extraction"
    assert _enum(vocab, "agUiEvent") == emitted


def test_nav_styles_match_the_switch_registry(vocab):
    from app.switches import get_switch

    assert _enum(vocab, "navStyle") == set(get_switch("nav_style").options)


def test_theme_values_match_the_accepted_server_themes(vocab):
    """`navy` is the unscoped :root palette, so the CSS blocks alone under-count
    the vocabulary — the authority is the set get_instance_theme() accepts."""
    import inspect

    from app.instance_config import get_instance_theme

    guard = inspect.getsource(get_instance_theme).split("if value not in (")[1].split(")")[0]
    accepted = set(re.findall(r'"([a-z]+)"', guard))
    assert accepted, "get_instance_theme() no longer guards against a literal tuple; update this test's extraction"
    assert _enum(vocab, "themeValue") == accepted, (
        f"themeValue enum {sorted(_enum(vocab, 'themeValue'))} != themes accepted by "
        f"app/instance_config.py::get_instance_theme {sorted(accepted)}; update "
        "config/schemas/ui-vocabulary.json (and the design spec) together with get_instance_theme()"
    )

    # Both directions, not just one: `in_css <= themeValue` catches a stray CSS
    # palette but would wave through a theme added to get_instance_theme() and
    # the enum with no palette behind it — which renders as navy and looks like
    # a CSS bug rather than a missing block. `auto` (follows the OS) and `navy`
    # (the unscoped :root palette) own no scoped block by construction.
    css = (REPO / "app/web/static/css/design-tokens.css").read_text(encoding="utf-8")
    in_css = set(re.findall(r':root\[data-theme="([a-z]+)"\]', css))
    scoped = _enum(vocab, "themeValue") - {"auto", "navy"}
    assert in_css == scoped, (
        f"themes with a :root[data-theme=…] palette in design-tokens.css {sorted(in_css)} != themes that need one "
        f"{sorted(scoped)}; a listed theme with no palette silently renders as navy"
    )
