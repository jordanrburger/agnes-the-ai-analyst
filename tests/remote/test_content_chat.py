from __future__ import annotations

import json
import mimetypes
import re
from pathlib import Path

import pytest

from src.ingest.spreadsheet import LEGACY_XLS_REFUSAL
from tests.remote._chat import (
    WsChat,
    assistant_rows_for,
    content_of,
    frame_brief,
    mentions_rate_limit,
    pace,
    transcript,
    user_rows,
)
from tests.remote._client import brief, json_or_none
from tests.remote._config import VOLUME_HEAVY, VOLUME_STANDARD
from tests.remote._content_chat import (
    CHAT_CASES,
    CHAT_ONLY_CASES,
    LEGACY_XLS_TABLE_CASE,
    LIBRARY_CASES,
    REGISTRATION_FAILED,
    SIZED_BYTES,
    SIZED_FORMATS,
    SIZED_SEED,
    TABLE_CASES,
    ChatCase,
    attach,
    awaiting_vision,
    collection_by_slug,
    collection_files,
    corpus_entry,
    new_chat,
    restore_chat,
    search_hits,
    session_files,
    table_name_for,
    track_collection,
    upload,
    uploads_named,
    wait_for_ingest,
)
from tests.remote._content_collections import retry_vision_row, skip_if_vision_rate_limited, status_line
from tests.remote._corpus import corpus_path, sha256, sized_file
from tests.remote._mcp import open_session
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

CLI_PERSONA = "analyst_a"
CLI_CASES = (
    ChatCase("data", "csv", "tabular/orders_2k.csv"),
    ChatCase("document", "pdf", "documents/en/kestrel-q3-2026-quarterly-report.pdf"),
)
OVERWRITE_FIRST = "tabular/orders_2k.csv"
OVERWRITE_SECOND = "tabular/pobocky_cz.csv"
LLM_PDF = "documents/en/kestrel-q3-2026-quarterly-report.pdf"
LLM_XLSX = "documents/en/kestrel-operations-workbook.xlsx"
LLM_PDF_QUESTION = 0
LLM_XLSX_QUESTION = 1
LLM_XLSX_TOKEN = "KESTREL-1575"
ROWS_RX = r"\b{0}\b|\b{1}\b"
PARITY_ATTACH = ("attach",)
PARITY_SAVE = ("save", "publish")


def _content_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _ids(cases) -> list[str]:
    return [case.id for case in cases]


@pytest.fixture(scope="module")
def chats(seeder, analyst_a) -> dict[str, str]:
    primary = new_chat(seeder, analyst_a)
    secondary = new_chat(seeder, analyst_a)
    restore_chat(analyst_a, primary)
    return {"primary": primary, "secondary": secondary}


@pytest.fixture(scope="module")
def uploaded(seeder, analyst_a, chats, remote_config):
    cache: dict[str, dict] = {}

    def get(case: ChatCase) -> dict:
        if case.id not in cache:
            name = case.upload_name(remote_config.prefix)
            response = upload(analyst_a, chats["primary"], name, case.data, case.kind, content_type=_content_type(name))
            body = json_or_none(response) if response.status_code == 200 else None
            slug = (body or {}).get("artefact_slug")
            if slug:
                collection = collection_by_slug(analyst_a, slug)
                if collection:
                    track_collection(seeder, analyst_a, collection["id"])
            cache[case.id] = {"name": name, "status": response.status_code, "brief": brief(response), "body": body}
        return cache[case.id]

    return get


def _accepted(result: dict) -> dict:
    assert result["status"] == 200, f"the chat upload must be accepted; {result['brief']}"
    return result["body"] or {}


@pytest.mark.parametrize("case", CHAT_CASES, ids=_ids(CHAT_CASES))
def test_chat_upload_is_accepted(uploaded, case):
    body = _accepted(uploaded(case))
    assert body.get("filename") == uploaded(case)["name"], "the upload must keep its validated file name"
    assert body.get("kind") == case.kind, f"the upload must echo kind={case.kind}"
    assert body.get("size_bytes") == len(case.data), (
        f"size_bytes must equal the corpus file, got {body.get('size_bytes')} for {len(case.data)}"
    )
    assert body.get("workspace_path") == f"uploads/{uploaded(case)['name']}", "the file must land in uploads/"


