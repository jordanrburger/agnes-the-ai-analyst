from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PASSAGE_JS = Path("app/web/static/artifacts/passage.js")


def run_passage(expr: str, **inputs) -> object:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    decls = "".join(f"const {k} = {json.dumps(v)};\n" for k, v in inputs.items())
    script = (
        PASSAGE_JS.read_text(encoding="utf-8")
        + "\nconst P = globalThis.AgnesPassage;\n"
        + decls
        + f"console.log(JSON.stringify({expr}));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
