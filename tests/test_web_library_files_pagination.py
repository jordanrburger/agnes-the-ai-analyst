"""The /library/{slug} page API: Files pagination and order, and the Facts
section's clamping of an out-of-range page.

Covers:
  - identity trap: a page slice landing on exactly one row must not make a
    multi-file collection read as a single-file artifact
  - default Files order is newest-first
  - an out-of-range `facts_page` clamps to the last real page instead of
    answering an empty numbered page — exercised with a stubbed facts repo
    so this file needs no Postgres backend.
"""

from __future__ import annotations

from src.db import get_system_db
from src.repositories import corpus_files_repo, file_corpora_repo


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _new_corpus(slug: str) -> str:
    return file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="admin1")


def _seed_file(corpus_id: str, filename: str, *, status: str = "pending", path: str | None = None) -> str:
    fid = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename=filename,
        sha256="sha_" + filename,
        file_type="csv",
        size_bytes=10,
        storage_path=None,
        path=path,
    )
    if status != "pending":
        corpus_files_repo().set_status(fid, status=status)
    return fid


# ---------------------------------------------------------------------------
# Identity trap — the whole point of Part 1
# ---------------------------------------------------------------------------


def test_page_2_of_26_files_still_renders_as_collection(seeded_app):
    """26 files, page size 25: page 2 holds exactly ONE row. The page must
    still read as a 26-file collection, never silently promote into looking
    like a single-file artifact — `_n`/`_single` must come from the true
    total, never from the page slice."""
    corpus_id = _new_corpus("big-collection")
    for i in range(26):
        _seed_file(corpus_id, f"file-{i:02d}.csv", status="indexed")

    r = seeded_app["client"].get(
        "/api/library/collections/big-collection", params={"files_page": 2}, headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["single_file"] is None
    assert page["files_total_all"] == 26
    assert len(page["files"]) == 1
    assert (page["files_page"], page["files_total_pages"]) == (2, 2)


# ---------------------------------------------------------------------------
# Band 1 search (`q`) + status filter
# ---------------------------------------------------------------------------


def test_default_files_order_is_newest_first(seeded_app):
    corpus_id = _new_corpus("order-corpus")
    older = _seed_file(corpus_id, "older.csv")
    _seed_file(corpus_id, "newer.csv")
    conn = get_system_db()
    try:
        conn.execute("UPDATE corpus_files SET created_at = created_at - INTERVAL 1 HOUR WHERE id = ?", [older])
    finally:
        conn.close()

    r = seeded_app["client"].get("/api/library/collections/order-corpus", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    assert [f["filename"] for f in r.json()["files"]] == ["newer.csv", "older.csv"]


class _FakeFactsRepo:
    """Enough of `graph_repo()`'s surface for the facts endpoint:
    a fixed `total` and empty per-page rows (the pager math and the query
    string it builds don't depend on row content)."""

    def __init__(self, total: int):
        self.total = total
        self.calls: list[tuple[int, int]] = []

    def collection_graph_summary(self, user, corpus_id, *, limit, offset):
        self.calls.append((limit, offset))
        return {"total": self.total, "facts": [], "type_counts": {}}


def test_facts_page_999_clamps_to_the_last_real_page(seeded_app, monkeypatch):
    """`?facts_page=999` used to render an empty list under the heading
    "Page 999 of 3", with no link back to a real page."""
    fake = _FakeFactsRepo(total=45)  # 3 pages at page_size 20
    monkeypatch.setattr("app.web.router._facts_repo_if_available", lambda: fake)

    corpus_id = _new_corpus("facts-clamp-corpus")
    _seed_file(corpus_id, "a.csv")

    r = seeded_app["client"].get(
        "/api/library/collections/facts-clamp-corpus/facts",
        params={"facts_page": 999},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 200, r.text
    section = r.json()["section"]
    assert (section["page"], section["total_pages"]) == (3, 3)
    # Clamped BEFORE the (only) real fetch that matters: the route re-queries
    # once it learns page 999 is out of range, landing on the real last page.
    assert fake.calls[-1] == (20, 40)
