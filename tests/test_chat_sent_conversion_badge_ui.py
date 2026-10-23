from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

BADGE_JS = Path("app/web/static/js/chat_conversion_badge.js")
CHAT_JS = Path("app/web/static/js/chat.js")

_HARNESS = """
const fs = require("fs");
const children = (el) => el.children;
function makeEl(tag) {
  const el = {
    tag, children: [], dataset: {}, className: "", textContent: "", isConnected: false,
    appendChild(child) { child.parent = el; child.isConnected = el.isConnected; el.children.push(child); return child; },
    remove() {
      if (!el.parent) return;
      el.parent.children = el.parent.children.filter((c) => c !== el);
      el.parent = null;
      el.isConnected = false;
    },
  };
  return el;
}
global.document = { createElement: makeEl };
global.window = {};
eval(fs.readFileSync(process.env.BADGE_JS, "utf8"));
const Badge = window.ChatConversionBadge;

const timers = [];
const fakeSetTimer = (fn, delay) => { const t = { fn, delay, live: true }; timers.push(t); return t; };
const fakeClearTimer = (t) => { t.live = false; };
async function flush() { for (let i = 0; i < 10; i++) await Promise.resolve(); }
async function fire(max = 5) {
  for (let i = 0; i < max; i++) {
    const t = timers.find((x) => x.live);
    if (!t) return;
    t.live = false;
    t.fn();
    await flush();
  }
}
const badges = (chip) => chip.children.filter((c) => c.className === "cloud-chat-conversion-badge").map((c) => c.dataset.conversion);
function chipIn(root) { const chip = makeEl("span"); root.appendChild(chip); return chip; }
function attachedRoot() { const root = makeEl("div"); root.isConnected = true; return root; }
function upload(over) {
  return Object.assign({ id: "cup_1", filename: "report.docx", owner_chat_id: "chat-1", visible_chat_ids: ["chat-1"], created_at: "2026-10-09T10:00:00Z", conversion: null }, over);
}
const NOW = Date.parse("2026-10-09T12:00:00Z");
function tracker(listFn, chatId = "chat-1") {
  let calls = 0;
  const t = Badge.sentTracker({ fetchList: async () => { calls += 1; return listFn(calls); }, getChatId: () => chatId, setTimer: fakeSetTimer, clearTimer: fakeClearTimer, now: () => NOW });
  return { t, calls: () => calls };
}
"""


def _node_run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + "\n(async () => {\n" + body + "\n})().catch((e) => { console.error(e); process.exit(1); });"
    out = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        check=False,
        env={"BADGE_JS": str(BADGE_JS), "PATH": "/usr/bin:/bin:/usr/local/bin"},
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_sent_file_shows_converting_then_converted():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t } = tracker((n) => [upload({ conversion: n === 1 ? "pending" : "ready" })]);
t.track(chip, "report.docx");
await fire(1);
const first = badges(chip);
await fire(1);
const second = badges(chip);
console.log(JSON.stringify({ first, second, timers: timers.filter((x) => x.live).length }));
"""
    )
    assert result == {"first": ["pending"], "second": ["ready"], "timers": 0}


def test_polling_stops_once_nothing_is_pending():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker(() => [upload({ conversion: "failed" })]);
t.track(chip, "report.docx");
await fire(5);
console.log(JSON.stringify({ badges: badges(chip), calls: calls(), live: timers.filter((x) => x.live).length }));
"""
    )
    assert result == {"badges": ["failed"], "calls": 1, "live": 0}


def test_a_file_that_cannot_be_converted_is_never_looked_up():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker(() => []);
t.track(chip, "notes.txt");
t.track(chip, "photo.png");
await fire(2);
console.log(JSON.stringify({ calls: calls(), size: t.size() }));
"""
    )
    assert result == {"calls": 0, "size": 0}


def test_several_chips_share_one_lookup():
    result = _node_run(
        """
const root = attachedRoot();
const a = chipIn(root);
const b = chipIn(root);
const { t, calls } = tracker(() => [
  upload({ id: "cup_1", filename: "a.docx", conversion: "ready" }),
  upload({ id: "cup_2", filename: "b.pptx", conversion: "pending" }),
]);
t.track(a, "a.docx");
t.track(b, "b.pptx");
await fire(1);
console.log(JSON.stringify({ a: badges(a), b: badges(b), calls: calls() }));
"""
    )
    assert result == {"a": ["ready"], "b": ["pending"], "calls": 1}


def test_the_upload_of_this_chat_wins_over_a_same_named_file_elsewhere():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t } = tracker(() => [
  upload({ id: "cup_other", owner_chat_id: "chat-2", visible_chat_ids: ["chat-2"], conversion: "failed" }),
  upload({ id: "cup_mine", conversion: "ready" }),
]);
t.track(chip, "report.docx");
await fire(1);
console.log(JSON.stringify({ badges: badges(chip) }));
"""
    )
    assert result == {"badges": ["ready"]}


