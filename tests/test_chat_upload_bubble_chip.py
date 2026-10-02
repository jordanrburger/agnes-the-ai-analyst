from __future__ import annotations

import re

from tests.test_chat_paste_attachments_ui import CHAT_CSS, CHAT_JS, _read, _run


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


def test_user_bubble_renders_upload_lines_as_chips_with_the_original_text_behind_a_disclosure():
    js = _read(CHAT_JS)
    start = js.index("function renderMessage")
    body = js[start : js.index("\nfunction ", start + 10)]
    assert "ChatAttachments.splitUploadLines" in body
    assert "_uploadChipsNode" in body
    assert "_originalTextDisclosure" in body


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
