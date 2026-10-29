from __future__ import annotations

import gzip
import json
from urllib.parse import quote

import pytest

from tests._wait import wait_until
from tests.remote._admin import feature_flags
from tests.remote._client import brief, json_or_none
from tests.remote._corpus import corpus_path, entries, sha256
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

SESSION_PERSONA = "analyst_b"
PUSH_PERSONA = "analyst_a"
UPLOAD_PATH = "/api/upload/sessions"
LOCAL_MD_PATH = "/api/upload/local-md"
LIST_LIMIT = 200
SESSIONS = [e for e in entries("agnes") if e.get("kind") == "session"]
LOCAL_MD = next(e for e in entries("agnes") if e.get("kind") == "local_md")
PLAIN = SESSIONS[:2]
GZIPPED = SESSIONS[2]
GZ_SUFFIX = ".gz"
PROCESSED_FIELDS = ("tool_calls", "tool_errors", "mcp_calls", "subagent_dispatches", "primary_model")
SESSION_ANALYSIS_FLAG = "session_analysis"
URI_COMPONENT_SAFE = "!*'()"


def _ids(items) -> list[str]:
    return [e["filename"].removesuffix(".jsonl") for e in items]


def _stored(prefix: str, entry: dict) -> str:
    return f"{prefix}{entry['filename']}"


def _data(entry: dict) -> bytes:
    return corpus_path(entry["path"]).read_bytes()


@pytest.fixture(scope="module")
def uploader(seeder, personas):
    return seeder.client(SESSION_PERSONA)


@pytest.fixture(scope="module")
def uploader_id(personas) -> str:
    return personas[SESSION_PERSONA].user_id


@pytest.fixture(scope="module")
def uploaded_sessions(uploader, remote_config) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for entry in PLAIN:
        name = _stored(remote_config.prefix, entry)
        response = uploader.post(UPLOAD_PATH, files={"file": (name, _data(entry), "application/x-ndjson")})
        results[entry["filename"]] = {"name": name, "status": response.status_code, "brief": brief(response)}
        results[entry["filename"]]["body"] = json_or_none(response) or {}
    name = _stored(remote_config.prefix, GZIPPED)
    response = uploader.post(
        UPLOAD_PATH, files={"file": (name + GZ_SUFFIX, gzip.compress(_data(GZIPPED), mtime=0), "application/gzip")}
    )
    results[GZIPPED["filename"]] = {
        "name": name,
        "status": response.status_code,
        "brief": brief(response),
        "body": json_or_none(response) or {},
    }
    return results


def _admin_rows(admin, user_id: str) -> list[dict]:
    response = admin.get(f"/api/admin/users/{user_id}/sessions", params={"limit": LIST_LIMIT})
    assert response.status_code == 200, f"the admin session list must answer 200; {brief(response)}"
    return [r for r in (json_or_none(response) or {}).get("rows") or [] if isinstance(r, dict)]


def _basenames(rows: list[dict]) -> list[str]:
    return [str(r.get("session_file") or "").rsplit("/", 1)[-1] for r in rows]


def _row_for(rows: list[dict], name: str) -> dict:
    return next((r for r in rows if str(r.get("session_file") or "").rsplit("/", 1)[-1] == name), {})


def _processed_row(admin, user_id: str, name: str, remote_config) -> dict:
    def processed() -> dict | None:
        row = _row_for(_admin_rows(admin, user_id), name)
        return row if row.get("processed") else None

    return wait_until(processed, timeout=remote_config.upload_poll_s, interval=remote_config.poll_interval_s)


def _download(admin, user_id: str, name: str):
    return admin.get(f"/api/admin/users/{user_id}/sessions/{name}/download")


def _uri_component(value: str) -> str:
    return quote(value, safe=URI_COMPONENT_SAFE)


def _page_download_href(user_id: str, session_file: str) -> str:
    folder, slash, name = session_file.rpartition("/")
    if not slash:
        return f"/api/admin/users/{_uri_component(user_id)}/sessions/{_uri_component(session_file)}/download"
    return f"/api/admin/sessions/{_uri_component(folder)}/{_uri_component(name)}/download"


@pytest.mark.parametrize("entry", SESSIONS, ids=_ids(SESSIONS))
def test_session_upload_is_accepted(uploaded_sessions, entry):
    result = uploaded_sessions[entry["filename"]]
    assert result["status"] == 200, f"the transcript upload must be accepted; {result['brief']}"
    body = result["body"]
    assert body.get("filename") == result["name"], "the stored name must be the uploaded name without .gz"
    assert body.get("size") == entry["bytes"], f"size must be the decompressed byte count {entry['bytes']}"


@pytest.mark.parametrize("entry", SESSIONS, ids=_ids(SESSIONS))
def test_admin_lists_and_downloads_the_session(uploaded_sessions, admin, uploader_id, entry):
    result = uploaded_sessions[entry["filename"]]
    assert result["status"] == 200, f"setup: the transcript upload must be accepted; {result['brief']}"
    names = _basenames(_admin_rows(admin, uploader_id))
    assert names.count(result["name"]) == 1, (
        f"the admin list must show the upload once, got {names.count(result['name'])}"
    )
    response = _download(admin, uploader_id, result["name"])
    assert response.status_code == 200, f"the admin download must answer 200; {brief(response)}"
    assert sha256(response.content) == entry["sha256"], "the downloaded transcript must equal the uploaded bytes"


