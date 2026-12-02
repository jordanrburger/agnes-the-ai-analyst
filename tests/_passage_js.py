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
const listeners = {};
const written = [];
function element(tag) {
  const node = { tag, children: [], hidden: false, textContent: "", value: "", style: {},
    setAttribute() {}, addEventListener() {}, appendChild(c) { this.children.push(c); }, removeChild() {},
    focus() {}, select() {} };
  return node;
}
const toastEl = element("p");
toastEl.hidden = true;
const frameWindow = { postMessage: () => {} };
const frame = { contentWindow: frameWindow, addEventListener: () => {},
  getAttribute: (k) => attrs[k] ?? null, setAttribute: (k, v) => { attrs[k] = String(v); } };
const root = { getAttribute: (k) => rootAttrs[k] ?? null, querySelector: () => null, addEventListener: () => {} };
globalThis.window = globalThis;
globalThis.addEventListener = (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); };
globalThis.location = { hash: outerHash, href: "https://reader.example/p/s1/v/2" + outerHash, origin: "https://reader.example" };
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: {
  writeText: (text) => clipboardOk ? (written.push(text), Promise.resolve()) : Promise.reject(new Error("blocked")) } } });
globalThis.document = {
  title: "",
  body: element("body"),
  createElement: element,
  execCommand: () => false,
  querySelector: (sel) => (sel === ".gr" ? root : null),
  getElementById: (id) => (id === "gr-frame" ? frame : id === "gr-toast" ? toastEl : null),
  addEventListener: () => {},
};
function fromFrame(data) {
  (listeners.message || []).forEach((fn) => fn({ source: frameWindow, data }));
}
"""


def _run_guest(outer_hash: str, frame_src: str, tail: str, root_attrs: dict | None = None, clipboard_ok: bool = True):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        f"const outerHash = {json.dumps(outer_hash)};\nconst frameSrc = {json.dumps(frame_src)};\n"
        f"const rootAttrs = {json.dumps(root_attrs or {})};\nconst clipboardOk = {json.dumps(clipboard_ok)};\n"
        + _GUEST_DOM
        + GUEST_READER_JS.read_text(encoding="utf-8")
        + "\n"
        + tail
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def guest_frame_src(outer_hash: str, frame_src: str) -> str:
    return _run_guest(outer_hash, frame_src, "console.log(JSON.stringify(attrs.src));")


def guest_copies(passage_url: str | None, fragment: object, clipboard_ok: bool = True) -> dict:
    root_attrs = {"data-passage-url": passage_url} if passage_url else {}
    tail = (
        f"fromFrame({{ type: 'guest-passage-link', fragment: {json.dumps(fragment)} }});\n"
        "setTimeout(() => console.log(JSON.stringify({ written, toast: toastEl.hidden ? null : toastEl.textContent,"
        " offered: toastEl.children.filter((c) => c.tag === 'input').map((c) => c.value) }))"
        " || process.exit(0), 0);"
    )
    return _run_guest("", "/p/s1/guest/frame", tail, root_attrs, clipboard_ok)
