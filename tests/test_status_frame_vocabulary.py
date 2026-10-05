"""The `status` frame's kinds are one closed vocabulary across three files.

The provider emits them, the chat page's `turn_phase.js` and the builder
preview pane label them. A kind added on one side only fails here.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.chat.kai_engine_provider import STATUS_KINDS

ROOT = Path(__file__).resolve().parents[1]
PROVIDER = ROOT / "app" / "chat" / "kai_engine_provider.py"
TURN_PHASE_JS = ROOT / "app" / "web" / "static" / "js" / "turn_phase.js"
PREVIEW_JS = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js"
PANE_ONLY_PHASES = {"opening", "processing"}


def _emitted_status_kinds() -> set[str]:
    kinds: set[str] = set()
    for node in ast.walk(ast.parse(PROVIDER.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Dict):
            continue
        literal = {
            k.value: v.value
            for k, v in zip(node.keys, node.values, strict=True)
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
        }
        if literal.get("type") == "status":
            kinds.add(literal["kind"])
    return kinds


def _chat_label_kinds() -> set[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        f"import {{ TURN_PHASE_LABELS }} from {json.dumps(TURN_PHASE_JS.as_uri())};\n"
        "process.stdout.write(JSON.stringify(Object.keys(TURN_PHASE_LABELS)));"
    )
    out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return set(json.loads(out.stdout))


def _pane_label_kinds() -> set[str]:
    js = PREVIEW_JS.read_text(encoding="utf-8")
    block = re.search(r"var PHASE_LABELS = \{(.*?)\n  \};", js, re.DOTALL)
    assert block, "builder_preview.js no longer declares `var PHASE_LABELS = {…};`"
    return set(re.findall(r"^\s*(\w+):", block.group(1), re.MULTILINE))


def test_the_provider_emits_exactly_the_declared_kinds():
    assert _emitted_status_kinds() == set(STATUS_KINDS)


def test_the_chat_page_labels_exactly_the_declared_kinds():
    assert _chat_label_kinds() == set(STATUS_KINDS)


def test_the_preview_pane_labels_exactly_the_declared_kinds_beside_its_own_phases():
    assert _pane_label_kinds() - PANE_ONLY_PHASES == set(STATUS_KINDS)
