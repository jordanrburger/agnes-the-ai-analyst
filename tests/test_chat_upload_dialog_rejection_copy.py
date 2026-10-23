from __future__ import annotations

import json

from tests.test_chat_paste_attachments_ui import _HARNESS_PREAMBLE, _module_slice, _node_run

_TABLE_FETCH = """
const tableCalls = [];
let _tableName = "Q3_sales";
let _tableStatus = 200;
let _registrationError = null;
let _hint = null;
let _artefactSlug = null;
fetch = async (url, opts) => {
  const f = opts.body.fields;
  tableCalls.push({ kind: f.kind, register: f.register_as_table || null, table: f.table_name || null, file: f.file });
  const registered = f.register_as_table === "true";
  return {
    ok: _tableStatus === 200,
    status: _tableStatus,
    json: async () => (_tableStatus === 200
      ? { workspace_path: "uploads/" + f.file, filename: f.file, upload_id: registered ? "cup_table" : "cup_plain",
          table_name: registered ? _tableName : null, hint: _hint || (registered && !_tableName ? "could not register" : "ok"),
          registration_error: registered && !_tableName ? _registrationError : null, artefact_slug: _artefactSlug }
      : { detail: "nope" }),
  };
};
const csv = { name: "Q3 sales.csv", type: "text/csv", size: 64 };
const rowsOf = () => strip.kids.filter((k) => k.className === "cloud-chat-attachment-table");
const settleAll = () => new Promise((r) => setTimeout(r, 5));
"""


def _run(body: str, preamble: str = _HARNESS_PREAMBLE) -> dict:
    return json.loads(_node_run(preamble + _module_slice() + "\n" + _TABLE_FETCH + body))


def test_only_data_files_the_server_can_register_offer_a_table():
    out = _run("""
      const { canSaveAsTable } = ChatAttachments._pure;
      const item = (name, kind) => ({ kind, file: { name }, uploadName: name, status: "ready" });
      console.log(JSON.stringify({
        csv: canSaveAsTable(item("a.csv", "data")),
        parquet: canSaveAsTable(item("a.parquet", "data")),
        xlsx: canSaveAsTable(item("a.xlsx", "data")),
        xls: canSaveAsTable(item("a.xls", "data")),
        png: canSaveAsTable(item("a.png", "image")),
        reused: canSaveAsTable({ kind: "data", file: null, uploadName: "a.csv", status: "ready" }),
        failed: canSaveAsTable({ ...item("a.csv", "data"), status: "error" }),
      }));
    """)
    assert out == {
        "csv": True,
        "parquet": True,
        "xlsx": True,
        "xls": False,
        "png": False,
        "reused": False,
        "failed": False,
    }


def test_the_default_table_name_comes_from_the_file_name():
    out = _run("""
      const { tableNameFor } = ChatAttachments._pure;
      console.log(JSON.stringify([tableNameFor("Q3 sales.csv"), tableNameFor("2026 plan.xlsx"), tableNameFor("!!.csv")]));
    """)
    assert out == ["Q3_sales", "t_2026_plan", "upload"]


def test_saving_as_a_table_sends_the_choice_and_shows_the_table():
    out = _run("""
      (async () => {
        ChatAttachments.addPicked([csv]);
        await settleAll();
        const before = rowsOf().map((r) => r.kids.length);
        await ChatAttachments.saveAsTable("att-1");
        const row = rowsOf()[0];
        const ready = ChatAttachments.readyUploads();
        console.log(JSON.stringify({ before, calls: tableCalls, saved: row.textContent, state: row.dataset.state, toasts, ready }));
      })();
    """)
    assert out["before"] == [1], "unticked, the row is just the checkbox"
    assert out["calls"][0]["register"] is None
    assert out["calls"][1] == {
        "kind": "data",
        "register": "true",
        "table": "Q3_sales",
        "file": out["calls"][0]["file"],
    }
    assert out["state"] == "saved"
    assert "Q3_sales" in out["saved"]
    assert out["toasts"] == []