@pytest.mark.parametrize("entry", SESSIONS, ids=_ids(SESSIONS))
def test_admin_sees_the_processed_summary(uploaded_sessions, admin, uploader_id, remote_config, entry):
    result = uploaded_sessions[entry["filename"]]
    assert result["status"] == 200, f"setup: the transcript upload must be accepted; {result['brief']}"
    row = _processed_row(admin, uploader_id, result["name"], remote_config)
    assert row.get("session_id") == entry["session_id"], "the summary must carry the transcript's sessionId"
    expect = entry["expect"]
    got = {k: row.get(k) for k in PROCESSED_FIELDS}
    want = {k: expect[k] for k in PROCESSED_FIELDS}
    assert got == want, f"the processed summary must match the transcript; got={got} want={want}"


def test_listed_session_file_downloads_as_listed(uploaded_sessions, admin, uploader_id, remote_config):
    entry = PLAIN[0]
    result = uploaded_sessions[entry["filename"]]
    assert result["status"] == 200, f"setup: the transcript upload must be accepted; {result['brief']}"
    row = _processed_row(admin, uploader_id, result["name"], remote_config)
    response = admin.get(_page_download_href(uploader_id, str(row["session_file"])))
    assert response.status_code == 200, (
        f"the session_file the admin list returns must download through the link the user page builds from it; "
        f"processed={row.get('processed')} {brief(response)}"
    )
    assert sha256(response.content) == entry["sha256"], "the download must equal the uploaded transcript"


def test_reupload_with_the_same_name_replaces(uploader, admin, uploader_id, remote_config):
    name = f"{remote_config.prefix}replace.jsonl"
    first, second = _data(SESSIONS[0]), _data(SESSIONS[1])
    for data in (first, second):
        response = uploader.post(UPLOAD_PATH, files={"file": (name, data, "application/x-ndjson")})
        assert response.status_code == 200, f"each upload under the same name must be accepted; {brief(response)}"
    names = _basenames(_admin_rows(admin, uploader_id))
    assert names.count(name) == 1, f"a same-name re-upload must replace, not add; listed {names.count(name)} times"
    response = _download(admin, uploader_id, name)
    assert response.status_code == 200, f"the replaced transcript must download; {brief(response)}"
    assert sha256(response.content) == SESSIONS[1]["sha256"], "the download must be the second upload's bytes"


def test_local_md_upload_is_accepted(uploader, personas):
    content = corpus_path(LOCAL_MD["path"]).read_text(encoding="utf-8")
    response = uploader.post(LOCAL_MD_PATH, json={"content": content})
    assert response.status_code == 200, f"CLAUDE.local.md upload must be accepted; {brief(response)}"
    body = json_or_none(response) or {}
    assert body.get("size") == len(content), "the server must report the full CLAUDE.local.md length"
    assert str(body.get("user") or "").lower() == personas[SESSION_PERSONA].email, "the upload must be the caller's"


def test_session_analysis_facets(admin, uploaded_sessions):
    flag = feature_flags(admin).get(SESSION_ANALYSIS_FLAG) or {}
    if not flag.get("effective"):
        pytest.skip("session_analysis.enabled is off on the instance; no facets are extracted")
    response = admin.get("/api/admin/sessions/facets", params={"since_minutes": 60})
    assert response.status_code == 200, f"session facets must answer 200; {brief(response)}"


def test_cli_push_uploads_a_transcript_and_local_md(tmp_path, remote_config, personas, admin):
    persona = personas[PUSH_PERSONA]
    cli = AgnesCli(tmp_path, remote_config.base_url)
    workspace = cli.cwd / "ws"
    init = cli.run(
        "init",
        "--server-url",
        remote_config.base_url,
        "--token-file",
        str(cli.token_file(persona.pat)),
        "--workspace",
        str(workspace),
        "--no-shortcut",
        "--skip-materialize",
        "--no-trust-marketplace-host",
    )
    assert init.code == 0, f"CLI: init must succeed; {init.summary()}"
    from cli.lib.session_paths import encode_workspace

    entry = SESSIONS[0]
    name = f"{remote_config.prefix}push-{entry['filename']}"
    folder = cli.home / ".claude" / "projects" / encode_workspace(workspace.resolve())
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(_data(entry))
    (workspace / ".claude").mkdir(parents=True, exist_ok=True)
    (workspace / ".claude" / "CLAUDE.local.md").write_bytes(corpus_path(LOCAL_MD["path"]).read_bytes())
    push = cli.run("push", "--json", cwd=workspace)
    assert push.code == 0, f"CLI: push must succeed; {push.summary()}"
    try:
        body = json.loads(push.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"CLI: push --json must print JSON; {push.summary()}", pytrace=False)
    assert body.get("sessions") == 1 and not body.get("errors"), (
        f"CLI: push must upload exactly the one transcript; sessions={body.get('sessions')} "
        f"errors={len(body.get('errors') or [])}"
    )
    assert body.get("local_md") is True, "CLI: push must upload the workspace CLAUDE.local.md"
    names = _basenames(_admin_rows(admin, persona.user_id))
    assert name in names, "the pushed transcript must reach the admin session list"
    response = _download(admin, persona.user_id, name)
    assert response.status_code == 200, f"the pushed transcript must download; {brief(response)}"
    assert sha256(response.content) == entry["sha256"], "the pushed transcript must arrive byte for byte"