@pytest.mark.parametrize("case", CHAT_CASES, ids=_ids(CHAT_CASES))
def test_chat_upload_is_listed_for_its_chat(uploaded, analyst_a, chats, case):
    _accepted(uploaded(case))
    rows = uploads_named(analyst_a, uploaded(case)["name"])
    assert len(rows) == 1, f"GET /api/chat/uploads must list the upload once, got {len(rows)}"
    assert rows[0].get("owner_chat_id") == chats["primary"], "the upload must be owned by the chat it landed in"
    assert chats["primary"] in (rows[0].get("visible_chat_ids") or []), "the upload must be visible in its own chat"


@pytest.mark.parametrize("case", CHAT_CASES, ids=_ids(CHAT_CASES))
def test_chat_upload_attaches_to_a_second_chat(uploaded, analyst_a, chats, case):
    _accepted(uploaded(case))
    rows = uploads_named(analyst_a, uploaded(case)["name"])
    assert rows, "setup: the upload must be listed before it can be attached"
    response = attach(analyst_a, rows[0]["id"], chats["secondary"])
    assert response.status_code == 200, f"attaching to another own chat must succeed; {brief(response)}"
    visible = set((json_or_none(response) or {}).get("visible_chat_ids") or [])
    assert {chats["primary"], chats["secondary"]} <= visible, "after attach both chats must see the upload"
    relisted = uploads_named(analyst_a, uploaded(case)["name"])
    assert relisted and chats["secondary"] in (relisted[0].get("visible_chat_ids") or []), (
        "GET /api/chat/uploads must reflect the attach"
    )


@pytest.mark.parametrize("case", LIBRARY_CASES, ids=_ids(LIBRARY_CASES))
def test_chat_upload_library_copy_holds_the_same_bytes(uploaded, analyst_a, case):
    body = _accepted(uploaded(case))
    slug = body.get("artefact_slug")
    assert slug, "an image or document dropped in chat must be saved as a private Library copy"
    collection = collection_by_slug(analyst_a, slug)
    assert collection, "the Library copy must appear on the owner's collections list"
    assert collection.get("name") == uploaded(case)["name"], "the Library copy must be named after the file"
    files = collection_files(analyst_a, collection["id"])
    assert len(files) == 1, f"the Library copy must hold exactly one file, got {len(files)}"
    assert files[0].get("sha256") == case.entry["sha256"], "the Library copy must store the uploaded bytes unchanged"


SEARCHABLE_CASES = tuple(c for c in LIBRARY_CASES if c.planted)


@pytest.mark.parametrize("case", SEARCHABLE_CASES, ids=_ids(SEARCHABLE_CASES))
def test_chat_upload_library_copy_is_searchable(uploaded, analyst_a, remote_config, case):
    slug = _accepted(uploaded(case)).get("artefact_slug")
    collection = collection_by_slug(analyst_a, slug) if slug else None
    assert collection, "setup: the Library copy must exist"
    row = wait_for_ingest(analyst_a, collection["id"], remote_config.poll_interval_s)
    row = retry_vision_row(analyst_a, collection["id"], row)
    skip_if_vision_rate_limited(f"the Library copy of {case.id}", row)
    if awaiting_vision(row):
        pytest.skip("no vision model configured on the instance: the image copy stays pending, nothing to search")
    assert row.get("processing_status") == "indexed", f"the Library copy must be indexed; {status_line(row)}"
    token = case.planted[0]["token"]
    assert search_hits(analyst_a, collection["id"], token), f"collection search must find the planted token {token}"


@pytest.mark.parametrize("case", CHAT_ONLY_CASES, ids=_ids(CHAT_ONLY_CASES))
def test_chat_only_format_says_whether_it_reached_the_library(uploaded, case):
    body = _accepted(uploaded(case))
    if case.kind == "data":
        pytest.skip("data uploads never get a Library copy by design; nothing to compare for this format")
    told = " ".join(str(body.get(k) or "") for k in ("hint", "delivery_warning")).lower()
    says_not_saved = "not" in told and any(w in told for w in ("library", "artifact", "saved"))
    assert body.get("artefact_slug") or says_not_saved, (
        f"N02: a chat-accepted .{case.fmt} must be saved to the Library or the response must say it was not; "
        f"artefact_slug={body.get('artefact_slug')!r}"
    )


