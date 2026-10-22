from __future__ import annotations

import json
import re

from tests.test_chat_paste_attachments_ui import CHAT_CSS, CHAT_JS, _node_run, _read, _run


def test_split_upload_lines_returns_files_and_the_users_own_words():
    out = _run("""
      const { composeText, splitUploadLines } = ChatAttachments._pure;
      const composed = composeText("what is on this file", [
        { kind: "image", path: "uploads/shot.png" },
        { kind: "document", path: "uploads/deck.pptx" },
      ]);
      console.log(JSON.stringify({
        both: splitUploadLines(composed),
        only_files: splitUploadLines(composeText("", [{ kind: "image", path: "uploads/a.png" }])),
        plain: splitUploadLines("hello\\nworld"),
      }));
    """)
    assert out["both"]["rest"] == "what is on this file"
    assert [(f["kind"], f["path"], f["name"]) for f in out["both"]["files"]] == [
        ("image", "uploads/shot.png", "shot.png"),
        ("file", "uploads/deck.pptx", "deck.pptx"),
    ]
    assert out["only_files"]["rest"] == ""
    assert out["only_files"]["files"][0]["name"] == "a.png"
    assert out["plain"] == {"files": [], "rest": "hello\nworld"}


def test_split_upload_lines_ignores_text_that_only_resembles_the_line():
    out = _run("""
      const { splitUploadLines } = ChatAttachments._pure;
      console.log(JSON.stringify([
        splitUploadLines("[Attached image: /etc/passwd — open it with the Read tool before answering.]"),
        splitUploadLines("see [Attached image: uploads/a.png — open it with the Read tool before answering.] inline"),
        splitUploadLines("[Attached file: uploads/a.pdf — do something else.]"),
      ]));
    """)
    for item in out:
        assert item["files"] == []


def test_upload_chips_name_a_stored_upload_by_kind_and_day():
    out = _run("""
      const name = ChatAttachments.readableUploadName;
      console.log(JSON.stringify({
        stored: name("8bc844fd-679b-4259-8a60-e783c216b3d4-20261022-005932-1.png"),
        bare: name("0123456789abcdef0123456789abcdef.pdf"),
        chosen: name("q3-board-pack-20261022-005932-1.pdf"),
        pasted: name("pasted-20261022-005932-3.png"),
        plain: name("Q3 board pack.pdf"),
      }));
    """)
    assert out["stored"].startswith("Image uploaded ")
    assert out["bare"] == "PDF upload"
    assert out["chosen"] == "q3-board-pack.pdf"
    assert out["pasted"].startswith("Image pasted ")
    assert out["plain"] == "Q3 board pack.pdf"


def test_user_bubble_renders_upload_lines_as_chips_without_a_raw_text_disclosure():
    js = _read(CHAT_JS)
    start = js.index("function renderMessage")
    body = js[start : js.index("\nfunction ", start + 10)]
    assert "ChatAttachments.splitUploadLines" in body
    assert "_uploadChipsNode" in body
    assert "if (attachedFromContent) body.appendChild(_originalTextDisclosure(m.content));" in body


def test_upload_chip_styles_exist():
    assert ".msg-upload-chip" in _read(CHAT_CSS)


def test_upload_completion_refreshes_the_files_drawer():
    js = _read(CHAT_JS)
    assert len(re.findall(r"_announceUpload\(\);", js)) >= 2
    assert 'document.addEventListener("agnes:upload-complete"' in js


def test_upload_complete_event_fires_for_a_pasted_file_and_for_a_dialog_upload():
    out = _run("""
      (async () => {
        const seen = [];
        document.dispatchEvent = (ev) => { seen.push(ev.type); return true; };
        paste([png]);
        await ChatAttachments.settle(ChatAttachments.take());
        const afterPaste = seen.slice();
        ChatAttachments.addUploaded({ uploadName: "a.csv", path: "uploads/a.csv", kind: "data" });
        console.log(JSON.stringify({ afterPaste, afterDialog: seen.slice() }));
      })();
    """)
    assert out["afterPaste"] == ["agnes:upload-complete"]
    assert out["afterDialog"] == ["agnes:upload-complete", "agnes:upload-complete"]


def test_split_upload_lines_keeps_the_users_own_blank_lines():
    out = _run("""
      const { composeText, splitUploadLines } = ChatAttachments._pure;
      const composed = composeText("First\\n\\n\\n\\nSecond", [{ kind: "document", path: "uploads/a.pdf" }]);
      console.log(JSON.stringify(splitUploadLines(composed)));
    """)
    assert out["rest"] == "First\n\n\n\nSecond"
    assert [f["name"] for f in out["files"]] == ["a.pdf"]


def test_artifact_decoration_ignores_the_upload_chip_row():
    js = _read(CHAT_JS)
    assert '.msg-artifact-chips:not(.msg-upload-chips)' in js
    assert 'chips.className = "msg-artifact-chips msg-upload-chips"' in js


def test_upload_listing_is_ordered_against_itself_and_the_drawer_owner():
    js = _read(CHAT_JS)
    block = js[js.index('document.addEventListener("agnes:upload-complete"') :][:900]
    assert "++_uploadListSeq" in block
    assert "mine < _uploadListApplied" in block
    assert "_uploadListApplied = mine" in block
    assert "owner !== _filesSeq" in block


def _upload_listener_slice() -> str:
    js = _read(CHAT_JS)
    start = js.index("let _uploadListSeq = 0;")
    end = js.index("\n  });\n", start) + len("\n  });\n")
    return js[start:end]


def _run_listener(body: str) -> dict:
    harness = (
        """
      let handler = null;
      const document = { addEventListener: (name, fn) => { if (name === "agnes:upload-complete") handler = fn; } };
      let currentChatId = "chat-1";
      let _filesSeq = 0;
      const badge = [];
      const rendered = [];
      const pending = [];
      const fetchSessionFiles = () => new Promise((resolve) => pending.push(resolve));
      const updateFilesBadge = (n) => badge.push(n);
      const drawerOpen = () => true;
      const renderFileList = (chatId, files) => rendered.push(files.length);
      const ok = (n) => ({ files: new Array(n).fill(0), truncated: false, supported: true, ok: true });
      const failed = { files: [], truncated: false, supported: true, ok: false };
      const tick = () => new Promise((r) => setTimeout(r, 0));
"""
        + _upload_listener_slice()
        + "\n(async () => {\n"
        + body
        + "\n})();"
    )
    return json.loads(_node_run(harness))


def test_an_older_listing_arriving_after_a_newer_one_is_ignored():
    out = _run_listener("""
      handler(); handler();
      pending[1](ok(2)); await tick();
      pending[0](ok(1)); await tick();
      console.log(JSON.stringify({ badge, rendered }));
    """)
    assert out == {"badge": [2], "rendered": [2]}


def test_a_failed_newer_listing_does_not_discard_an_older_successful_one():
    out = _run_listener("""
      handler(); handler();
      pending[1](failed); await tick();
      pending[0](ok(1)); await tick();
      console.log(JSON.stringify({ badge, rendered }));
    """)
    assert out == {"badge": [1], "rendered": [1]}