def test_a_file_that_cannot_be_registered_says_so_and_stays_attached():
    out = _run("""
      (async () => {
        _tableName = null;
        _registrationError = "Row 3 has 4 columns, expected 5.";
        ChatAttachments.addPicked([csv]);
        await settleAll();
        await ChatAttachments.saveAsTable("att-1");
        const row = rowsOf()[0];
        const box = row.kids[0].kids[0];
        console.log(JSON.stringify({ toasts, checked: box.checked, chips: ChatAttachments.count() }));
      })();
    """)
    assert out["chips"] == 1
    assert out["checked"] is False
    assert len(out["toasts"]) == 1
    text, tone = out["toasts"][0]
    assert tone == "warn"
    assert "couldn't save" in text.lower() and "still attached" in text
    assert "Row 3 has 4 columns, expected 5." in text


def test_sending_with_a_ticked_but_unsaved_table_registers_it_first():
    out = _run("""
      (async () => {
        ChatAttachments.addPicked([csv]);
        const row = rowsOf()[0];
        const box = row.kids[0].kids[0];
        box.checked = true;
        box.listeners.change();
        const { ready } = await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({ calls: tableCalls.map((c) => c.register), ready: ready.map((r) => r.uploadId) }));
      })();
    """)
    assert out["calls"] == [None, "true"]
    assert out["ready"] == ["cup_table"]


def test_the_size_limit_in_the_copy_is_the_servers():
    preamble = _HARNESS_PREAMBLE.replace(
        "body: { nodeType: 1 },", 'body: { nodeType: 1, dataset: { uploadMaxMb: "35" } },'
    )
    assert preamble != _HARNESS_PREAMBLE
    out = _run(
        """
      (async () => {
        ChatAttachments.add({ name: "huge.csv", type: "text/csv", size: 36 * 1024 * 1024 });
        const small = ChatAttachments.add({ name: "ok.csv", type: "text/csv", size: 34 * 1024 * 1024 });
        console.log(JSON.stringify({ toasts, small }));
      })();
    """,
        preamble,
    )
    assert out["small"] is True
    assert [t for t, _ in out["toasts"]] == ["huge.csv is over the 35 MB attachment limit."]


def test_a_413_names_the_servers_limit():
    out = _run("""
      (async () => {
        _tableStatus = 413;
        ChatAttachments.addPicked([csv]);
        await settleAll();
        const chip = strip.kids[0];
        const reason = chip.kids.find((k) => k.className === "cloud-chat-attachment-text").kids[1];
        console.log(JSON.stringify({ shown: reason.textContent }));
      })();
    """)
    assert out["shown"] == "Too large — max 20 MB per attachment."


def test_the_servers_note_about_a_saved_file_reaches_the_reader():
    out = _run("""
      (async () => {
        _artefactSlug = "notes-pdf";
        _hint = "Added 'notes.pdf'. Agnes can read it in this conversation. Saved to your Artifacts.";
        ChatAttachments.addPicked([{ name: "notes.pdf", type: "application/pdf", size: 64 }]);
        await settleAll();
        const afterDocument = toasts.splice(0);
        _artefactSlug = null;
        _hint = "File registered as table 'Q3_sales'. Some columns could not be typed automatically, so every column was loaded as text.";
        ChatAttachments.addPicked([csv]);
        await settleAll();
        await ChatAttachments.saveAsTable("att-2");
        console.log(JSON.stringify({ afterDocument, afterTable: toasts }));
      })();
    """)
    assert out["afterDocument"] == [["Added 'notes.pdf'. Agnes can read it in this conversation. Saved to your Artifacts.", "ok"]]
    assert [tone for _, tone in out["afterTable"]] == ["warn"]
    assert "every column was loaded as text" in out["afterTable"][0][0]


def test_a_pick_past_a_full_strip_is_refused_before_any_upload():
    out = _run("""
      (async () => {
        const many = Array.from({ length: 9 }, (_, i) => ({ name: "f" + i + ".csv", type: "text/csv", size: 64 }));
        const added = ChatAttachments.addPicked(many);
        await settleAll();
        console.log(JSON.stringify({ added, uploads: tableCalls.length, chips: ChatAttachments.count(), said: toasts.map((t) => t[0]) }));
      })();
    """)
    assert out["added"] == out["chips"] == out["uploads"]
    assert out["added"] < 9
    assert any("attachments per message" in t for t in out["said"])
