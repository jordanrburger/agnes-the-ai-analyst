from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE_URL = (ROOT / "app" / "web" / "static" / "js" / "chat_mentions.js").as_uri()
CHAT_JS = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text(encoding="utf-8")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(body: str):
    script = (
        "import { mentionQuery, mentionToken, insertMention, rankMentions, tablesFromCatalog,"
        f' artifactsFromList, peopleFromUsers }} from "{MODULE_URL}";\n' + body
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_an_at_sign_opens_a_mention_only_at_a_word_start():
    out = _run(
        """
console.log(JSON.stringify([
  mentionQuery("Compare @dea", 12),
  mentionQuery("@", 1),
  mentionQuery("mail me at dana@example.com", 27),
  mentionQuery("Compare @deals and", 18),
]))
"""
    )
    assert out == [{"start": 8, "needle": "dea"}, {"start": 0, "needle": ""}, None, None]


def test_a_mention_is_plain_text_carrying_its_id():
    out = _run(
        """
const item = {kind: "artifact", id: "TRq3", label: "Q3 [draft] review"};
console.log(JSON.stringify([
  mentionToken(item),
  insertMention("Compare @q3 with last year", {start: 8, needle: "q3"}, 11, item),
]))
"""
    )
    assert out[0] == "@Q3 (draft) review [artifact:TRq3]"
    assert out[1] == {
        "value": "Compare @Q3 (draft) review [artifact:TRq3]  with last year",
        "caret": len("Compare @Q3 (draft) review [artifact:TRq3] "),
    }


def test_matches_rank_prefix_then_word_then_anywhere():
    out = _run(
        """
const items = [
  {kind: "table", id: "x_deals", label: "Old deals archive"},
  {kind: "table", id: "deals_closed", label: "deals_closed"},
  {kind: "table", id: "ideals", label: "Ideals"},
  {kind: "table", id: "accounts", label: "accounts"},
];
console.log(JSON.stringify(rankMentions(items, "deal").map((i) => i.id)));
"""
    )
    assert out == ["deals_closed", "x_deals", "ideals"]


def test_sources_map_list_endpoints_and_keep_internal_tables_last():
    out = _run(
        """
console.log(JSON.stringify([
  tablesFromCatalog({tables: [{id: "agnes_audit", display_name: "Audit", query_mode: "internal"}, {id: "accounts", name: "accounts", query_mode: "local"}]}),
  artifactsFromList({data: [{id: "a1", title: "Board deck"}]}),
  peopleFromUsers([{email: "dana@example.com", name: "Dana"}, {email: "bot@system.local", name: "Bot"}]),
]))
"""
    )
    assert out[0] == [
        {"kind": "table", "id": "accounts", "label": "accounts"},
        {"kind": "table", "id": "agnes_audit", "label": "Audit"},
    ]
    assert out[1] == [{"kind": "artifact", "id": "a1", "label": "Board deck"}]
    assert out[2] == [{"kind": "person", "id": "dana@example.com", "label": "Dana"}]


def test_the_composer_wires_the_mention_menu_and_people_only_for_admins():
    assert "_onMentionInput();" in CHAT_JS
    assert "if (_mentionMenu.open && _mentionKeydown(e)) return;" in CHAT_JS
    assert '(_capabilitySnapshot() || {}).is_admin\n      ? api("/api/users")' in CHAT_JS