def test_a_chip_that_left_the_page_stops_being_watched():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker(() => [upload({ conversion: "pending" })]);
t.track(chip, "report.docx");
await fire(1);
chip.remove();
await fire(1);
console.log(JSON.stringify({ size: t.size(), calls: calls(), live: timers.filter((x) => x.live).length }));
"""
    )
    assert result == {"size": 0, "calls": 1, "live": 0}


def test_a_failing_lookup_is_retried_slowly_and_then_given_up():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
let calls = 0;
const t = Badge.sentTracker({ fetchList: async () => { calls += 1; throw new Error("offline"); }, getChatId: () => "chat-1", setTimer: fakeSetTimer, clearTimer: fakeClearTimer, now: () => NOW });
t.track(chip, "report.docx");
await fire(1);
const afterFirst = { calls, delays: timers.filter((x) => x.live).map((x) => x.delay) };
await fire(10);
console.log(JSON.stringify({ afterFirst, calls, badges: badges(chip), size: t.size(), live: timers.filter((x) => x.live).length }));
"""
    )
    assert result == {"afterFirst": {"calls": 1, "delays": [60000]}, "calls": 3, "badges": [], "size": 0, "live": 0}


def test_a_pending_chip_keeps_being_checked_through_an_outage():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
let phase = 0;
const t = Badge.sentTracker({
  fetchList: async () => {
    phase += 1;
    if (phase === 1) return [upload({ conversion: "pending" })];
    if (phase <= 5) throw new Error("offline");
    return [upload({ conversion: "ready" })];
  },
  getChatId: () => "chat-1",
  setTimer: fakeSetTimer,
  clearTimer: fakeClearTimer,
  now: () => NOW,
});
t.track(chip, "report.docx");
await fire(1);
const pending = badges(chip);
await fire(4);
const duringOutage = badges(chip);
await fire(1);
console.log(JSON.stringify({ pending, duringOutage, recovered: badges(chip), size: t.size() }));
"""
    )
    assert result == {"pending": ["pending"], "duringOutage": ["pending"], "recovered": ["ready"], "size": 0}


def test_a_conversion_that_starts_after_the_first_lookup_still_shows():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker((n) => [upload({ conversion: n === 1 ? null : n === 2 ? "pending" : "ready" })]);
t.track(chip, "report.docx", "2026-10-09T11:59:30Z");
await fire(1);
const first = badges(chip);
await fire(1);
const second = badges(chip);
await fire(1);
console.log(JSON.stringify({ first, second, third: badges(chip), calls: calls() }));
"""
    )
    assert result == {"first": [], "second": ["pending"], "third": ["ready"], "calls": 3}


def test_an_old_message_without_a_conversion_is_looked_up_once():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker(() => [upload({ conversion: null })]);
t.track(chip, "report.docx", "2026-10-01T09:00:00Z");
await fire(5);
console.log(JSON.stringify({ calls: calls(), size: t.size(), live: timers.filter((x) => x.live).length }));
"""
    )
    assert result == {"calls": 1, "size": 0, "live": 0}


def test_a_fresh_message_stops_waiting_after_a_bounded_number_of_lookups():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t, calls } = tracker(() => [upload({ conversion: null })]);
t.track(chip, "report.docx", "2026-10-09T11:59:30Z");
await fire(40);
console.log(JSON.stringify({ calls: calls(), size: t.size() }));
"""
    )
    assert result == {"calls": 12, "size": 0}


def test_only_the_newest_chip_of_a_replaced_file_takes_the_status():
    result = _node_run(
        """
const root = attachedRoot();
const older = chipIn(root);
const newer = chipIn(root);
const { t } = tracker(() => [upload({ conversion: "pending" })]);
t.track(older, "report.docx", "2026-10-09T11:00:00Z");
t.track(newer, "report.docx", "2026-10-09T11:59:00Z");
await fire(1);
console.log(JSON.stringify({ older: badges(older), newer: badges(newer) }));
"""
    )
    assert result == {"older": [], "newer": ["pending"]}


def test_a_chip_with_a_final_status_is_not_kept_after_its_lookup():
    result = _node_run(
        """
const root = attachedRoot();
const chip = chipIn(root);
const { t } = tracker(() => [upload({ conversion: "ready" })]);
t.track(chip, "report.docx");
await fire(1);
console.log(JSON.stringify({ badges: badges(chip), size: t.size() }));
"""
    )
    assert result == {"badges": ["ready"], "size": 0}


def test_the_sent_message_chips_are_watched_for_conversion():
    source = CHAT_JS.read_text(encoding="utf-8")
    start = source.index("function _uploadChipsNode(files, createdAt) {")
    body = source[start : source.index("function _decorateArtifactChips", start)]
    assert "_sentConversions.track(chip, file.name, createdAt)" in body


def test_every_conversion_state_renders_a_status_mark():
    result = _node_run(
        """
const states = ["pending", "ready", "failed", "refused", "unavailable"];
const out = {};
for (const s of states) {
  const b = Badge.render(s);
  const m = b.innerHTML.match(/data-tone="([^"]+)" data-colour="([^"]+)"/);
  out[s] = [m[1], m[2], b.innerHTML.includes("#triangle-alert")];
}
console.log(JSON.stringify(out));
"""
    )
    assert result["refused"] == ["needs-you", "warning", True]
    assert result["unavailable"] == ["needs-you", "warning", True]
    assert result["failed"][1] == "destructive"