@pytest.mark.parametrize("case", TABLE_CASES, ids=[Path(c.rel).stem for c in TABLE_CASES])
def test_register_as_table(analyst_a, chats, remote_config, case):
    name = f"{remote_config.prefix}table-{Path(case.rel).name}"
    wanted = table_name_for(remote_config.prefix, Path(case.rel).stem)
    response = upload(
        analyst_a,
        chats["primary"],
        name,
        case.data,
        "data",
        content_type=_content_type(name),
        register_as_table=True,
        table_name=wanted,
    )
    assert response.status_code == 200, f"a data upload with register_as_table must be accepted; {brief(response)}"
    body = json_or_none(response) or {}
    failed = REGISTRATION_FAILED in str(body.get("hint") or "")
    assert not failed and body.get("table_name") == wanted, (
        f"a .{case.fmt} upload must register as table {wanted!r}; table_name={body.get('table_name')!r} "
        f"registration_failed={failed}"
    )
    assert wanted in str(body.get("hint") or ""), "the hint must name the registered table"


def test_register_as_table_refuses_a_legacy_xls(analyst_a, chats, remote_config):
    case = LEGACY_XLS_TABLE_CASE
    name = f"{remote_config.prefix}table-{Path(case.rel).name}"
    response = upload(
        analyst_a,
        chats["primary"],
        name,
        case.data,
        "data",
        content_type=_content_type(name),
        register_as_table=True,
        table_name=table_name_for(remote_config.prefix, Path(case.rel).stem),
    )
    detail = (json_or_none(response) or {}).get("detail")
    assert response.status_code == 422 and detail == LEGACY_XLS_REFUSAL, (
        f"NEW-CHAT-2: register_as_table on a legacy .xls must be refused with {LEGACY_XLS_REFUSAL!r}; {brief(response)}"
    )


def test_same_name_uploads_in_two_chats_stay_apart(seeder, analyst_a, remote_config):
    name = f"{remote_config.prefix}data.csv"
    first_chat = new_chat(seeder, analyst_a)
    first = upload(analyst_a, first_chat, name, corpus_path(OVERWRITE_FIRST).read_bytes(), "data")
    assert first.status_code == 200, f"setup: the first data.csv must be accepted; {brief(first)}"
    second_chat = new_chat(seeder, analyst_a)
    second = upload(analyst_a, second_chat, name, corpus_path(OVERWRITE_SECOND).read_bytes(), "data")
    assert second.status_code == 200, f"setup: the second data.csv must be accepted; {brief(second)}"
    rows = uploads_named(analyst_a, name)
    in_first = [r for r in rows if first_chat in (r.get("visible_chat_ids") or [])]
    in_second = [r for r in rows if second_chat in (r.get("visible_chat_ids") or [])]
    assert in_first, (
        f"N03: after a same-named upload in another chat, the first chat must keep its own data.csv; "
        f"rows={len(rows)} visible_in_first=0"
    )
    assert in_second and {r["id"] for r in in_first}.isdisjoint({r["id"] for r in in_second}), (
        f"N03: two different data.csv uploads in two chats must be two uploads, not one overwritten file; "
        f"rows={len(rows)}"
    )


def _drawer_entries(client, chat_id: str) -> set[str]:
    body = session_files(client, chat_id)
    assert body.get("source") in ("host", "engine"), f"the drawer must say where it read from, got {body!r}"
    files = body.get("files") or []
    return {str(f.get("name")) for f in files} | {str(f.get("path")) for f in files}


def test_files_drawer_lists_only_this_chats_uploads(seeder, uploaded, analyst_a, chats):
    names = {uploaded(case)["name"] for case in CHAT_CASES if uploaded(case)["status"] == 200}
    assert names, "setup: at least one upload must be accepted"
    own = _drawer_entries(analyst_a, chats["primary"])
    missing = sorted(n for n in names if f"uploads/{n}" not in own)
    assert not missing, (
        "the Files drawer must list each of the chat's own uploads as uploads/<name>, "
        f"{len(missing)} of {len(names)} missing: {missing[:3]}"
    )
    unrelated = new_chat(seeder, analyst_a)
    other = _drawer_entries(analyst_a, unrelated)
    leaked = sorted(n for n in names if n in other or f"uploads/{n}" in other)
    assert not leaked, (
        f"TEAG-212: another chat's Files drawer must not list uploads it was never given, found {len(leaked)}"
    )


