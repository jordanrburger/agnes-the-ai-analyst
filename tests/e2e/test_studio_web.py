"""Browser E2E for the Studio suggestions review page.

Deterministic: the suggestion is seeded through the real submit endpoint and
approved through the real moderation endpoint, so the assertion never depends
on the LLM. Runs against the docker-compose stack with
LOCAL_DEV_MODE (auto-admin) + fake-agent mode. Records a video to
tests/e2e/_videos/.

Gated (see conftest + docker-compose.e2e.yml):
    AGNES_E2E=1            # boot the stack
    AGNES_E2E_DEV_MODE=1   # bypass auth, seed admin dev user
    AGNES_E2E_FAKE_AGENT=1 # deterministic runner (no Anthropic)
    ANTHROPIC_API_KEY=...  # any non-empty value (compose requires it)
Plus Playwright + Chromium (pip install -e '.[dev]'; playwright install chromium).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

try:
    from playwright.sync_api import Error as _PwErr
    from playwright.sync_api import sync_playwright as _spw

    _PW = True
except ImportError:  # pragma: no cover
    _spw = None  # type: ignore[assignment]
    _PwErr = Exception  # type: ignore[assignment,misc]
    _PW = False

_VIDEO_DIR = Path(__file__).parent / "_videos"


@pytest.fixture
def video_ctx(docker_e2e_agnes):
    if not _PW:
        pytest.skip("playwright not installed — pip install -e '.[dev]'")
    if not os.environ.get("AGNES_E2E"):
        pytest.skip("E2E disabled — set AGNES_E2E=1")
    if not os.environ.get("AGNES_E2E_DEV_MODE"):
        pytest.skip("studio E2E needs admin — set AGNES_E2E_DEV_MODE=1")
    _VIDEO_DIR.mkdir(exist_ok=True)
    pw = _spw().start()
    try:
        browser = pw.chromium.launch()
    except _PwErr as exc:
        pw.stop()
        pytest.skip(f"chromium not installed — playwright install chromium ({exc})")
    yield browser, docker_e2e_agnes
    browser.close()
    pw.stop()


def test_admin_review_approves_a_suggestion(video_ctx):
    """Seed a suggestion via the API, then approve it from the moderation UI."""
    browser, base = video_ctx
    ctx = browser.new_context(
        record_video_dir=str(_VIDEO_DIR),
        record_video_size={"width": 1280, "height": 800},
        viewport={"width": 1280, "height": 800},
    )
    page = ctx.new_page()
    try:
        studio_on = page.request.post(
            f"{base}/api/admin/server-config",
            data=json.dumps({"sections": {"studio": {"enabled": True}}}),
            headers={"Content-Type": "application/json"},
        )
        assert studio_on.ok, studio_on.status
        seed = page.request.post(
            f"{base}/api/studio/suggestions",
            data=json.dumps({"domain": "data-package", "payload": {"name": "Reviewed", "slug": "reviewed"}}),
            headers={"Content-Type": "application/json"},
        )
        assert seed.ok, seed.status
        sid = seed.json()["id"]

        page.goto(f"{base}/admin/studio/suggestions", wait_until="domcontentloaded")
        row = page.get_by_role("row").filter(has_text="reviewed")
        row.get_by_role("button", name="Approve").click(timeout=15_000)
        row.get_by_role("button", name="Approve").wait_for(state="detached", timeout=15_000)

        resp = page.request.get(f"{base}/api/admin/authoring-suggestions?status=approved")
        assert resp.ok
        assert any(s["id"] == sid for s in resp.json())
    finally:
        ctx.close()
