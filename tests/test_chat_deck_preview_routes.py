"""The deck preview routes: manifest + slide images, owner-only, cache-keyed."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import chat_session_files as m
from src import deck_preview
from tests.test_chat_session_files import (  # noqa: F401 — fixtures
    CHAT_ID,
    OTHER_USER,
    _make_app,
    _pptx_bytes,
    client,
    data_dir,
    session_dir,
)
from tests.test_deck_preview import _fake_to_pdf


@pytest.fixture(autouse=True)
def _sync_render(monkeypatch, data_dir: Path):
    """Render inline so a test sees 'ready' on the second call without timing."""
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setattr(deck_preview, "convert_office_to_pdf", _fake_to_pdf(2))

    def schedule(key: str, data: bytes, name: str) -> None:
        m._remember_deck_result(key, deck_preview.render_deck(data, name))

    monkeypatch.setattr(m, "_schedule_deck_render", schedule)


def _deck(client: TestClient, path: str, **extra):
    return client.get(f"/api/chat/sessions/{CHAT_ID}/files/deck", params={"path": path, **extra})


def test_first_call_starts_the_render_then_reports_ready(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "q3.pptx").write_bytes(_pptx_bytes(("Q3", ["Revenue"])))

    first = _deck(client, "outputs/q3.pptx").json()
    assert first["status"] in {"rendering", "ready"}
    body = _deck(client, "outputs/q3.pptx", key=first["key"]).json()

    assert body["status"] == "ready"
    assert body["name"] == "q3.pptx"
    assert [s["index"] for s in body["slides"]] == [1, 2]
    url = body["slides"][0]["image_url"]
    assert url.startswith(f"/api/chat/sessions/{CHAT_ID}/files/deck/slide?")
    img = client.get(url)
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff"


def test_non_pptx_is_415(client: TestClient, session_dir: Path) -> None:
    (session_dir / "notes.txt").write_text("hi")
    assert _deck(client, "notes.txt").status_code == 415


def test_missing_file_is_404(client: TestClient, session_dir: Path) -> None:
    assert _deck(client, "outputs/none.pptx").status_code == 404


def test_slide_refuses_a_key_the_caller_never_resolved(client: TestClient, session_dir: Path) -> None:
    other = deck_preview.render_deck(b"someone else's deck", "x.pptx")
    r = client.get(
        f"/api/chat/sessions/{CHAT_ID}/files/deck/slide",
        params={"path": "outputs/q3.pptx", "key": other.key, "n": 1},
    )
    assert r.status_code == 404


def test_slide_rejects_a_malformed_key(client: TestClient, session_dir: Path) -> None:
    r = client.get(
        f"/api/chat/sessions/{CHAT_ID}/files/deck/slide",
        params={"path": "outputs/q3.pptx", "key": "../../etc", "n": 1},
    )
    assert r.status_code == 422


def test_a_rewritten_deck_gets_a_new_key(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    target = session_dir / "outputs" / "q3.pptx"
    target.write_bytes(_pptx_bytes(("v1", [])))
    k1 = _deck(client, "outputs/q3.pptx").json()["key"]
    target.write_bytes(_pptx_bytes(("v2", [])))
    k2 = _deck(client, "outputs/q3.pptx").json()["key"]
    assert k1 != k2


def test_too_large_is_reported_not_rendered(client: TestClient, session_dir: Path, monkeypatch) -> None:
    async def too_big(*a, **k):
        raise m._TooLargeToPreview()

    monkeypatch.setattr(m, "_preview_bytes", too_big)
    body = _deck(client, "outputs/big.pptx").json()
    assert body["status"] == "too_large"
    assert body["slides"] == []


def test_a_damaged_deck_offers_neither_retry_nor_text(client: TestClient, session_dir: Path, monkeypatch) -> None:
    """A file LibreOffice refuses is a property of the file: asking again, or
    reading its text with the same file, cannot help — the pane offers Download."""
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "bad.pptx").write_bytes(_pptx_bytes(("bad", [])))

    def refuse(src, name):
        raise m.deck_preview.ConversionError(name, "refused", error_class="libreoffice_no_output")

    monkeypatch.setattr(deck_preview, "convert_office_to_pdf", refuse)
    first = _deck(client, "outputs/bad.pptx").json()
    body = _deck(client, "outputs/bad.pptx", key=first["key"]).json()
    assert body["status"] == "failed"
    assert "damaged" in body["reason"]
    assert body["can_retry"] is False
    assert body["text_preview"] is False


def test_a_failure_after_the_pdf_still_offers_the_slide_text(
    client: TestClient, session_dir: Path, monkeypatch
) -> None:
    """Only rasterising failed: the .pptx is readable, so the text preview is offered."""
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "odd.pptx").write_bytes(_pptx_bytes(("odd", [])))

    def broken_raster(pdf_path, out_dir):
        raise RuntimeError("pdfium could not render page 3")

    monkeypatch.setattr(deck_preview, "_pdf_to_pngs", broken_raster)
    first = _deck(client, "outputs/odd.pptx").json()
    body = _deck(client, "outputs/odd.pptx", key=first["key"]).json()
    assert body["status"] == "failed"
    assert body["text_preview"] is True
    assert body["can_retry"] is False


def test_a_host_failure_can_be_retried(client: TestClient, session_dir: Path, monkeypatch) -> None:
    """A timeout is not cached, but it is remembered for a minute so polls stop.
    `retry` forgets it, so "Try again" renders the deck at once."""
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "slow.pptx").write_bytes(_pptx_bytes(("slow", [])))
    real = deck_preview.convert_office_to_pdf

    def time_out(src, name):
        raise m.deck_preview.ConversionError(name, "timed out", error_class="timeout")

    monkeypatch.setattr(deck_preview, "convert_office_to_pdf", time_out)
    first = _deck(client, "outputs/slow.pptx").json()
    body = _deck(client, "outputs/slow.pptx", key=first["key"]).json()
    assert body["status"] == "failed"
    assert body["can_retry"] is True
    assert body["text_preview"] is True

    monkeypatch.setattr(deck_preview, "convert_office_to_pdf", real)
    # Without retry the remembered failure answers; with it the deck renders.
    assert _deck(client, "outputs/slow.pptx").json()["status"] == "failed"
    again = _deck(client, "outputs/slow.pptx", retry="true").json()
    assert again["status"] in {"rendering", "ready"}
    assert _deck(client, "outputs/slow.pptx", key=again["key"]).json()["status"] == "ready"


def test_foreign_session_404(data_dir: Path, session_dir: Path) -> None:
    app = _make_app(data_dir=data_dir, sessions={CHAT_ID: OTHER_USER["email"]})
    client = TestClient(app)
    assert _deck(client, "outputs/q3.pptx").status_code == 404
    assert (
        client.get(
            f"/api/chat/sessions/{CHAT_ID}/files/deck/slide",
            params={"path": "outputs/q3.pptx", "key": "a" * 64, "n": 1},
        ).status_code
        == 404
    )


def test_a_deleted_deck_stops_serving_its_slides(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    target = session_dir / "outputs" / "q3.pptx"
    target.write_bytes(_pptx_bytes(("Q3", [])))
    first = _deck(client, "outputs/q3.pptx").json()
    url = _deck(client, "outputs/q3.pptx", key=first["key"]).json()["slides"][0]["image_url"]
    assert client.get(url).status_code == 200

    target.unlink()
    assert _deck(client, "outputs/q3.pptx", key=first["key"]).status_code == 404
    assert client.get(url).status_code == 404


def test_a_slide_pruned_before_the_read_is_404(client: TestClient, session_dir: Path, monkeypatch) -> None:
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "q3.pptx").write_bytes(_pptx_bytes(("Q3", [])))
    first = _deck(client, "outputs/q3.pptx").json()
    url = _deck(client, "outputs/q3.pptx", key=first["key"]).json()["slides"][0]["image_url"]
    monkeypatch.setattr(deck_preview, "slide_path", lambda key, n: session_dir / "pruned.png")
    assert client.get(url).status_code == 404


def test_an_unpublished_failure_expires(client: TestClient, session_dir: Path, monkeypatch) -> None:
    key = "c" * 64
    m._remember_deck_result(key, deck_preview.DeckRender(key=key, status="failed", error_class="missing_dependency"))
    assert m._recent_deck_result(key) is not None
    monkeypatch.setattr(m, "_DECK_RECENT_TTL_S", -1.0)
    assert m._recent_deck_result(key) is None
    assert key not in m._DECK_RECENT


def test_a_resaved_harvested_file_is_listed_once_as_its_newest_copy(monkeypatch) -> None:
    """The listing and the saved-copy lookup must name the same row: the lookup
    serves the newest copy, so the listing shows only that one."""
    from app.api import chat_session_files as mod

    rows = [
        {"filename": "deck.pptx", "size_bytes": 10, "created_at": "2026-09-01T00:00:00", "id": 1},
        {"filename": "notes.md", "size_bytes": 3, "created_at": "2026-09-01T00:00:01", "id": 2},
        {"filename": "deck.pptx", "size_bytes": 20, "created_at": "2026-09-02T00:00:00", "id": 3},
    ]
    monkeypatch.setattr(mod, "_harvested_rows", lambda _chat_id: rows)
    entries = mod._harvested_entries("c1")
    # The re-saved deck is listed where its newest copy was saved: last.
    assert [e["path"] for e in entries] == ["outputs/notes.md", "outputs/deck.pptx"]
    assert entries[1]["size_bytes"] == 20
    assert mod._harvested_row_for_path("c1", "outputs/deck.pptx")["id"] == 3


def test_the_listing_cap_drops_the_oldest_harvested_files(monkeypatch) -> None:
    """A re-saved file moves to the end of the save order; the cap must not
    then cut it off — it drops the oldest harvested files instead."""
    from app.api import chat_session_files as mod

    monkeypatch.setattr(mod, "_MAX_LIST_FILES", 3)
    live = mod.SessionFilesResponse(files=[], truncated=False, source="host", supported=True)
    harvested = [
        {"path": f"outputs/{n}", "name": n, "size_bytes": 1, "modified_at": None}
        for n in ("a.md", "b.md", "c.md", "deck.pptx")
    ]
    merged = mod._merge_harvested(live, harvested)
    assert [f.path for f in merged.files] == ["outputs/b.md", "outputs/c.md", "outputs/deck.pptx"]
    assert merged.truncated is True
