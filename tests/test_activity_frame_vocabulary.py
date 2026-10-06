"""The `activity` frame's kinds are one closed vocabulary across three files.

The provider emits them, the chat page's `_ACTIVITY_LABELS` and the builder
preview pane label them. A kind added on one side only fails here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.chat.kai_engine_provider import ACTIVITY_KINDS

ROOT = Path(__file__).resolve().parents[1]
PROVIDER = ROOT / "app" / "chat" / "kai_engine_provider.py"
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"
PREVIEW_JS = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"
PANE_ONLY_PHASES = {"opening", "processing"}


def _emitted_activity_kinds() -> set[str]:
    kinds: set[str] = set()
    for node in ast.walk(ast.parse(PROVIDER.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Dict):
            continue
        literal = {
            k.value: v.value
            for k, v in zip(node.keys, node.values, strict=True)
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
        }
        if literal.get("type") == "activity":
            kinds.add(literal["kind"])
    return kinds


def _label_keys(js: str, pattern: str, missing: str) -> set[str]:
    block = re.search(pattern, js, re.DOTALL)
    assert block, missing
    return set(re.findall(r"^\s*(\w+):", block.group(1), re.MULTILINE))


def _chat_label_kinds() -> set[str]:
    return _label_keys(
        CHAT_JS.read_text(encoding="utf-8"),
        r"const _ACTIVITY_LABELS = \{(.*?)\n\};",
        "chat.js no longer declares `const _ACTIVITY_LABELS = {…};`",
    )


def _pane_label_kinds() -> set[str]:
    return _label_keys(
        PREVIEW_JS.read_text(encoding="utf-8"),
        r"var PHASE_LABELS = \{(.*?)\n  \};",
        "builder_preview.js no longer declares `var PHASE_LABELS = {…};`",
    )


def test_the_provider_emits_exactly_the_declared_kinds():
    assert _emitted_activity_kinds() == set(ACTIVITY_KINDS)


def test_the_chat_page_labels_exactly_the_declared_kinds():
    assert _chat_label_kinds() == set(ACTIVITY_KINDS)


def test_the_preview_pane_labels_exactly_the_declared_kinds_beside_its_own_phases():
    assert _pane_label_kinds() - PANE_ONLY_PHASES == set(ACTIVITY_KINDS)
