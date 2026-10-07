"""Run the shipped, DOM-free slide-detection model through node.

The model file is an IIFE that assigns ``AgnesSlideModel`` onto the global
object, so node can evaluate it as-is: no DOM, no copy of the source. Mirrors
``tests/_transcript_js.py``."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODEL_JS = Path("app/web/static/artifacts/slide-model.js")


def run_model(expr: str, **inputs) -> object:
    """Evaluate ``expr`` (JS, may reference ``M`` = the model and each
    keyword in ``inputs`` as a JSON-decoded variable) and return its
    JSON-decoded value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    decls = "".join(f"const {k} = {json.dumps(v)};\n" for k, v in inputs.items())
    script = (
        MODEL_JS.read_text(encoding="utf-8")
        + "\nconst M = globalThis.AgnesSlideModel;\n"
        + decls
        + f"console.log(JSON.stringify({expr}));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