@pytest.mark.parametrize("fmt", SIZED_FORMATS)
@pytest.mark.parametrize("volume", [VOLUME_STANDARD, pytest.param(VOLUME_HEAVY, marks=pytest.mark.heavy)])
def test_sized_upload_near_volume_target(seeder, analyst_a, chats, remote_config, tmp_path, volume, fmt):
    nbytes = SIZED_BYTES[volume]
    path = sized_file(tmp_path, fmt, nbytes, seed=SIZED_SEED)
    data = path.read_bytes()
    name = f"{remote_config.prefix}sized-{volume}.{fmt}"
    kind = "data" if fmt == "csv" else "document"
    response = upload(
        analyst_a,
        chats["primary"],
        name,
        data,
        kind,
        content_type=_content_type(name),
        register_as_table=kind == "data",
    )
    assert response.status_code == 200, (
        f"a {len(data)}-byte .{fmt} under the 20 MB cap must be accepted; {brief(response)}"
    )
    body = json_or_none(response) or {}
    slug = body.get("artefact_slug")
    if slug:
        collection = collection_by_slug(analyst_a, slug)
        if collection:
            track_collection(seeder, analyst_a, collection["id"])
            files = collection_files(analyst_a, collection["id"])
            assert files and files[0].get("sha256") == sha256(data), "the sized Library copy must keep its bytes"
    assert body.get("size_bytes") == len(data), "size_bytes must equal the generated file"
    if kind == "data":
        assert body.get("table_name"), f"the sized csv must register as a table; hint={str(body.get('hint'))[:80]!r}"
    else:
        assert slug, "the sized pdf must be saved as a Library copy"
    assert uploads_named(analyst_a, name), "the sized upload must be listed"


@pytest.fixture
def chat_cli(tmp_path, remote_config, personas) -> AgnesCli:
    cli = AgnesCli(tmp_path, remote_config.base_url)
    cli.sign_in(personas[CLI_PERSONA].pat)
    return cli


@pytest.mark.parametrize("case", CLI_CASES, ids=_ids(CLI_CASES))
def test_cli_chat_upload_matches_rest(chat_cli, seeder, analyst_a, remote_config, case):
    chat_id = new_chat(seeder, analyst_a)
    restore_chat(analyst_a, chat_id)
    local = chat_cli.cwd / f"{remote_config.prefix}cli-{Path(case.rel).name}"
    local.write_bytes(case.data)
    args = ["chat", "upload", str(local), "--chat-id", chat_id, "--kind", case.kind, "--json"]
    table = table_name_for(remote_config.prefix, f"cli_{case.fmt}")
    if case.kind == "data":
        args += ["--as-table", table]
    result = chat_cli.run(*args)
    assert result.code == 0, f"CLI: agnes chat upload must succeed; {result.summary()}"
    try:
        body = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"CLI: agnes chat upload --json must print JSON; {result.summary()}", pytrace=False)
    slug = body.get("artefact_slug")
    if slug:
        collection = collection_by_slug(analyst_a, slug)
        if collection:
            track_collection(seeder, analyst_a, collection["id"])
    assert body.get("filename") == local.name and body.get("size_bytes") == len(case.data), (
        "CLI: the upload must keep the file name and size"
    )
    if case.kind == "data":
        assert body.get("table_name") == table, f"CLI: --as-table must register {table!r}"
    else:
        assert slug, "CLI: a document upload must be saved as a Library copy, as over REST"
    rows = uploads_named(analyst_a, local.name)
    assert rows and rows[0].get("owner_chat_id") == chat_id, "CLI: the upload must be listed for its chat over REST"


def test_n07_cli_offers_chat_upload_attach(tmp_path, remote_config):
    cli = AgnesCli(tmp_path, remote_config.base_url)
    result = cli.run("chat", "--help")
    assert result.code == 0, f"CLI: agnes chat --help must succeed; {result.summary()}"
    assert any(word in result.stdout.lower() for word in PARITY_ATTACH), (
        "N07: POST /api/chat/uploads/{id}/attach has no CLI equivalent under `agnes chat`"
    )


def test_n07_cli_offers_session_file_save_or_publish(tmp_path, remote_config):
    cli = AgnesCli(tmp_path, remote_config.base_url)
    result = cli.run("chat", "sessions", "files", "--help")
    assert result.code == 0, f"CLI: agnes chat sessions files --help must succeed; {result.summary()}"
    missing = [word for word in PARITY_SAVE if word not in result.stdout.lower()]
    assert not missing, f"N07: the Files drawer's save-artefact/publish have no CLI equivalent; missing={missing}"


