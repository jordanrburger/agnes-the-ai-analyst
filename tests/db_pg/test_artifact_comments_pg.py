"""Artifact comment threads + replies — repository contract, on Postgres.

PG-only tables (A3 ratchet), same bootstrap as
``tests/db_pg/test_artifacts_pg.py``. Two kinds share the table since
migration ``0130``: a passage comment (``selector`` set) and a document
comment (``selector`` NULL); both carry a status.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1','a@example.com',now()) ON CONFLICT DO NOTHING"
            )
        )

    from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    pubs = PublicationsPgRepository(pg_engine)
    pub = pubs.create(
        owner_user_id="u1",
        title="Q3",
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
    )
    return PublicationCommentsPgRepository(pg_engine), pub


def _selector(exact: str = "the number") -> dict:
    return {"exact": exact, "prefix": "we grew ", "suffix": " last quarter"}


def test_create_thread_keeps_the_selector_and_anchor_version(repos):
    comments, pub = repos
    thread = comments.create_thread(
        publication_id=pub["id"], version_number=3, selector=_selector(), body="is this net?", author_user_id="u1"
    )
    assert thread["id"].startswith("pct_")
    assert thread["selector"] == _selector() and thread["version_number"] == 3
    assert thread["kind"] == "passage" and thread["status"] == "open" and thread["replies"] == []
    assert comments.get_thread(thread["id"])["body"] == "is this net?"


def test_a_document_comment_has_no_selector_and_a_title(repos):
    comments, pub = repos
    thread = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=None, body="# Notes", title="Round 1", author_user_id="u1"
    )
    stored = comments.get_thread(thread["id"])
    assert stored["kind"] == "document" and stored["selector"] is None and stored["title"] == "Round 1"


def test_list_threads_embeds_replies_and_filters(repos):
    comments, pub = repos
    t1 = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector("a"), body="first", author_user_id="u1"
    )
    t2 = comments.create_thread(
        publication_id=pub["id"], version_number=2, selector=None, body="second", author_user_id="u2"
    )
    r1 = comments.add_reply(t1["id"], body="one", author_user_id="u1")
    r2 = comments.add_reply(t1["id"], body="two", author_user_id="u2")
    assert r1["id"].startswith("pcr_")

    threads = comments.list_threads(pub["id"])
    by_id = {t["id"]: t for t in threads}
    assert [r["body"] for r in by_id[t1["id"]]["replies"]] == ["one", "two"]
    assert by_id[t2["id"]]["replies"] == []

    assert [t["id"] for t in comments.list_threads(pub["id"], version_number=2)] == [t2["id"]]
    assert [t["id"] for t in comments.list_threads(pub["id"], kind="document")] == [t2["id"]]
    assert [t["id"] for t in comments.list_threads(pub["id"], kind="passage")] == [t1["id"]]
    assert [t["id"] for t in comments.list_threads(pub["id"], author_user_id="u2")] == [t2["id"]]
    assert [r["id"] for r in comments.get_thread(t1["id"])["replies"]] == [r1["id"], r2["id"]]


def test_add_reply_to_a_missing_thread_raises(repos):
    comments, _pub = repos
    with pytest.raises(KeyError):
        comments.add_reply("pct_nope", body="x", author_user_id="u1")


def test_set_status_addressed_dismissed_and_reopen(repos):
    comments, pub = repos
    t = comments.create_thread(publication_id=pub["id"], version_number=1, selector=None, body="b", author_user_id="u1")
    addressed = comments.set_status(t["id"], status="addressed", addressed_in_version=2, by="u1")
    assert addressed["status"] == "addressed" and addressed["addressed_in_version"] == 2
    assert addressed["status_by"] == "u1" and addressed["status_at"] is not None
    reopened = comments.set_status(t["id"], status="open", addressed_in_version=9, status_note="x", by="u1")
    assert reopened["status"] == "open" and reopened["addressed_in_version"] is None
    assert reopened["status_note"] is None and reopened["status_by"] is None and reopened["status_at"] is None
    dismissed = comments.set_status(t["id"], status="dismissed", status_note="later", by="u1")
    assert dismissed["status"] == "dismissed" and dismissed["status_note"] == "later"
    # A compare-and-set that no longer holds changes nothing.
    assert comments.set_status(t["id"], status="dismissed", expected_status="open") is None
    with pytest.raises(ValueError):
        comments.set_status(t["id"], status="resolved")
    assert comments.counts(pub["id"]) == {"open": 0, "addressed": 0, "dismissed": 1}
    assert comments.counts(pub["id"], author_user_id="nobody") == {"open": 0, "addressed": 0, "dismissed": 0}


def test_the_table_refuses_an_addressed_thread_without_its_version(repos, pg_engine):
    comments, pub = repos
    t = comments.create_thread(publication_id=pub["id"], version_number=1, selector=None, body="b", author_user_id="u1")
    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE publication_comment_threads SET status = 'addressed' WHERE id = :id"), {"id": t["id"]}
        )


def test_delete_thread_takes_its_replies_with_it(repos):
    comments, pub = repos
    t = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector(), body="b", author_user_id="u1"
    )
    comments.add_reply(t["id"], body="r", author_user_id="u1")
    assert comments.delete_thread(t["id"]) is True
    assert comments.get_thread(t["id"]) is None
    assert comments.delete_thread(t["id"]) is False


def test_count_threads_referencing_is_what_blocks_retention(repos):
    """Retention must never evict a version an OPEN passage comment quotes;
    a decided thread, or a document comment, does not hold it hostage."""
    comments, pub = repos
    open_t = comments.create_thread(
        publication_id=pub["id"], version_number=4, selector=_selector("a"), body="b", author_user_id="u1"
    )
    done_t = comments.create_thread(
        publication_id=pub["id"], version_number=4, selector=_selector("b"), body="b", author_user_id="u1"
    )
    comments.create_thread(publication_id=pub["id"], version_number=4, selector=None, body="doc", author_user_id="u1")
    comments.set_status(done_t["id"], status="dismissed", by="u1")
    assert comments.count_threads_referencing(pub["id"], 4) == 1
    assert comments.count_threads_referencing(pub["id"], 4, open_only=False) == 2
    assert comments.count_threads_referencing(pub["id"], 5) == 0
    assert open_t["version_number"] == 4


def test_thread_bytes_counts_a_passage_body_and_every_reply(repos):
    comments, pub = repos
    t = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector(), body="abcd", author_user_id="u1"
    )
    assert comments.thread_bytes(t["id"]) == 4
    comments.add_reply(t["id"], body="xyz", author_user_id="u1")
    assert comments.thread_bytes(t["id"]) == 7
    assert comments.thread_bytes("pct_nope") == 0
    # A document comment's own (large) body has its own bound.
    doc = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=None, body="x" * 1000, author_user_id="u1"
    )
    assert comments.thread_bytes(doc["id"]) == 0
