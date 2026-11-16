"""Personal artifact tags + the artifacts list query — repository contract, on Postgres.

PG-side by necessity: ``artifact_user_tags`` and every ``artifacts*``
table are Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"). The DuckDB side's contract is that resolving the repo raises
the typed ``RequiresPostgresBackend`` — pinned at the bottom of this file.

Two repositories meet here because the list page is where they meet:
``ArtifactUserTagsPgRepository`` writes the private labels, and
``ArtifactsPgRepository.list_view`` reads them back (the ``my_tags``
column, the ``tag`` filter and the ``q`` search over tags) in the same single
query as the views, readership counts and owner names.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _reserve, _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email, name in (
            ("u1", "alice@example.com", "Alice Author"),
            ("u2", "bob@example.com", "Bob Builder"),
            ("u3", "carol@example.com", "Carol"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, created_at) VALUES (:id, :email, :name, now()) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"id": uid, "email": email, "name": name},
            )
        for gid, name in (("g1", "Analysts"), ("g2", "Finance")):
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, created_at) VALUES (:id, :name, now()) ON CONFLICT DO NOTHING"
                ),
                {"id": gid, "name": name},
            )

    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository
    from src.repositories.artifact_user_tags_pg import ArtifactUserTagsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return (
        ArtifactsPgRepository(pg_engine),
        ArtifactUserTagsPgRepository(pg_engine),
        ArtifactReadsPgRepository(pg_engine),
    )


def _grant(engine, pub_id: str, group_id: str, *, scope: str | None = None, rid: str | None = None) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, scope) "
                "VALUES (:id, :gid, 'artifact', :rid, :scope)"
            ),
            {"id": rid or f"rg-{pub_id}-{group_id}", "gid": group_id, "rid": pub_id, "scope": scope},
        )


def _ids(result) -> set[str]:
    rows, _total = result
    return {r["id"] for r in rows}


# ---------------------------------------------------------------------------
# normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "   ", "x" * 41, "a\x00b", 7, None])
def test_normalize_refuses_bad_tags(bad):
    from src.repositories.artifact_user_tags_pg import InvalidTag, normalize_tag

    with pytest.raises(InvalidTag):
        normalize_tag(bad)


# ---------------------------------------------------------------------------
# the tags repository
# ---------------------------------------------------------------------------


def test_replace_add_remove(repos):
    pubs, tags, _reads = repos
    pub = _mk(pubs)

    assert tags.update_tags("u1", pub["id"], replace=["Board", "q3", "board"]) == ["board", "q3"]
    assert tags.update_tags("u1", pub["id"], add=["Finance"], remove=["q3"]) == ["board", "finance"]
    assert tags.tags_on("u1", pub["id"]) == ["board", "finance"]
    assert tags.update_tags("u1", pub["id"], replace=[]) == []
    assert tags.tags_on("u1", pub["id"]) == []


def test_tags_are_private_per_user(repos):
    pubs, tags, _reads = repos
    pub = _mk(pubs)
    tags.update_tags("u1", pub["id"], replace=["mine"])
    tags.update_tags("u2", pub["id"], replace=["theirs"])

    assert tags.tags_on("u1", pub["id"]) == ["mine"]
    assert tags.tags_on("u2", pub["id"]) == ["theirs"]
    assert tags.list_tags("u1") == [{"tag": "mine", "count": 1}]


def test_cap_of_twenty_per_artifact_writes_nothing_when_exceeded(repos):
    from src.repositories.artifact_user_tags_pg import InvalidTag

    pubs, tags, _reads = repos
    pub = _mk(pubs)
    tags.update_tags("u1", pub["id"], replace=[f"t{i}" for i in range(20)])

    with pytest.raises(InvalidTag):
        tags.update_tags("u1", pub["id"], add=["one-too-many"])
    assert len(tags.tags_on("u1", pub["id"])) == 20


def test_concurrent_first_updates_cannot_both_pass_the_cap(repos, pg_engine):
    """Two untagged-artifact updates adding 15 distinct tags each: the empty
    ``FOR UPDATE`` read locks nothing, so without a lock on a key that always
    exists both see zero tags and the artifact ends with 30. Each run is held
    after its read until the other has read too; with the lock in place the
    second cannot read while the first holds it, so the wait times out, the
    first commits, and the second sees 15 tags and is refused."""
    import contextlib
    import threading

    from src.repositories.artifact_user_tags_pg import ArtifactUserTagsPgRepository, InvalidTag

    pubs, _tags, _reads = repos
    pub = _mk(pubs)
    barrier = threading.Barrier(2, timeout=2)

    class _Conn:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, statement, *args, **kwargs):
            result = self._inner.execute(statement, *args, **kwargs)
            if "SELECT tag FROM artifact_user_tags" in str(statement):
                rows = result.all()
                with contextlib.suppress(threading.BrokenBarrierError):
                    barrier.wait()
                return type("R", (), {"all": lambda self_: rows})()
            return result

    class _Engine:
        @contextlib.contextmanager
        def begin(self):
            with pg_engine.begin() as conn:
                yield _Conn(conn)

    repo = ArtifactUserTagsPgRepository(pg_engine)
    repo._engine = _Engine()  # type: ignore[assignment]
    outcomes: list[str] = []

    def _run(prefix: str) -> None:
        try:
            repo.update_tags("u1", pub["id"], add=[f"{prefix}{i}" for i in range(15)])
            outcomes.append("ok")
        except InvalidTag:
            outcomes.append("refused")

    threads = [threading.Thread(target=_run, args=(p,)) for p in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(outcomes) == ["ok", "refused"]
    assert len(ArtifactUserTagsPgRepository(pg_engine).tags_on("u1", pub["id"])) == 15


def test_list_tags_counts_artifacts_and_tags_for_batches(repos):
    pubs, tags, _reads = repos
    a, b = _mk(pubs, title="A"), _mk(pubs, title="B")
    tags.update_tags("u1", a["id"], replace=["board", "q3"])
    tags.update_tags("u1", b["id"], replace=["board"])

    assert tags.list_tags("u1") == [{"tag": "board", "count": 2}, {"tag": "q3", "count": 1}]
    assert tags.tags_for("u1", [a["id"], b["id"]]) == {a["id"]: ["board", "q3"], b["id"]: ["board"]}
    assert tags.tags_for("u1", []) == {}


def test_purging_an_artifact_drops_its_tags(repos):
    pubs, tags, _reads = repos
    pub = _mk(pubs)
    tags.update_tags("u1", pub["id"], replace=["gone"])
    pubs.delete(pub["id"])

    assert tags.list_tags("u1") == []


# ---------------------------------------------------------------------------
# the list query
# ---------------------------------------------------------------------------


def test_views_split_mine_from_shared(repos, pg_engine):
    pubs, _tags, _reads = repos
    mine = _mk(pubs, owner_user_id="u1", title="Mine")
    via_group = _mk(pubs, owner_user_id="u2", title="Via group")
    via_level = _mk(pubs, owner_user_id="u2", title="Via manage level")
    instance_wide = _mk(pubs, owner_user_id="u3", title="Instance wide", instance_audience="everyone")
    everyone_grant = _mk(pubs, owner_user_id="u3", title="Everyone-scoped grant")
    hidden = _mk(pubs, owner_user_id="u2", title="Hidden")
    _grant(pg_engine, via_group["id"], "g1")
    pubs.set_grant(via_level["id"], "g2", "manage")
    _grant(pg_engine, everyone_grant["id"], "g2", scope="everyone")

    groups = ["g1", "g2"]
    assert _ids(pubs.list_view("u1", group_ids=groups, view="mine", include_everyone=True)) == {mine["id"]}
    shared = {via_group["id"], via_level["id"], instance_wide["id"], everyone_grant["id"]}
    assert _ids(pubs.list_view("u1", group_ids=groups, view="shared", include_everyone=True)) == shared
    assert _ids(pubs.list_view("u1", group_ids=groups, view="all", include_everyone=True)) == shared | {mine["id"]}
    assert hidden["id"] in _ids(pubs.list_view("u1", group_ids=groups, view="instance", include_everyone=True))


def test_restricted_principal_sees_only_its_intersection_and_its_own_creations(repos, pg_engine):
    # Review #4: an agent / co-session credential listing "u1's" artifacts
    # must not see everything u1 owns or can read — only the artifacts in its
    # live intersection, plus what that very agent published for u1.
    pubs, _tags, _reads = repos
    owned_private = _mk(pubs, owner_user_id="u1", title="u1 private")
    by_agent = _mk(pubs, owner_user_id="u1", title="agent-made", created_by_agent_id="agent-1")
    by_other_agent = _mk(pubs, owner_user_id="u1", title="other agent", created_by_agent_id="agent-2")
    granted = _mk(pubs, owner_user_id="u2", title="granted")
    instance_wide = _mk(pubs, owner_user_id="u3", title="everyone", instance_audience="everyone")
    _grant(pg_engine, granted["id"], "g1")

    everything = _ids(pubs.list_view("u1", group_ids=["g1"], view="all", include_everyone=True))
    assert {owned_private["id"], by_agent["id"], granted["id"], instance_wide["id"]} <= everything

    agent_view = _ids(
        pubs.list_view(
            "u1",
            group_ids=["g1"],
            view="all",
            principal_ids=[granted["id"]],
            principal_agent_id="agent-1",
            include_everyone=True,
        )
    )
    assert agent_view == {granted["id"], by_agent["id"]}
    assert by_other_agent["id"] not in agent_view

    empty = pubs.list_view(
        "u1", group_ids=["g1"], view="all", principal_ids=[], principal_agent_id=None, include_everyone=True
    )
    assert empty == ([], 0)


def test_restricted_principal_cannot_probe_the_humans_private_tags(repos, pg_engine):
    # Round-3 review #1: the route redacts `my_tags` for an agent / co-session,
    # so personal tags must not take part in filtering, search or the total
    # either — otherwise `tag=` / `q=` probing reveals a label by its count.
    pubs, tags, _reads = repos
    target = _mk(pubs, owner_user_id="u2", title="Readable", instance_audience="everyone")
    tags.update_tags("u1", target["id"], replace=["secret-merger-target-orion"])
    narrowed = {"principal_ids": [target["id"]], "principal_agent_id": "agent-1"}

    # The person still filters and searches by their own labels.
    assert _ids(pubs.list_view("u1", group_ids=[], tag="secret-merger-target-orion", include_everyone=True)) == {
        target["id"]
    }
    assert _ids(pubs.list_view("u1", group_ids=[], q="merger-target-ori", include_everyone=True)) == {target["id"]}

    # The principal can read the row, yet no personal-tag probe matches it.
    assert _ids(pubs.list_view("u1", group_ids=[], **narrowed, include_everyone=True)) == {target["id"]}
    assert pubs.list_view("u1", group_ids=[], tag="secret-merger-target-orion", **narrowed, include_everyone=True) == (
        [],
        0,
    )
    assert pubs.list_view("u1", group_ids=[], tag="wrong-guess", **narrowed, include_everyone=True) == ([], 0)
    assert pubs.list_view("u1", group_ids=[], q="merger-target-ori", **narrowed, include_everyone=True) == ([], 0)
    # Title search still works for the principal, and the row carries no tags.
    rows, total = pubs.list_view("u1", group_ids=[], q="readable", **narrowed, include_everyone=True)
    assert total == 1 and rows[0]["my_tags"] == []


def test_via_group_ids_name_each_route_in(repos, pg_engine):
    pubs, _tags, _reads = repos
    pub = _mk(pubs, owner_user_id="u2", title="Twice", instance_audience="everyone")
    _grant(pg_engine, pub["id"], "g1")
    pubs.set_grant(pub["id"], "g2", "contribute")

    rows, _ = pubs.list_view("u1", group_ids=["g1", "g2"], view="shared", include_everyone=True)
    assert rows[0]["via_group_ids"] == ["everyone", "g1", "g2"]
    assert rows[0]["owner_name"] == "Bob Builder" and rows[0]["owner_email"] == "bob@example.com"


def test_search_matches_title_owner_and_my_tags_literally(repos, pg_engine):
    pubs, tags, _reads = repos
    by_title = _mk(pubs, owner_user_id="u1", title="Revenue 100% review")
    by_owner = _mk(pubs, owner_user_id="u2", title="Something", instance_audience="everyone")
    by_tag = _mk(pubs, owner_user_id="u1", title="Untitled")
    tags.update_tags("u1", by_tag["id"], replace=["board-pack"])
    tags.update_tags("u2", by_title["id"], replace=["bob-only"])

    assert _ids(pubs.list_view("u1", group_ids=[], q="REVENUE", include_everyone=True)) == {by_title["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], q="bob builder", include_everyone=True)) == {by_owner["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], q="bob@example", include_everyone=True)) == {by_owner["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], q="board", include_everyone=True)) == {by_tag["id"]}
    # `%` is a literal, not a wildcard: "0% r" is in one title only.
    assert _ids(pubs.list_view("u1", group_ids=[], q="0% r", include_everyone=True)) == {by_title["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], q="%", include_everyone=True)) == {by_title["id"]}
    # Someone else's tag is not searchable.
    assert _ids(pubs.list_view("u1", group_ids=[], q="bob-only", include_everyone=True)) == set()


def test_owner_filter_is_exact_unlike_q_substring_search(repos):
    # `q="bob builder"` and `q="bob@example"` both find u2's artifact by a
    # name/email substring (see the test above) — `owner=` must be an EXACT
    # `owner_user_id` match instead, so it never widens to another account
    # whose name or email happens to share a substring with the target.
    pubs, _tags, _reads = repos
    bob_pub = _mk(pubs, owner_user_id="u2", title="Bob's doc", instance_audience="everyone")
    # "Bob" also appears inside Carol's title/summary-searchable content —
    # `q="bob"` would catch it too, but `owner=` must not.
    carol_pub = _mk(pubs, owner_user_id="u3", title="Mentions bob in passing", instance_audience="everyone")

    assert _ids(pubs.list_view("u1", group_ids=[], q="bob", include_everyone=True)) == {bob_pub["id"], carol_pub["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u2", include_everyone=True)) == {bob_pub["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u3", include_everyone=True)) == {carol_pub["id"]}


def test_owner_filter_combined_with_status_view_and_q(repos):
    pubs, _tags, _reads = repos
    draft = _mk(pubs, owner_user_id="u2", title="Owner draft", instance_audience="everyone")
    final = _mk(pubs, owner_user_id="u2", title="Owner final", instance_audience="everyone")
    pubs.update_settings(final["id"], status="final")
    other_owner_draft = _mk(pubs, owner_user_id="u3", title="Owner draft", instance_audience="everyone")

    # owner + status narrows to exactly that owner's draft.
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u2", status="draft", include_everyone=True)) == {draft["id"]}
    # owner + q still requires both to match.
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u2", q="final", include_everyone=True)) == {final["id"]}
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u2", q="nonexistent-term", include_everyone=True)) == set()
    # owner + view=mine (the caller does not own either) excludes both.
    assert _ids(pubs.list_view("u1", group_ids=[], owner="u2", view="mine", include_everyone=True)) == set()
    assert other_owner_draft["id"] not in _ids(pubs.list_view("u1", group_ids=[], owner="u2", include_everyone=True))


def test_owner_filter_on_invisible_owner_is_empty_like_unknown_id(repos):
    # Probing an owner whose artifacts the caller cannot see (private, no
    # grant, not instance-wide) must answer the same empty page as an owner
    # id that does not exist at all — no distinguishing signal.
    pubs, _tags, _reads = repos
    _mk(pubs, owner_user_id="u3", title="Carol's private doc", instance_audience="shared")

    assert pubs.list_view("u1", group_ids=[], owner="u3", include_everyone=True) == ([], 0)
    assert pubs.list_view("u1", group_ids=[], owner="no-such-user", include_everyone=True) == ([], 0)


def test_owner_filter_narrowed_for_restricted_principal(repos, pg_engine):
    # A restricted principal (agent/co-session) must stay inside its live
    # intersection even when it also asks for a specific owner.
    pubs, _tags, _reads = repos
    granted = _mk(pubs, owner_user_id="u2", title="granted")
    other = _mk(pubs, owner_user_id="u2", title="not granted", instance_audience="everyone")
    _grant(pg_engine, granted["id"], "g1")

    full = _ids(pubs.list_view("u1", group_ids=["g1"], view="all", owner="u2", include_everyone=True))
    assert full == {granted["id"], other["id"]}

    narrowed = _ids(
        pubs.list_view(
            "u1",
            group_ids=["g1"],
            view="all",
            owner="u2",
            principal_ids=[granted["id"]],
            principal_agent_id=None,
            include_everyone=True,
        )
    )
    assert narrowed == {granted["id"]}


def test_owner_filter_pagination_total(repos):
    pubs, _tags, _reads = repos
    ids = {_mk(pubs, owner_user_id="u2", title=f"Doc {i}", instance_audience="everyone")["id"] for i in range(3)}
    _mk(pubs, owner_user_id="u3", title="Someone else's", instance_audience="everyone")

    page1, total1 = pubs.list_view(
        "u1", group_ids=[], owner="u2", sort="title", limit=2, offset=0, include_everyone=True
    )
    page2, total2 = pubs.list_view(
        "u1", group_ids=[], owner="u2", sort="title", limit=2, offset=2, include_everyone=True
    )
    assert total1 == total2 == 3
    assert {r["id"] for r in page1} | {r["id"] for r in page2} == ids
    assert len(page1) == 2 and len(page2) == 1


# ---------------------------------------------------------------------------
# list_view_owners — the owner typeahead's scoped owner set
# ---------------------------------------------------------------------------


def _owner_ids(result) -> list[str]:
    owners, _truncated = result
    return [o["owner_user_id"] for o in owners]


def test_view_owners_are_the_distinct_visible_owners_ordered_by_name(repos):
    pubs, _tags, _reads = repos
    _mk(pubs, owner_user_id="u3", title="Carol 1", instance_audience="everyone")
    _mk(pubs, owner_user_id="u3", title="Carol 2", instance_audience="everyone")
    _mk(pubs, owner_user_id="u2", title="Bob", instance_audience="everyone")
    _mk(pubs, owner_user_id="u1", title="Mine")

    owners, truncated = pubs.list_view_owners("u1", group_ids=[], include_everyone=True)
    assert truncated is False
    # One entry per owner, ordered by name (Alice Author, Bob Builder, Carol).
    assert owners == [
        {"owner_user_id": "u1", "owner_name": "Alice Author", "owner_email": "alice@example.com"},
        {"owner_user_id": "u2", "owner_name": "Bob Builder", "owner_email": "bob@example.com"},
        {"owner_user_id": "u3", "owner_name": "Carol", "owner_email": "carol@example.com"},
    ]


def test_view_owners_never_widen_the_visible_set(repos, pg_engine):
    # An owner whose artifacts the caller cannot read never appears — the
    # typeahead must not disclose who has private artifacts.
    pubs, _tags, _reads = repos
    _mk(pubs, owner_user_id="u3", title="Carol private", instance_audience="shared")
    granted = _mk(pubs, owner_user_id="u2", title="Bob granted", instance_audience="shared")
    _grant(pg_engine, granted["id"], "g1")
    _mk(pubs, owner_user_id="u1", title="Mine")

    assert _owner_ids(pubs.list_view_owners("u1", group_ids=[], include_everyone=True)) == ["u1"]
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=["g1"], include_everyone=True)) == ["u1", "u2"]
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=["g1"], view="mine", include_everyone=True)) == ["u1"]
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=["g1"], view="shared", include_everyone=True)) == ["u2"]
    # `instance` is the admin view: every owner (the caller gates it).
    assert _owner_ids(
        pubs.list_view_owners("u1", group_ids=[], view="instance", is_admin=True, include_everyone=True)
    ) == [
        "u1",
        "u2",
        "u3",
    ]


def test_view_owners_respect_status_and_structured_filters(repos):
    pubs, _tags, _reads = repos
    trashed = _mk(pubs, owner_user_id="u3", title="Carol trashed", instance_audience="everyone")
    pubs.update_settings(trashed["id"], status="trashed")
    final = _mk(pubs, owner_user_id="u2", title="Bob final", instance_audience="everyone")
    pubs.update_settings(final["id"], status="final")

    assert _owner_ids(pubs.list_view_owners("u1", group_ids=[], include_trashed=False, include_everyone=True)) == ["u2"]
    # Trash is visible to its owner and Admins only (PR #2969 decision 4),
    # so the typeahead never names the owner of someone else's trash.
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=[], status="trashed", include_everyone=True)) == []
    assert _owner_ids(pubs.list_view_owners("u3", group_ids=[], status="trashed", include_everyone=True)) == ["u3"]
    assert _owner_ids(
        pubs.list_view_owners("u1", group_ids=[], status="trashed", is_admin=True, include_everyone=True)
    ) == ["u3"]
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=[], status="draft", include_everyone=True)) == []
    assert _owner_ids(pubs.list_view_owners("u1", group_ids=[], has_live_data=True, include_everyone=True)) == []


def test_view_owners_restricted_principal_stays_in_its_intersection(repos, pg_engine):
    pubs, _tags, _reads = repos
    granted = _mk(pubs, owner_user_id="u2", title="granted")
    _mk(pubs, owner_user_id="u3", title="not granted", instance_audience="everyone")
    _grant(pg_engine, granted["id"], "g1")

    assert _owner_ids(
        pubs.list_view_owners("u1", group_ids=["g1"], principal_ids=[granted["id"]], include_everyone=True)
    ) == ["u2"]


def test_view_owners_ignore_q_and_owner_and_cap_with_a_flag(repos):
    # The owner set is what lets a person SWITCH owners: a text search that
    # matches nothing, or an owner filter already in place, must not shrink
    # it — so the method takes neither `q` nor `owner` at all.
    pubs, _tags, _reads = repos
    import inspect

    params = inspect.signature(pubs.list_view_owners).parameters
    assert "q" not in params and "owner" not in params and "offset" not in params

    _mk(pubs, owner_user_id="u2", title="Bob", instance_audience="everyone")
    _mk(pubs, owner_user_id="u3", title="Carol", instance_audience="everyone")
    owners, truncated = pubs.list_view_owners("u1", group_ids=[], limit=1, include_everyone=True)
    assert _owner_ids((owners, truncated)) == ["u2"] and truncated is True


def test_tag_filter_and_my_tags_column(repos):
    pubs, tags, _reads = repos
    a, b = _mk(pubs, title="A"), _mk(pubs, title="B")
    tags.update_tags("u1", a["id"], replace=["board", "q3"])

    rows, total = pubs.list_view("u1", group_ids=[], tag="board", include_everyone=True)
    assert [r["id"] for r in rows] == [a["id"]] and total == 1
    assert rows[0]["my_tags"] == ["board", "q3"]
    everything, _ = pubs.list_view("u1", group_ids=[], include_everyone=True)
    assert {r["id"]: r["my_tags"] for r in everything} == {a["id"]: ["board", "q3"], b["id"]: []}


def test_status_trash_and_live_data_filters(repos):
    pubs, _tags, _reads = repos
    draft = _mk(pubs, title="Draft")
    trashed = _mk(pubs, title="Trashed")
    live = _mk(pubs, title="Live")
    pubs.update_settings(trashed["id"], status="trashed")
    pubs.set_data_settings(live["id"], data_mode="viewer")

    assert _ids(pubs.list_view("u1", group_ids=[], include_trashed=False, include_everyone=True)) == {
        draft["id"],
        live["id"],
    }
    assert _ids(pubs.list_view("u1", group_ids=[], status="trashed", include_trashed=False, include_everyone=True)) == {
        trashed["id"]
    }
    assert _ids(pubs.list_view("u1", group_ids=[], has_live_data=True, include_everyone=True)) == {live["id"]}


def test_opens_are_counted_once_and_only_shown_to_who_may_see_readership(repos, pg_engine):
    pubs, _tags, reads = repos
    mine = _mk(pubs, owner_user_id="u1", title="Mine")
    theirs = _mk(pubs, owner_user_id="u2", title="Theirs", instance_audience="everyone")
    for pub in (mine, theirs):
        pubs.update_settings(pub["id"], readership_enabled=True)
        reads.record(artifact_id=pub["id"], version_number=1, user_id="u2")
        reads.record(artifact_id=pub["id"], version_number=1, user_id="u3")
        reads.record(artifact_id=pub["id"], version_number=1, anonymous=True)
    # A second read by u2 outside the dedup window: one more open, same reader.
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_reads SET read_at = read_at - interval '1 hour', "
                "window_bucket = window_bucket - interval '1 hour'"
            )
        )
    reads.record(artifact_id=mine["id"], version_number=1, user_id="u2")

    rows = {r["id"]: r for r in pubs.list_view("u1", group_ids=[], include_everyone=True)[0]}
    assert rows[mine["id"]]["opens_total"] == 4 and rows[mine["id"]]["opens_unique"] == 2
    # Not the owner, no manage level: the counts are withheld, not zero.
    assert rows[theirs["id"]]["opens_total"] is None and rows[theirs["id"]]["opens_unique"] is None
    # An admin sees them.
    admin_rows = {r["id"]: r for r in pubs.list_view("u1", group_ids=[], is_admin=True, include_everyone=True)[0]}
    assert admin_rows[theirs["id"]]["opens_total"] == 3
    # Readership off -> withheld even from the owner.
    pubs.update_settings(mine["id"], readership_enabled=False)
    assert pubs.list_view("u1", group_ids=[], view="mine", include_everyone=True)[0][0]["opens_total"] is None


def test_open_comment_counts_respect_comment_visibility(repos):
    """``open_comments`` counts the open threads the CALLER may see: every
    one while comments are visible to everyone, else only their own — unless
    they are an Editor (owner, manage level, admin)."""
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository

    pubs, _tags, _reads = repos
    comments = ArtifactCommentsPgRepository(pubs.engine)
    pub = _mk(pubs, owner_user_id="u3", instance_audience="everyone")
    _reserve(pubs, pub["id"], state="live")
    for author in ("u1", "u2"):
        comments.create_thread(artifact_id=pub["id"], version_number=1, selector=None, body="b", author_user_id=author)
    done = comments.create_thread(artifact_id=pub["id"], version_number=1, selector=None, body="b", author_user_id="u2")
    comments.set_status(done["id"], status="dismissed", by="u3")

    def count(uid: str, **kw) -> int:
        rows = {r["id"]: r for r in pubs.list_view(uid, group_ids=[], **kw, include_everyone=True)[0]}
        return rows[pub["id"]]["open_comments"]

    assert count("u1") == 2 and "open_proposals" not in pubs.list_view("u1", group_ids=[], include_everyone=True)[0][0]
    pubs.update_settings(pub["id"], comments_visible=False)
    assert count("u1") == 1  # only their own
    assert count("u3") == 2  # the owner sees all
    assert count("u1", is_admin=True) == 2


def test_sorting_and_pagination(repos):
    pubs, _tags, _reads = repos
    for title in ("charlie", "Alpha", "bravo"):
        _mk(pubs, title=title)

    rows, total = pubs.list_view("u1", group_ids=[], sort="title", limit=2, include_everyone=True)
    assert [r["title"] for r in rows] == ["Alpha", "bravo"] and total == 3
    rows, total = pubs.list_view("u1", group_ids=[], sort="title", limit=2, offset=2, include_everyone=True)
    assert [r["title"] for r in rows] == ["charlie"] and total == 3
    rows, total = pubs.list_view("u1", group_ids=[], sort="title", limit=2, offset=10, include_everyone=True)
    assert rows == [] and total == 3


def test_unknown_view_or_sort_is_refused(repos):
    pubs, _tags, _reads = repos
    with pytest.raises(ValueError):
        pubs.list_view("u1", group_ids=[], view="everything", include_everyone=True)
    with pytest.raises(ValueError):
        pubs.list_view("u1", group_ids=[], sort="random", include_everyone=True)


# ---------------------------------------------------------------------------
# DuckDB fail-clean
# ---------------------------------------------------------------------------


def test_duckdb_backend_raises_requires_postgres(duckdb_backend_pinned):
    from src.repositories import RequiresPostgresBackend, artifact_user_tags_repo

    with pytest.raises(RequiresPostgresBackend):
        artifact_user_tags_repo()


def test_a_title_match_outranks_a_body_match_in_relevance_order(repos):
    pubs, _tags, _reads = repos
    in_body = _mk(pubs, title="Quarterly numbers")
    in_title = _mk(pubs, title="Ask sample: Proposal for the monthly review")
    pubs.upsert_search_index(in_body["id"], 1, title="Quarterly numbers", meta="", body="proposal " * 200)
    rows, _total = pubs.list_view(
        "u1", group_ids=[], view="mine", q="proposal", sort="relevance", include_everyone=True
    )
    assert rows[0]["id"] == in_title["id"]
