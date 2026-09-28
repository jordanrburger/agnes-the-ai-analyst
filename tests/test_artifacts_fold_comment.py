""" "Incorporate into a new version" — an open comment, handed to the Discuss chat.

On the artifact detail page each OPEN comment offers an Editor one more
action: open the full "Discuss in Agnes" conversation about this artifact
with a PRE-FILLED, never sent, request to fold exactly that comment into a
new version and mark it addressed there. Nothing new is written by the
page: the agent's version submit and status change still go through the
existing approval cards.

What is pinned here:

- the template stamps the door (`data-fold-url`) only for an Editor who may
  start a chat, on an artifact that can still take a version (not final,
  not trashed);
- the comments panel renders the button only on an open comment, same tab,
  carrying nothing but the comment ID;
- the chat page builds the sentence itself, from a fixed template and the
  comment it fetches as the current user — no free text rides in the URL, so
  a crafted link cannot plant a message; an unknown or unreadable comment
  simply yields no fold prefill and no error;
- the discuss persona knows the flow.

The JS halves run under node from the shipped files (sliced or imported,
never copied), in the style of tests/test_chat_starter_click.py.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)

REPO = Path(__file__).resolve().parents[1]
ARTIFACTS_JS = REPO / "app/web/static/js/artifacts.js"
CHAT_JS = REPO / "app/web/static/js/chat.js"
FOLD_JS = REPO / "app/web/static/js/chat_fold_comment.js"
DETAIL_HTML = REPO / "app/web/templates/artifact_detail.html"
DOCS = REPO / "docs/artifacts.md"

LABEL = "Incorporate into a new version"


def _node(script: str) -> str:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


def _code_only(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


# ── the template: who gets the door ─────────────────────────────────────────


def _comments_root(text: str) -> str:
    return text.split('id="pd-comments"', 1)[1].split(">", 1)[0]


@pytest.fixture
def may_chat(monkeypatch):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)


def test_an_editor_who_may_chat_gets_the_fold_door(web_client, owner_headers, fake_service, may_chat):  # noqa: F811
    pub = _make_pub(fake_service, "Fold doc")
    # The fake mints share_id == id; tell them apart so the assertion means
    # something.
    fake_service.repo.update_settings(pub["id"], share_id="shr_distinct")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    root = _comments_root(text)
    # The same address "Discuss in Agnes" opens, by share id — never the
    # internal id, so a rotated link cuts this door off with the link.
    assert 'data-fold-url="/chat?artifact=shr_distinct"' in root
    assert pub["id"] not in root.split("data-fold-url", 1)[1].split('"', 2)[1]


def test_a_reader_gets_no_fold_door(web_client, viewer_headers, fake_service, may_chat):  # noqa: F811
    pub = _make_pub(fake_service, "Fold doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text
    assert "data-fold-url" not in _comments_root(text)


def test_no_door_without_a_chat_to_open(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: False)
    pub = _make_pub(fake_service, "Fold doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert "data-fold-url" not in _comments_root(text)


@pytest.mark.parametrize("status", ["final", "trashed"])
def test_no_door_on_final_or_trashed(web_client, owner_headers, fake_service, may_chat, status):  # noqa: F811
    pub = _make_pub(fake_service, "Fold doc")
    fake_service.repo.update_settings(pub["id"], status=status)
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    assert "data-fold-url" not in _comments_root(text)


# ── the comments panel: which rows get the button ───────────────────────────


def _actions_for_source() -> str:
    js = ARTIFACTS_JS.read_text(encoding="utf-8")
    start = js.index("function actionsFor(row) {")
    end = js.index("function card(row) {", start)
    return js[start:end]


def _render_actions(row: dict, *, can_manage: bool, fold_url: str) -> list[dict]:
    """Run the shipped `actionsFor` under node with a tiny element model and
    report the rendered nodes (tag, text, href, target)."""
    script = "\n".join(
        [
            "const window = { confirmModal: async () => false };",
            "function mk(tag) { return { tag, text: '', attrs: {}, children: [], type: '',",
            "  set href(v) { this.attrs.href = v; }, get href() { return this.attrs.href; },",
            "  set target(v) { this.attrs.target = v; }, get target() { return this.attrs.target; },",
            "  set rel(v) { this.attrs.rel = v; }, get rel() { return this.attrs.rel; },",
            "  set textContent(v) { this.text = v; }, get textContent() { return this.text; },",
            "  setAttribute(k, v) { this.attrs[k] = v; }, addEventListener() {},",
            "  appendChild(c) { this.children.push(c); return c; },",
            "  insertBefore(c) { this.children.unshift(c); return c; }, get firstChild() { return this.children[0]; } }; }",
            "function el(tag, cls, text) { const n = mk(tag); n.attrs.class = cls || ''; if (text != null) n.text = text; return n; }",
            "const document = { createElement: mk };",
            "const liveVersions = [2, 1];",
            "async function setStatus() {}",
            f"const canManage = {json.dumps(can_manage)};",
            f"const foldUrl = {json.dumps(fold_url)};",
            _actions_for_source(),
            f"const bar = actionsFor({json.dumps(row)});",
            "const flat = [];",
            "(function walk(n) { flat.push({ tag: n.tag, text: n.text, href: n.attrs.href || null, target: n.attrs.target || null }); n.children.forEach(walk); })(bar);",
            "console.log(JSON.stringify(flat));",
        ]
    )
    return json.loads(_node(script))


def _open_row(**over) -> dict:
    row = {"id": "pct_abc123", "status": "open", "kind": "document", "title": "Round 1", "body": "x", "mine": False}
    row.update(over)
    return row


def test_an_open_comment_gets_the_button_for_an_editor():
    nodes = _render_actions(_open_row(), can_manage=True, fold_url="/chat?artifact=shr_1")
    links = [n for n in nodes if n["text"] == LABEL]
    assert len(links) == 1
    link = links[0]
    # A plain link, same tab, carrying only the comment ID — never its text.
    assert link["tag"] == "a"
    assert link["href"] == "/chat?artifact=shr_1&comment=pct_abc123"
    assert link["target"] is None
    # It comes first: it is the action the row exists for.
    texts = [n["text"] for n in nodes if n["tag"] in ("a", "button")]
    assert texts[0] == LABEL
    # ...and the existing actions are all still there.
    assert "Mark addressed in" in texts and "Dismiss" in texts


def test_the_comment_id_is_url_encoded():
    nodes = _render_actions(_open_row(id="a b&c"), can_manage=True, fold_url="/chat?artifact=shr_1")
    assert [n["href"] for n in nodes if n["text"] == LABEL] == ["/chat?artifact=shr_1&comment=a%20b%26c"]


@pytest.mark.parametrize("status", ["addressed", "dismissed"])
def test_a_decided_comment_gets_no_button(status):
    nodes = _render_actions(
        _open_row(status=status, addressed_in_version=2), can_manage=True, fold_url="/chat?artifact=shr_1"
    )
    assert not [n for n in nodes if n["text"] == LABEL]
    assert "Reopen" in [n["text"] for n in nodes]


def test_a_non_editor_gets_no_button_even_on_their_own_comment():
    nodes = _render_actions(_open_row(mine=True), can_manage=False, fold_url="/chat?artifact=shr_1")
    assert not [n for n in nodes if n["text"] == LABEL]
    assert "Withdraw" in [n["text"] for n in nodes]


def test_no_door_no_button():
    nodes = _render_actions(_open_row(), can_manage=True, fold_url="")
    assert not [n for n in nodes if n["text"] == LABEL]


def test_the_panel_reads_the_door_from_the_template():
    js = _code_only(ARTIFACTS_JS.read_text(encoding="utf-8"))
    assert "wrap.dataset.foldUrl" in js


# ── the chat page: the sentence is built here, from the comment ID only ─────


def _fold_module(script_body: str, fetch_calls: list[dict]) -> dict:
    """Import the shipped module and run `script_body` against it with a
    scripted fetch: `fetch_calls` is what each call, in order, answers."""
    script = "\n".join(
        [
            f"import * as m from {json.dumps(FOLD_JS.resolve().as_uri())};",
            f"const answers = {json.dumps(fetch_calls)};",
            "const urls = [];",
            "const fetchImpl = async (url, opts) => {",
            "  urls.push([url, (opts || {}).credentials || null]);",
            "  const a = answers.shift();",
            "  if (!a) throw new Error('unexpected fetch ' + url);",
            "  if (a.throw) throw new Error('network');",
            "  return { ok: a.ok, status: a.status || (a.ok ? 200 : 500), json: async () => a.body };",
            "};",
            script_body,
            "console.log(JSON.stringify({ result, urls }));",
        ]
    )
    return json.loads(_node(script))


def test_the_prompt_follows_the_fixed_template():
    out = _fold_module(
        "const result = m.foldCommentPrompt({ id: 'pct_1', kind: 'document', title: 'Positioning — round 1', body: 'x' });",
        [],
    )
    assert out["result"] == (
        'Incorporate the comment "Positioning — round 1" (pct_1) into a new version of this document. '
        "Keep everything else unchanged, show me what you changed, and after publishing mark that "
        "comment as addressed in the new version."
    )


def test_the_label_falls_back_to_the_first_words_or_the_quote():
    out = _fold_module(
        "const result = ["
        "m.commentLabel({ kind: 'document', body: '## Numbers are off\\nsecond line' }),"
        "m.commentLabel({ kind: 'passage', selector: { exact: 'revenue grew 40%' }, body: 'wrong' }),"
        "m.commentLabel({ kind: 'document', body: '' }),"
        "m.commentLabel({ kind: 'document', title: 'x'.repeat(200) }),"
        "];",
        [],
    )
    long_label = out["result"][3]
    assert out["result"][:3] == ["Numbers are off", "revenue grew 40%", "Document comment"]
    assert len(long_label) <= 81 and long_label.endswith("…")


def test_a_readable_comment_yields_the_prefill_as_the_current_user():
    out = _fold_module(
        "const result = await m.loadFoldCommentPrefill('shr_9', 'pct_1', fetchImpl);",
        [
            {"ok": True, "body": {"id": "art_1", "share_id": "shr_9"}},
            {"ok": True, "body": {"id": "pct_1", "kind": "document", "title": "Round 1", "status": "open"}},
        ],
    )
    assert out["result"].startswith('Incorporate the comment "Round 1" (pct_1) into a new version')
    assert out["urls"] == [
        ["/api/artifacts/by-share/shr_9", "same-origin"],
        ["/api/artifacts/art_1/comments/pct_1", "same-origin"],
    ]


def test_a_bare_artifact_id_is_used_when_the_share_lookup_misses():
    out = _fold_module(
        "const result = await m.loadFoldCommentPrefill('art_1', 'pct_1', fetchImpl);",
        [
            {"ok": False, "status": 404, "body": {"detail": {"error": "artifact_not_found"}}},
            {"ok": True, "body": {"id": "pct_1", "kind": "document", "title": "Round 1", "status": "open"}},
        ],
    )
    assert out["result"] is not None
    assert out["urls"][1][0] == "/api/artifacts/art_1/comments/pct_1"


@pytest.mark.parametrize(
    "answers",
    [
        # unknown comment
        [{"ok": True, "body": {"id": "art_1"}}, {"ok": False, "status": 404, "body": {}}],
        # a network failure
        [{"throw": True}],
        # a body that is not a comment
        [{"ok": True, "body": {"id": "art_1"}}, {"ok": True, "body": "nope"}],
    ],
)
def test_an_unknown_or_unreadable_comment_yields_no_prefill_and_no_error(answers):
    out = _fold_module("const result = await m.loadFoldCommentPrefill('shr_9', 'pct_1', fetchImpl);", answers)
    assert out["result"] is None


def test_a_malformed_comment_id_never_reaches_the_network():
    out = _fold_module(
        "const result = await m.loadFoldCommentPrefill('shr_9', '../x?y', fetchImpl);",
        [],
    )
    assert out["result"] is None and out["urls"] == []


def test_the_id_in_the_sentence_is_the_servers_not_the_urls():
    """The sentence names the comment the API returned; a link's id is only
    ever used to look it up."""
    out = _fold_module(
        "const result = await m.loadFoldCommentPrefill('shr_9', 'pct_1', fetchImpl);",
        [
            {"ok": True, "body": {"id": "art_1"}},
            {"ok": True, "body": {"id": "pct_1", "kind": "document", "title": "<b>Round</b> 1", "status": "open"}},
        ],
    )
    # Author text passes through as text; the composer takes it as a value.
    assert '"<b>Round</b> 1" (pct_1)' in out["result"]


def test_the_chat_page_reads_only_the_comment_id_from_the_url():
    js = CHAT_JS.read_text(encoding="utf-8")
    code = _code_only(js)
    assert 'from "./chat_fold_comment.js"' in code
    taker = js[js.index("function _takeFoldCommentIdFromUrl(") :]
    taker = taker[: taker.index("\n}\n")]
    assert 'searchParams.get("comment")' in taker
    assert 'searchParams.delete("comment")' in taker
    assert "replaceState" in taker
    # The deep link hands the id to the prefill, never any text.
    deep_link = js[js.index("const _artifactId = _takeArtifactIdFromUrl();") :]
    deep_link = deep_link[: deep_link.index("initChatOnboarding(")]
    assert "const _foldCommentId = _takeFoldCommentIdFromUrl();" in deep_link
    assert "_prefillArtifactStarter(_artifactId, _foldCommentId)" in deep_link


def test_the_fold_prefill_never_sends_and_never_overwrites_a_draft():
    js = CHAT_JS.read_text(encoding="utf-8")
    fn = js[js.index("function _prefillArtifactStarter(") :]
    fn = fn[: fn.index("\n}\n")]
    assert "loadFoldCommentPrefill(" in fn
    assert "_setComposerText(" in fn
    assert "submit" not in fn.lower()
    # A recovered draft, or something typed while the comment loaded, wins.
    assert fn.count("value.trim()") >= 2
    # No fold text → the ordinary starter, as before.
    assert "ARTIFACT_STARTER_PROMPT" in fn


# ── the persona knows the flow ──────────────────────────────────────────────


def test_the_discuss_persona_describes_incorporating_a_comment():
    from app.chat.profiles import get_profile

    p = get_profile("artifact-discuss")
    for text in (p.claude_md, p.skill_body):
        assert "artifact_comment_get" in text
        assert 'representation="source"' in text
        assert "base_version" in text
        assert "artifact_comment_status" in text
        assert "addressed" in text
        # Confirm with a link to the new version.
        assert "link" in text


# ── docs ────────────────────────────────────────────────────────────────────


def test_the_docs_describe_the_button():
    docs = DOCS.read_text(encoding="utf-8")
    assert LABEL in docs
    assert "?artifact=<share_id>&comment=<thread_id>" in docs


def test_the_detail_template_has_no_fold_text_of_its_own():
    """The sentence lives in one place (chat_fold_comment.js); the detail
    page only points at the chat."""
    html = DETAIL_HTML.read_text(encoding="utf-8")
    assert "Incorporate the comment" not in html
    assert "data-fold-url=" in html
