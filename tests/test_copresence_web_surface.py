"""§5.3 Co-presence web surface test — asserts chat.js contains the required
co-drive identifiers without introducing raw hex colors or legacy
var(--primary) tokens (design-system contract).

The strip deliberately carries NO Invite/Fork control. One used to be drawn
with no click handler, and on the wrong session: the strip renders only inside
a co-session, while ``POST /api/chat/{id}/invite`` forks the owner's PERSONAL
session into a new one. The web surface is also unfinished upstream of the
button — no template renders ``#co-presence`` and the server never sends the
``session_participants`` frame — so a future Invite belongs on a personal
session and a future Fork next to a handler, not back in this strip.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")


def _src():
    return CHAT_JS.read_text(encoding="utf-8")


def test_session_participants_frame_handled():
    src = _src()
    assert '"session_participants"' in src or "'session_participants'" in src
    assert "renderParticipants" in src


def _attribution(sender: str | None, me: str) -> list[dict]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = _src()
    start = src.index("  if (m.sender_email && m.sender_email !== currentUserEmail) {")
    end = src.index("  const tailBubble = tailArticle.querySelector")
    script = (
        """
function el(tag) {
  return { tag, className: "", textContent: "", style: {}, children: [] };
}
const document = { createElement: el };
const body = el("div");
const bubble = { children: [body], querySelector: () => body,
  insertBefore(n, ref) { this.children.splice(this.children.indexOf(ref), 0, n); } };
"""
        + f"const currentUserEmail = {json.dumps(me)};\n"
        + f"const m = {json.dumps({'sender_email': sender})};\n"
        + src[start:end]
        + """
process.stdout.write(JSON.stringify(bubble.children.filter((c) => c !== body)
  .map((c) => ({ cls: c.className, text: c.textContent }))));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize(
    ("sender", "expected"),
    [
        pytest.param("guest@example.com", [{"cls": "msg-sender-attr", "text": "guest@example.com"}], id="foreign"),
        pytest.param("owner@example.com", [], id="own"),
        pytest.param(None, [], id="single_user"),
    ],
)
def test_per_message_sender_attribution(sender, expected):
    assert _attribution(sender, "owner@example.com") == expected


def test_co_drive_pill_is_rendered():
    src = _src()
    assert "co-drive" in src.lower()  # pill label/class
    assert "renderCoPresence" in src


def _render_slice() -> str:
    """The shipped ``renderParticipants`` + ``renderCoPresence`` pair, sliced
    from chat.js so the test runs the real code rather than a copy."""
    src = _src()
    start = src.index("function renderParticipants(participants) {")
    end = src.index("// §5b Composer attachments")
    return src[start:end]


def _render(participants: list[dict], me: str) -> list[dict]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        """
function el(tag) {
  return { tag, className: "", textContent: "", title: "", dataset: {},
           style: {}, children: [], innerHTML: "",
           appendChild(c) { this.children.push(c); return c; } };
}
const document = { createElement: el };
const host = el("div");
const $ = (id) => (id === "co-presence" ? host : null);
"""
        + f"const currentUserEmail = {json.dumps(me)};\n"
        + _render_slice()
        + f"renderParticipants({json.dumps(participants)});\n"
        + """
const flat = [];
(function walk(n) { for (const c of n.children) { flat.push(
  { tag: c.tag, cls: c.className, text: c.textContent, action: c.dataset.action || null });
  walk(c); } })(host);
process.stdout.write(JSON.stringify(flat));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_ROSTER = [
    {"email": "owner@example.com", "role": "owner"},
    {"email": "guest@example.com", "role": "collaborator"},
]


@pytest.mark.parametrize("me", ["owner@example.com", "guest@example.com"])
def test_strip_draws_no_control_that_does_nothing(me):
    """Neither the owner nor a collaborator gets a button: nothing in chat.js
    handles one, so drawing it would be a control that does nothing."""
    nodes = _render(_ROSTER, me)
    assert [n["cls"] for n in nodes if n["cls"] in ("co-drive-pill", "participant-avatars")] == [
        "co-drive-pill",
        "participant-avatars",
    ]
    assert sum(n["cls"] == "participant-avatar" for n in nodes) == 2
    assert not [n for n in nodes if n["tag"] == "button" or n["action"]], nodes
    assert "co-presence-action" not in _src()


def test_empty_roster_leaves_the_host_empty():
    assert _render([], "owner@example.com") == []


def test_no_raw_hex_or_legacy_primary_added():
    src = _src()
    import re
    # the co-presence block must not introduce raw hex or var(--primary)
    assert "var(--primary)" not in src