def test_n07_mcp_offers_chat_attach_and_save(analyst_a):
    names = [n.lower() for n in open_session(analyst_a).tool_names()]
    has_attach = any("attach" in n and ("chat" in n or "upload" in n) for n in names)
    has_save = any(("save" in n or "publish" in n) and ("session" in n or "chat" in n) for n in names)
    assert has_attach and has_save, (
        f"N07: MCP must offer chat upload attach and session-file save; attach={has_attach} save={has_save}"
    )


def _attached_line(kind: str, name: str) -> str:
    if kind == "image":
        return f"[Attached image: uploads/{name} — open it with the Read tool before answering.]"
    return f"[Attached file: uploads/{name} — read it from your working directory before answering.]"


def _ws_turn(ws: WsChat, text: str, done_count: int, timeout_s: float) -> None:
    ws.send({"type": "user_msg", "text": text, "client_msg_id": f"rcqa-t2-{done_count}-{len(ws.frames)}"})
    ws.wait_for(lambda f: f.get("type") == "done" and ws.count("done") >= done_count, timeout_s)


@pytest.fixture(scope="module")
def llm_chat(seeder, analyst_a, remote_config):
    prefix = remote_config.prefix
    pdf_entry, xlsx_entry = corpus_entry(LLM_PDF), corpus_entry(LLM_XLSX)
    pdf_name, xlsx_name = f"{prefix}llm-{Path(LLM_PDF).name}", f"{prefix}llm-{Path(LLM_XLSX).name}"
    output_name = f"{prefix}answer.md"
    pace()
    chat_id = new_chat(seeder, analyst_a)
    pdf = upload(analyst_a, chat_id, pdf_name, corpus_path(LLM_PDF).read_bytes(), "document")
    assert pdf.status_code == 200, f"setup: the pdf upload must be accepted; {brief(pdf)}"
    slug = (json_or_none(pdf) or {}).get("artefact_slug")
    collection = collection_by_slug(analyst_a, slug) if slug else None
    if collection:
        track_collection(seeder, analyst_a, collection["id"])
    xlsx = upload(
        analyst_a,
        chat_id,
        xlsx_name,
        corpus_path(LLM_XLSX).read_bytes(),
        "data",
        content_type=_content_type(xlsx_name),
    )
    assert xlsx.status_code == 200, f"setup: the xlsx upload must be accepted; {brief(xlsx)}"
    pdf_q = pdf_entry["questions"][LLM_PDF_QUESTION]
    xlsx_q = xlsx_entry["questions"][LLM_XLSX_QUESTION]
    first = f"{pdf_q['q']} Answer in one short sentence with the figure exactly as the document writes it.\n\n" + (
        _attached_line("document", pdf_name)
    )
    second = (
        f"{xlsx_q['q']} Also: how many data rows does the first sheet have, excluding the header? "
        f"Then write a file outputs/{output_name} with exactly one line: "
        f"'{LLM_XLSX_TOKEN} refunded order: <order id>'. Reply in one short sentence.\n\n"
        + _attached_line("data", xlsx_name)
    )
    restore_chat(analyst_a, chat_id)
    with WsChat(analyst_a, remote_config, chat_id) as ws:
        ready = ws.wait_for(lambda f: f.get("type") == "ready", remote_config.stream_timeout_s)
        assert ready, "setup: the chat runner never became ready"
        _ws_turn(ws, first, 1, remote_config.stream_timeout_s)
        pace()
        _ws_turn(ws, second, 2, remote_config.stream_timeout_s)
        errors = [frame_brief(f) for f in ws.frames if f.get("type") == "error"]
        limited = any(mentions_rate_limit(f.get("message")) for f in ws.frames if f.get("type") == "error")
    rows = transcript(analyst_a, chat_id)
    users = user_rows(rows)
    answers = ["".join(content_of(r) for r in assistant_rows_for(rows, u.get("turn_id"))) for u in users[:2]]
    return {
        "chat_id": chat_id,
        "answers": answers + [""] * (2 - len(answers)),
        "errors": errors,
        "rate_limited": limited,
        "pdf_name": pdf_name,
        "pdf_sha": pdf_entry["sha256"],
        "output_name": output_name,
        "pdf_expect": pdf_q["expect"],
        "xlsx_expect": xlsx_q["expect"],
        "rows": xlsx_entry["rows"],
    }


