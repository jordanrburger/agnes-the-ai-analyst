from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PASSAGE_JS = Path("app/web/static/artifacts/passage.js")
GUEST_READER_JS = Path("app/web/static/artifacts/guest-reader.js")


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


_GUEST_DOM = """
const attrs = { src: frameSrc };
const frame = { getAttribute: (k) => attrs[k] ?? null, setAttribute: (k, v) => { attrs[k] = String(v); } };
const root = { getAttribute: () => null, querySelector: () => null, addEventListener: () => {} };
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.location = { hash: outerHash, href: "https://reader.example/p/s1/v/2" + outerHash, origin: "https://reader.example" };
globalThis.document = {
  title: "",
  querySelector: (sel) => (sel === ".gr" ? root : null),
  getElementById: (id) => (id === "gr-frame" ? frame : null),
  addEventListener: () => {},
};
"""


def guest_frame_src(outer_hash: str, frame_src: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        f"const outerHash = {json.dumps(outer_hash)};\nconst frameSrc = {json.dumps(frame_src)};\n"
        + _GUEST_DOM
        + GUEST_READER_JS.read_text(encoding="utf-8")
        + "\nconsole.log(JSON.stringify(attrs.src));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
