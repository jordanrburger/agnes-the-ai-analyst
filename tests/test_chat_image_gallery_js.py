from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _helpers() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("const GALLERY_IMAGE_EXT")
    end = js.index("const _galleryQueue")
    return js[start:end]


def _run(body: str) -> object:
    script = (
        '"use strict";\n'
        'const OUTPUTS_PREFIX = "outputs/";\n'
        'function isDeliverable(f) { return typeof f.path === "string" && f.path.startsWith(OUTPUTS_PREFIX); }\n'
        + _helpers()
        + "\n"
        + body
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_only_outputs_images_qualify() -> None:
    out = _run(
        """
const files = [
  { path: "outputs/a.png", name: "a.png" },
  { path: "outputs/b.JPG", name: "b.JPG" },
  { path: "outputs/c.webp", name: "c.webp" },
  { path: "outputs/d.gif", name: "d.gif" },
  { path: "outputs/e.svg", name: "e.svg" },
  { path: "outputs/f.pdf", name: "f.pdf" },
  { path: "uploads/g.png", name: "g.png" },
];
console.log(JSON.stringify(files.filter(isGalleryImage).map((f) => f.name)));
"""
    )
    assert out == ["a.png", "b.JPG", "c.webp", "d.gif"]


def test_thumb_url_encodes_chat_and_path() -> None:
    out = _run('console.log(JSON.stringify(galleryThumbUrl("chat_1", "outputs/a b&c.png")));')
    assert out == "/api/chat/sessions/chat_1/files/thumb?path=outputs%2Fa%20b%26c.png"


def test_load_queue_never_runs_more_than_the_limit() -> None:
    out = _run(
        """
const q = createLoadQueue(4);
let active = 0, peak = 0, started = 0;
const releases = [];
for (let i = 0; i < 10; i++) {
  q.enqueue((done) => { started++; active++; peak = Math.max(peak, active); releases.push(() => { active--; done(); done(); }); });
}
const afterEnqueue = started;
while (releases.length) releases.shift()();
console.log(JSON.stringify({ afterEnqueue, started, peak }));
"""
    )
    assert out == {"afterEnqueue": 4, "started": 10, "peak": 4}
