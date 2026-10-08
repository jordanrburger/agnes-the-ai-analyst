"""Browser E2E: a non-admin reader reindexes one SharePoint folder from the
Library (Folder Reindex, #3622), against a real SharePoint tenant.

Every assertion is on the DOM and on the API the page talks to; screenshots
(and an optional video) are a by-product for a human reviewer. Browser console
errors, uncaught page errors and unexpected failed requests fail the test.

HOW TO RUN
----------
Gated by ``AGNES_E2E_UI=1``; without it the module skips. It starts nothing:
point it at a server that is already up, with ``LOCAL_DEV_MODE=1`` and
``LOCAL_DEV_USER_EMAIL`` set to a user who is NOT an admin but can read the
collection, Postgres app state, ``sharepoint.enabled`` and a worker that
serves the ``extraction`` lane (``AGNES_WORKER_LANES=heavy,light,extraction``).

``AGNES_E2E_UI_URL``               the Agnes base URL (default ``http://127.0.0.1:8019``)
``AGNES_E2E_UI_COLLECTION_SLUG``   a collection fed by a SharePoint Scope
``AGNES_E2E_SP_FOLDER``            a drive-relative folder the collection already shows
``AGNES_E2E_SP_TENANT_ID``         the test tenant; a token for any other tenant fails the test
``AGNES_E2E_SP_CLIENT_ID``         an app registration that may write to that drive
``AGNES_E2E_SP_CERT_PATH``         its certificate (PEM), and
``AGNES_E2E_SP_KEY_PATH``          its private key (PEM); paths, never values on argv
``AGNES_E2E_SP_DRIVE_ID``          the drive the folder lives in
``AGNES_E2E_UI_BIG_FOLDER``        optional: a folder of the same collection with more than
                                   5,000 indexed files, to assert the confirmation step
``AGNES_E2E_UI_FORBIDDEN_SLUG`` /
``AGNES_E2E_UI_FORBIDDEN_ID``      optional: a collection the reader cannot read
``AGNES_E2E_UI_SHOTS``             directory for screenshots (default: pytest tmp dir)
``AGNES_E2E_UI_VIDEO``             optional: directory to record a video of the run into

To prove the reindex does not depend on the connection's own crawl, leave a
connection run hung (``running``, no progress) before the test and check
afterwards that it is still ``running`` and that the connection's crawl state
was not written; the test cannot do it itself as a non-admin.

    AGNES_E2E_UI=1 pytest tests/e2e/ui/test_library_folder_reindex_ui.py -v -p no:randomly
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("AGNES_E2E_UI"), reason="browser E2E of the Library folder reindex — set AGNES_E2E_UI=1"
)

BASE = os.environ.get("AGNES_E2E_UI_URL", "http://127.0.0.1:8019").rstrip("/")
SLUG = os.environ.get("AGNES_E2E_UI_COLLECTION_SLUG", "")
FOLDER = os.environ.get("AGNES_E2E_SP_FOLDER", "").strip("/")
GRAPH = "https://graph.microsoft.com/v1.0"
RUN = uuid.uuid4().hex[:8]
NEW_NAME = f"teag319-e2e-{RUN}.txt"
DOOMED_NAME = f"teag319-e2e-{RUN}-doomed.txt"
SENTENCE_WORD = f"zephyrine{RUN}"
REINDEX_WAIT_MS = 120_000
_IGNORED_CONSOLE = (re.compile(r"ERR_CERT_AUTHORITY_INVALID"), re.compile(r"ERR_TUNNEL_CONNECTION_FAILED"))


def _http(method: str, path: str, body: Any = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
            return resp.status, (json.loads(payload) if payload else None)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            return exc.code, json.loads(payload or b"null")
        except json.JSONDecodeError:
            return exc.code, payload.decode("utf-8", "replace")


class SharePoint:
    def __init__(self) -> None:
        from connectors.sharepoint import graph_client

        tenant = os.environ["AGNES_E2E_SP_TENANT_ID"]
        pem = (
            Path(os.environ["AGNES_E2E_SP_CERT_PATH"]).read_text()
            + Path(os.environ["AGNES_E2E_SP_KEY_PATH"]).read_text()
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.token = pool.submit(
                asyncio.run, graph_client.get_app_token(tenant, os.environ["AGNES_E2E_SP_CLIENT_ID"], pem)
            ).result()
        claims = json.loads(base64.urlsafe_b64decode(self.token.split(".")[1] + "==="))
        assert claims.get("tid") == tenant, "the uploader's token is not for the configured test tenant"
        self.drive = os.environ["AGNES_E2E_SP_DRIVE_ID"]

    def _call(self, method: str, path: str, data: bytes | None = None) -> int:
        req = urllib.request.Request(
            f"{GRAPH}/drives/{self.drive}/root:/{urllib.parse.quote(path)}{':/content' if data is not None else ''}",
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {self.token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def upload(self, path: str, text: str) -> None:
        assert self._call("PUT", path, text.encode()) in (200, 201)

    def delete(self, path: str) -> None:
        assert self._call("DELETE", path) in (204, 404)

    def _json(self, method: str, url: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")

    def item(self, path: str) -> dict:
        return self._json("GET", f"{GRAPH}/drives/{self.drive}/root:/{urllib.parse.quote(path)}")

    def create_folder(self, parent: str, name: str) -> dict:
        parent_id = self.item(parent)["id"]
        return self._json(
            "POST",
            f"{GRAPH}/drives/{self.drive}/items/{parent_id}/children",
            {"name": name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
        )

    def sharing_link(self, path: str) -> str:
        item_id = self.item(path)["id"]
        created = self._json(
            "POST", f"{GRAPH}/drives/{self.drive}/items/{item_id}/createLink", {"type": "view", "scope": "organization"}
        )
        return created["link"]["webUrl"]


class Browser:
    def __init__(self, shots: Path, video: Path | None) -> None:
        from playwright.sync_api import sync_playwright

        self.shots = shots
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(args=["--no-sandbox"])
        options: dict[str, Any] = {"viewport": {"width": 1400, "height": 1000}}
        if video is not None:
            options.update(record_video_dir=str(video), record_video_size={"width": 1400, "height": 1000})
        self.ctx = self.browser.new_context(**options)
        self.page = self.ctx.new_page()
        self.problems: list[str] = []
        self.expected_http: list[tuple[int, str]] = []
        self.page.on("console", self._on_console)
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.on("response", self._on_response)

    def _on_console(self, msg) -> None:
        if msg.type != "error" or any(p.search(msg.text) for p in _IGNORED_CONSOLE):
            return
        if "Failed to load resource" in msg.text and "status of 4" in msg.text:
            return
        self.problems.append(f"console: {msg.text}")

    def _on_response(self, resp) -> None:
        if resp.status < 400 or not resp.url.startswith(BASE):
            return
        for i, (status, frag) in enumerate(self.expected_http):
            if resp.status == status and frag in resp.url:
                del self.expected_http[i]
                return
        self.problems.append(f"http {resp.status} {resp.request.method} {resp.url}")

    def shot(self, name: str) -> None:
        self.page.wait_for_timeout(800)
        self.page.screenshot(path=str(self.shots / f"{name}.png"), full_page=False)

    def take_problems(self) -> list[str]:
        out, self.problems = self.problems, []
        return out

    def close(self) -> None:
        self.ctx.close()
        self.browser.close()
        self._pw.stop()


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    if not (SLUG and FOLDER):
        pytest.skip("set AGNES_E2E_UI_COLLECTION_SLUG and AGNES_E2E_SP_FOLDER")
    status, _ = _http("GET", "/api/version")
    if status != 200:
        pytest.skip(f"no Agnes server at {BASE}")
    shots = Path(os.environ.get("AGNES_E2E_UI_SHOTS") or tmp_path_factory.mktemp("folder-reindex-shots"))
    shots.mkdir(parents=True, exist_ok=True)
    video = Path(os.environ["AGNES_E2E_UI_VIDEO"]) if os.environ.get("AGNES_E2E_UI_VIDEO") else None
    browser = Browser(shots, video)
    yield browser
    browser.close()


NEW_FOLDER = f"{FOLDER}/teag319-e2e-{RUN}-new-folder"
LINKED_NAME = f"teag319-e2e-{RUN}-linked.txt"


@pytest.fixture(scope="module")
def sharepoint():
    sp = SharePoint()
    yield sp
    sp.delete(f"{FOLDER}/{NEW_NAME}")
    sp.delete(f"{FOLDER}/{DOOMED_NAME}")
    sp.delete(NEW_FOLDER)


def _folder_page(ui: Browser, folder: str = FOLDER) -> None:
    ui.page.goto(f"{BASE}/library/{SLUG}?q={urllib.parse.quote(folder)}#files-section")
    ui.page.wait_for_load_state("load")


def _status_text(ui: Browser) -> str:
    return ui.page.locator("#folder-reindex-status").inner_text().strip()


def _as_of(ui: Browser) -> datetime | None:
    stamp = ui.page.locator("[data-folder-reindex-as-of]")
    value = stamp.get_attribute("datetime") if stamp.count() else None
    return datetime.fromisoformat(value) if value else None


def _reindex_and_reload(ui: Browser, shot: str) -> dict:
    button = ui.page.locator("#folder-reindex-btn")
    with ui.page.expect_navigation(wait_until="load", timeout=REINDEX_WAIT_MS):
        with ui.page.expect_response(
            lambda r: r.url.endswith("/folder-reindex") and r.request.method == "POST"
        ) as posted:
            button.click()
        assert posted.value.status == 202
        job_path = f"{urllib.parse.urlsplit(posted.value.url).path}/{posted.value.json()['job_id']}"
        assert button.is_disabled()
        assert _status_text(ui) in ("Queued", "Indexing…")
        ui.shot(shot)
    status, job = _http("GET", job_path)
    assert status == 200 and job["state"] == "done", job
    return job


def _file_row(ui: Browser, name: str):
    stem = re.escape(name.rsplit(".", 1)[0])
    return ui.page.locator(".files").get_by_text(re.compile(rf"^{stem}\.\w+$"))


def test_the_caller_is_not_an_admin():
    status, me = _http("GET", "/api/me")
    assert status == 200 and me["is_admin"] is False, "run as a non-admin reader, or this proves nothing about RBAC"


def test_a_reader_reindexes_a_folder_and_sees_new_files_and_a_new_date(ui, sharepoint):
    sharepoint.upload(f"{FOLDER}/{NEW_NAME}", f"The escrow word for this run is {SENTENCE_WORD}.")
    sharepoint.upload(f"{FOLDER}/{DOOMED_NAME}", "This file is deleted again by the test.")
    _folder_page(ui)
    button = ui.page.locator("#folder-reindex-btn")
    assert button.is_visible() and button.is_enabled()
    assert button.inner_text().strip() == f"Reindex folder “{FOLDER}”"
    status = _status_text(ui)
    assert status.startswith("Files up to date as of") or status == "Never synced"
    before = _as_of(ui)
    assert _file_row(ui, NEW_NAME).count() == 0
    assert ui.page.locator("#folder-reindex-confirm").count() == 0
    ui.shot("1-stale")
    clicked_at = datetime.now().astimezone()

    job = _reindex_and_reload(ui, "2-working")

    assert job["counts"]["files_failed"] == 0
    assert _file_row(ui, NEW_NAME).count() > 0
    after = _as_of(ui)
    assert after is not None and (before is None or after > before)
    assert after >= clicked_at - timedelta(seconds=5)
    ui.shot("3-fresh")
    assert ui.take_problems() == []


def test_the_new_file_is_found_by_its_content(ui):
    ui.page.goto(f"{BASE}/library/{SLUG}?q={SENTENCE_WORD}")
    ui.page.locator("#content-search").get_by_text(re.compile(rf"teag319-e2e-{RUN}\.")).first.wait_for(timeout=30_000)
    ui.shot("4-content-search")
    assert ui.take_problems() == []


def test_a_file_deleted_in_sharepoint_disappears_with_the_next_reindex(ui, sharepoint):
    sharepoint.delete(f"{FOLDER}/{DOOMED_NAME}")
    _folder_page(ui)
    assert _file_row(ui, DOOMED_NAME).count() > 0

    job = _reindex_and_reload(ui, "5a-working-again")

    assert job["counts"]["files_removed"] >= 1
    assert _file_row(ui, DOOMED_NAME).count() == 0
    assert _file_row(ui, NEW_NAME).count() > 0
    ui.shot("5b-deleted")
    assert ui.take_problems() == []


@pytest.mark.parametrize("kind", ["copy-link", "address-bar"])
def test_a_pasted_link_to_a_brand_new_folder_reindexes_it(ui, sharepoint, kind):
    if kind == "copy-link":
        sharepoint.create_folder(FOLDER, NEW_FOLDER.rsplit("/", 1)[-1])
        sharepoint.upload(f"{NEW_FOLDER}/{LINKED_NAME}", "A file in a folder nobody indexed yet.")
        link = sharepoint.sharing_link(NEW_FOLDER)
    else:
        sharepoint.upload(f"{NEW_FOLDER}/second-{LINKED_NAME}", "A second file, found through the address-bar URL.")
        link = sharepoint.item(NEW_FOLDER)["webUrl"]
    ui.page.goto(f"{BASE}/library/{SLUG}?q={urllib.parse.quote(link, safe='')}")
    ui.page.wait_for_load_state("load")
    button = ui.page.locator("#folder-reindex-btn")
    assert button.inner_text().strip() == f"Reindex folder “{NEW_FOLDER}”"
    assert ui.page.locator("#folder-reindex").get_attribute("data-link") == link
    ui.shot(f"7-{kind}-pasted")

    job = _reindex_and_reload(ui, f"7-{kind}-working")

    assert job["path"] == NEW_FOLDER
    assert _file_row(ui, LINKED_NAME).count() > 0
    ui.shot(f"7-{kind}-fresh")
    assert ui.take_problems() == []


def test_a_link_outside_the_collection_is_refused_on_the_page(ui):
    ui.page.goto(f"{BASE}/library/{SLUG}?q={urllib.parse.quote('https://example.com/not-sharepoint', safe='')}")
    assert ui.page.locator("#folder-reindex-btn").count() == 0
    assert ui.page.get_by_text("This SharePoint link is not a folder of this collection").count() == 1
    assert ui.take_problems() == []


def test_a_big_folder_asks_to_confirm_on_the_click(ui):
    big = os.environ.get("AGNES_E2E_UI_BIG_FOLDER", "").strip("/")
    if not big:
        pytest.skip("set AGNES_E2E_UI_BIG_FOLDER to a folder with more than 5,000 indexed files")
    _folder_page(ui, big)
    confirm = ui.page.locator("#folder-reindex-confirm")
    button = ui.page.locator("#folder-reindex-btn")
    assert not confirm.is_visible()
    posts: list[str] = []
    ui.page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)

    button.click()
    assert confirm.is_visible()
    assert re.search(r"This folder has about [\d,]+ files\. Reindexing it may take", confirm.inner_text())
    assert button.is_disabled()
    ui.shot("6-size-confirm")
    ui.page.locator("#folder-reindex-cancel-btn").click()
    assert not confirm.is_visible() and button.is_enabled()
    assert posts == []

    button.click()
    with ui.page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/folder-reindex")):
        ui.page.locator("#folder-reindex-confirm-btn").click()
    assert not confirm.is_visible()
    assert ui.take_problems() == []


def test_a_folder_the_collection_does_not_show_is_the_uniform_404():
    collection_id = os.environ.get("AGNES_E2E_UI_COLLECTION_ID")
    if not collection_id:
        pytest.skip("set AGNES_E2E_UI_COLLECTION_ID")
    status, body = _http(
        "POST", f"/api/collections/{collection_id}/folder-reindex", {"path": f"{FOLDER}/no-such-{RUN}"}
    )
    assert (status, body) == (404, {"error": "folder_not_reindexable"})


def test_a_collection_the_reader_cannot_read_offers_nothing(ui):
    slug, collection_id = os.environ.get("AGNES_E2E_UI_FORBIDDEN_SLUG"), os.environ.get("AGNES_E2E_UI_FORBIDDEN_ID")
    if not (slug and collection_id):
        pytest.skip("set AGNES_E2E_UI_FORBIDDEN_SLUG and AGNES_E2E_UI_FORBIDDEN_ID")
    status, _ = _http("POST", f"/api/collections/{collection_id}/folder-reindex", {"path": FOLDER})
    assert status in (403, 404)
    ui.expected_http.append((403, f"/library/{slug}"))
    ui.expected_http.append((404, f"/library/{slug}"))
    ui.page.goto(f"{BASE}/library/{slug}?q={urllib.parse.quote(FOLDER)}")
    assert ui.page.locator("#folder-reindex-btn").count() == 0
    ui.expected_http.clear()
    ui.take_problems()
