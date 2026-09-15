"""Publication comment threads + replies — repository contract, on Postgres.

PG-only tables (A3 ratchet), same bootstrap as
``tests/db_pg/test_publications_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_publications_pg import _upgrade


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
        accept_versions_mode="off",
        comments_mode="anyone",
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
    assert thread["resolved"] is False and thread["replies"] == []
    assert comments.get_thread(thread["id"])["body"] == "is this net?"


def test_a_guest_author_is_recorded_without_a_user_id(repos):
    comments, pub = repos
    thread = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector(), body="hi", author_guest_id="pin_abc"
    )
    assert thread["author_user_id"] is None and thread["author_guest_id"] == "pin_abc"


def test_list_threads_embeds_replies_in_order(repos):
    comments, pub = repos
    t1 = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector("a"), body="first", author_user_id="u1"
    )
    t2 = comments.create_thread(
        publication_id=pub["id"], version_number=2, selector=_selector("b"), body="second", author_user_id="u1"
    )
    r1 = comments.add_reply(t1["id"], body="one", author_user_id="u1")
    r2 = comments.add_reply(t1["id"], body="two", author_guest_id="pin_abc")
    assert r1["id"].startswith("pcr_")

    threads = comments.list_threads(pub["id"])
    by_id = {t["id"]: t for t in threads}
    assert [r["body"] for r in by_id[t1["id"]]["replies"]] == ["one", "two"]
    assert by_id[t1["id"]]["replies"][1]["author_guest_id"] == "pin_abc"
    assert by_id[t2["id"]]["replies"] == []

    # The version filter narrows to one anchor version.
    assert [t["id"] for t in comments.list_threads(pub["id"], version_number=2)] == [t2["id"]]
    assert [r["id"] for r in comments.get_thread(t1["id"])["replies"]] == [r1["id"], r2["id"]]


def test_add_reply_to_a_missing_thread_raises(repos):
    comments, _pub = repos
    with pytest.raises(KeyError):
        comments.add_reply("pct_nope", body="x", author_user_id="u1")


def test_resolve_and_unresolve(repos):
    comments, pub = repos
    t = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector(), body="b", author_user_id="u1"
    )
    resolved = comments.set_resolved(t["id"], resolved=True, by="u1")
    assert resolved["resolved"] is True and resolved["resolved_by"] == "u1"
    assert resolved["resolved_at"] is not None
    reopened = comments.set_resolved(t["id"], resolved=False, by=None)
    assert reopened["resolved"] is False and reopened["resolved_at"] is None and reopened["resolved_by"] is None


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
    """Retention must never evict a version an OPEN thread still anchors to;
    a resolved thread no longer holds the version hostage."""
    comments, pub = repos
    open_t = comments.create_thread(
        publication_id=pub["id"], version_number=4, selector=_selector("a"), body="b", author_user_id="u1"
    )
    done_t = comments.create_thread(
        publication_id=pub["id"], version_number=4, selector=_selector("b"), body="b", author_user_id="u1"
    )
    comments.set_resolved(done_t["id"], resolved=True, by="u1")
    assert comments.count_threads_referencing(pub["id"], 4) == 1
    assert comments.count_threads_referencing(pub["id"], 4, open_only=False) == 2
    assert comments.count_threads_referencing(pub["id"], 5) == 0
    assert open_t["version_number"] == 4


def test_thread_bytes_counts_the_body_and_every_reply(repos):
    comments, pub = repos
    t = comments.create_thread(
        publication_id=pub["id"], version_number=1, selector=_selector(), body="abcd", author_user_id="u1"
    )
    assert comments.thread_bytes(t["id"]) == 4
    comments.add_reply(t["id"], body="xyz", author_user_id="u1")
    assert comments.thread_bytes(t["id"]) == 7
    assert comments.thread_bytes("pct_nope") == 0