def _llm(llm_chat) -> dict:
    if llm_chat["rate_limited"]:
        pytest.skip("the engine's per-user burst limit refused a turn (429), not valid evidence")
    return llm_chat


@pytest.mark.llm
def test_llm_answers_from_the_attached_pdf(llm_chat):
    run = _llm(llm_chat)
    assert run["pdf_expect"] in run["answers"][0], (
        f"the answer must quote the PDF's figure {run['pdf_expect']!r}; "
        f"answer_chars={len(run['answers'][0])} errors={run['errors']}"
    )


@pytest.mark.llm
def test_llm_answers_from_the_attached_xlsx(llm_chat):
    run = _llm(llm_chat)
    answer = run["answers"][1]
    assert run["xlsx_expect"] in answer, (
        f"the answer must name {run['xlsx_expect']!r} from the workbook; answer_chars={len(answer)} "
        f"errors={run['errors']}"
    )
    rows = run["rows"]
    assert re.search(ROWS_RX.format(rows, f"{rows:,}"), answer), f"the answer must report {rows} data rows"


def _listed_path(analyst_a, chat_id: str, suffix: str) -> str | None:
    files = session_files(analyst_a, chat_id).get("files") or []
    return next((str(f.get("path")) for f in files if str(f.get("path", "")).endswith(suffix)), None)


@pytest.mark.llm
def test_llm_files_drawer_downloads_the_produced_file(llm_chat, analyst_a):
    run = _llm(llm_chat)
    path = _listed_path(analyst_a, run["chat_id"], run["output_name"])
    assert path, "the Files drawer must list the file the turn wrote to outputs/"
    response = analyst_a.get(f"/api/chat/sessions/{run['chat_id']}/files/download", params={"path": path})
    assert response.status_code == 200, f"the produced file must download; {brief(response)}"
    assert run["xlsx_expect"] in response.text, "the downloaded file must carry the answer the turn wrote"
    preview = analyst_a.get(f"/api/chat/sessions/{run['chat_id']}/files/preview", params={"path": path})
    body = json_or_none(preview) or {}
    assert preview.status_code == 200 and body.get("kind") == "text", f"the preview must be text; {brief(preview)}"
    assert run["xlsx_expect"] in str(body.get("text") or ""), "the text preview must show the file's content"


@pytest.mark.llm
def test_llm_files_drawer_raw_serves_the_pdf(llm_chat, analyst_a):
    run = _llm(llm_chat)
    path = _listed_path(analyst_a, run["chat_id"], run["pdf_name"])
    if path is None:
        pytest.skip("the engine's sandbox listing does not include uploads/, so there is no pdf path to view raw")
    response = analyst_a.get(f"/api/chat/sessions/{run['chat_id']}/files/raw", params={"path": path})
    assert response.status_code == 200, f"raw must serve the pdf inline; {brief(response)}"
    assert response.headers.get("content-type", "").startswith("application/pdf"), "raw must serve application/pdf"
    assert sha256(response.content) == run["pdf_sha"], "raw must serve the uploaded pdf bytes unchanged"


@pytest.mark.llm
def test_llm_files_drawer_saves_the_produced_file_to_the_library(llm_chat, analyst_a, seeder, remote_config):
    run = _llm(llm_chat)
    path = _listed_path(analyst_a, run["chat_id"], run["output_name"])
    assert path, "setup: the Files drawer must list the produced file"
    response = analyst_a.post(f"/api/chat/sessions/{run['chat_id']}/files/save-artefact", json={"path": path})
    assert response.status_code == 200, f"save-artefact must succeed; {brief(response)}"
    slug = (json_or_none(response) or {}).get("artefact_slug")
    collection = collection_by_slug(analyst_a, slug) if slug else None
    assert collection, "the saved file must appear as a Library collection"
    track_collection(seeder, analyst_a, collection["id"])
    row = wait_for_ingest(analyst_a, collection["id"], remote_config.poll_interval_s)
    assert row.get("processing_status") == "indexed", (
        f"the saved copy must be indexed, got {row.get('processing_status')!r}"
    )
    assert search_hits(analyst_a, collection["id"], LLM_XLSX_TOKEN), "collection search must find the saved answer"
