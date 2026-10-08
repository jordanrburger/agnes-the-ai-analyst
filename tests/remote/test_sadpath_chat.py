from __future__ import annotations

import pytest

from tests.remote import _corpus_broken as broken
from tests.remote._chat import WsChat, assistant_rows_for, content_of, mentions_rate_limit, pace, transcript, user_rows
from tests.remote._client import brief, json_or_none
from tests.remote._content_chat import new_chat, restore_chat, upload
from tests.remote._corpus import corpus_path, entries, sha256

pytestmark = pytest.mark.remote

SESSION_PERSONA = "analyst_b"
SESSION_UPLOAD_PATH = "/api/upload/sessions"
SESSION_ENTRY = next(e for e in entries("agnes") if e.get("kind") == "session")
REFUSAL_STATUSES = (400, 413, 422)
COLLISION_WORDS = ("replac", "already", "overwr", "exists", "collid", "conflict")
BUDGET_FILES = 8
BUDGET_FILE_BYTES = 100 * 1024
BUDGET_SEED = 9015


def _split_lines(data: bytes) -> tuple[bytes, bytes]:
    lines = data.splitlines(keepends=True)
    half = max(1, len(lines) // 2)
    return b"".join(lines[:half]), b"".join(lines[half:])


@pytest.mark.sadpath
def test_sp_sess_006_multi_member_gzip_keeps_every_member_or_is_refused(seeder, personas, admin, remote_config):
    uploader = seeder.client(SESSION_PERSONA)
    user_id = personas[SESSION_PERSONA].user_id
    first, second = _split_lines(corpus_path(SESSION_ENTRY["path"]).read_bytes())
    assert first and second, "setup: the corpus session must split into two non-empty JSONL parts"
    name = f"{remote_config.prefix}multi-member-{SESSION_ENTRY['filename']}"
    wire = broken.multi_member_gzip([first, second])
    response = uploader.post(SESSION_UPLOAD_PATH, files={"file": (name + ".gz", wire, "application/gzip")})
    assert response.status_code < 500, f"SP-SESS-006: a multi-member gzip must not answer 5xx; {brief(response)}"
    if response.status_code in REFUSAL_STATUSES:
        detail = str((json_or_none(response) or {}).get("detail") or "")
        assert detail, f"SP-SESS-006: a refused multi-member gzip must say why; {brief(response)}"
        return
    assert response.status_code == 200, (
        f"SP-SESS-006: the upload must be stored (200) or refused (4xx); {brief(response)}"
    )
    body = json_or_none(response) or {}
    whole = first + second
    assert body.get("size") == len(whole), (
        f"SP-SESS-006: size must count every gzip member ({len(whole)} bytes), got {body.get('size')}; "
        "a 200 that keeps only the first member is silent data loss"
    )
    download = admin.get(f"/api/admin/users/{user_id}/sessions/{body.get('filename') or name}/download")
    assert download.status_code == 200, f"SP-SESS-006: the stored transcript must download; {brief(download)}"
    assert sha256(download.content) == sha256(whole), (
        f"SP-SESS-006: the stored transcript must hold both gzip members ({len(whole)} bytes), "
        f"got {len(download.content)} bytes"
    )


@pytest.mark.sadpath
def test_sp_chat_047_table_name_collision_across_chats_is_not_silent(seeder, analyst_a, remote_config):
    variant_a, variant_b = broken.table_name_collision_pair(token=f"{remote_config.run_id}-047")
    chat_a = new_chat(seeder, analyst_a)
    chat_b = new_chat(seeder, analyst_a)
    first = upload(
        analyst_a,
        chat_a,
        f"{remote_config.prefix}{variant_a.name}",
        variant_a.data,
        "data",
        content_type="text/csv",
        register_as_table=True,
    )
    assert first.status_code == 200, f"setup: chat A's {variant_a.name} must register; {brief(first)}"
    first_body = json_or_none(first) or {}
    assert first_body.get("table_name"), f"setup: chat A's upload must name a table; {brief(first)}"
    second = upload(
        analyst_a,
        chat_b,
        f"{remote_config.prefix}{variant_b.name}",
        variant_b.data,
        "data",
        content_type="text/csv",
        register_as_table=True,
    )
    assert second.status_code < 500, f"SP-CHAT-047: the second registration must not answer 5xx; {brief(second)}"
    if second.status_code == 409:
        return
    assert second.status_code == 200, f"SP-CHAT-047: the second upload must be accepted or refused; {brief(second)}"
    second_body = json_or_none(second) or {}
    said = f"{second_body.get('hint') or ''} {second_body.get('delivery_warning') or ''}".lower()
    distinct = second_body.get("table_name") != first_body.get("table_name")
    warned = any(word in said for word in COLLISION_WORDS)
    assert distinct or warned, (
        f"SP-CHAT-047: {variant_b.name} in chat B registered as {second_body.get('table_name')!r}, the same table "
        f"as {variant_a.name} in chat A, with no warning; chat A would now silently query chat B's rows"
    )


def _budget_turn(seeder, analyst_a, remote_config) -> dict:
    files = broken.attachment_set(BUDGET_FILES, BUDGET_FILE_BYTES, seed=BUDGET_SEED)
    pace()
    chat_id = new_chat(seeder, analyst_a)
    named = []
    for name, data, token in files:
        upload_name = f"{remote_config.prefix}{name}"
        response = upload(analyst_a, chat_id, upload_name, data, "data", content_type="text/plain")
        assert response.status_code == 200, f"setup: attachment {upload_name} must be accepted; {brief(response)}"
        named.append((upload_name, token))
    listing = "\n".join(
        f"[Attached file: uploads/{n} — read it from your working directory before answering.]" for n, _ in named
    )
    question = (
        f"Each of the {len(named)} attached files starts with a reference code in the form ATTACH-<n>-<nn>. "
        "List every code, one per line, next to its file name. If you cannot read a file, name it and say so.\n\n"
        + listing
    )
    restore_chat(analyst_a, chat_id)
    with WsChat(analyst_a, remote_config, chat_id) as ws:
        ready = ws.wait_for(lambda f: f.get("type") == "runner_ready", remote_config.stream_timeout_s)
        assert ready, "setup: the chat runner never became ready"
        ws.send({"type": "user_msg", "text": question, "client_msg_id": f"rcqa-sp015-{len(ws.frames)}"})
        ws.wait_for(lambda f: f.get("type") == "done", remote_config.stream_timeout_s)
        limited = any(mentions_rate_limit(f.get("message")) for f in ws.frames if f.get("type") == "error")
    rows = transcript(analyst_a, chat_id)
    users = user_rows(rows)
    answer = "".join(content_of(r) for r in assistant_rows_for(rows, users[0].get("turn_id"))) if users else ""
    return {"answer": answer, "named": named, "rate_limited": limited}


@pytest.mark.sadpath
@pytest.mark.llm
def test_sp_chat_015_attachments_over_the_turn_budget_are_not_a_silent_partial_answer(seeder, analyst_a, remote_config):
    run = _budget_turn(seeder, analyst_a, remote_config)
    if run["rate_limited"]:
        pytest.skip("the engine's per-user burst limit refused the turn (429), not valid evidence")
    answer = run["answer"]
    missing = [(name, token) for name, token in run["named"] if token not in answer]
    unannounced = [name for name, _ in missing if name not in answer]
    assert not unannounced, (
        f"SP-CHAT-015: {len(missing)} of {len(run['named'])} attachments ({BUDGET_FILE_BYTES} bytes each) are "
        f"missing from the answer and it does not name them: {unannounced}; answer_chars={len(answer)}"
    )
