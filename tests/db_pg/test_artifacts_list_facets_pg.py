from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _reserve, _upgrade

GROUPS = ["g1"]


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
        conn.execute(sa.text("INSERT INTO user_groups (id, name, created_at) VALUES ('g1', 'Analysts', now())"))
        for aid, owner, name in (("a1", "u1", "Alice Bot"), ("a2", "u2", "Bob Bot")):
            conn.execute(
                sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:id, :o, :n, :s)"),
                {"id": aid, "o": owner, "n": name, "s": aid},
            )

    from src.repositories.artifact_user_tags_pg import ArtifactUserTagsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine), ArtifactUserTagsPgRepository(pg_engine)


def _art(repo, owner, title, *, keywords=None, status="draft", agent=None, audience="everyone", **over):
    pub = _mk(repo, owner_user_id=owner, title=title, instance_audience=audience, created_by_agent_id=agent, **over)
    n = _reserve(repo, pub["id"], state="live")
    with repo.engine.begin() as conn:
        repo.recompute_head(conn, pub["id"])
    if keywords is not None:
        repo.set_version_summary(pub["id"], n, keywords=keywords)
    if status != "draft":
        with repo.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifacts SET status = :s, trashed_at = :t WHERE id = :i"),
                {"s": status, "t": datetime.now(UTC) if status == "trashed" else None, "i": pub["id"]},
            )
    return pub


@pytest.fixture
def world(repos):
    repo, tags = repos
    a = _art(repo, "u1", "Alpha plan", keywords=["Security", "sandbox"], status="final", agent="a1")
    b = _art(repo, "u1", "Beta", keywords=["security"], agent="a1")
    c = _art(repo, "u2", "Gamma", keywords=["Pricing  Model", "draft"], status="final", agent="a2")
    d = _art(repo, "u2", "Delta", keywords=None)
    e = _art(repo, "u2", "Hidden", keywords=["security"], audience="shared")
    f = _art(repo, "u1", "Trashy", keywords=["sandbox"], status="trashed")
    tags.update_tags("u1", a["id"], replace=["board"])
    tags.update_tags("u1", c["id"], replace=["board", "later"])
    tags.update_tags("u1", e["id"], replace=["ghost"])
    from src.repositories.artifact_watches_pg import ArtifactWatchesPgRepository

    watches = ArtifactWatchesPgRepository(repo.engine)
    channel = watches.create_channel(
        "u1", name="hook", target_kind="url", url="https://example.com/hook", signing_key="whsec_test"
    )
    watches.create_watch(c["id"], "u1", channel_id=channel["id"], events=["version"])
    return repo, tags, {"a": a, "b": b, "c": c, "d": d, "e": e, "f": f}


def _list(repo, **kw):
    kw.setdefault("group_ids", GROUPS)
    return repo.list_view("u1", limit=1000, **kw, include_everyone=True)


def _facets(repo, **kw):
    kw.setdefault("group_ids", GROUPS)
    return repo.list_view_facets("u1", **kw, include_everyone=True)


COMBOS = [
    {},
    {"view": "mine"},
    {"view": "shared"},
    {"status": "final"},
    {"status": "draft"},
    {"include_trashed": False},
    {"q": "a"},
    {"watching": True},
    {"has_live_data": False},
]


@pytest.mark.parametrize("combo", COMBOS, ids=lambda c: ",".join(f"{k}={v}" for k, v in c.items()) or "none")
def test_facet_counts_match_paged_list(world, combo):
    repo, _tags, _arts = world
    facets = _facets(repo, **combo)
    assert facets["total"] == _list(repo, **combo)[1]
    for t in facets["topics"]:
        assert t["count"] == _list(repo, keyword=t["topic"], **combo)[1], t
    for o in facets["owners"]:
        assert o["count"] == _list(repo, owner=o["user_id"], **combo)[1], o
    for a in facets["agents"]:
        assert a["count"] == _list(repo, agent=a["agent_id"], **combo)[1], a
    assert facets["made_by_my_agents"] == _list(repo, made_by_agents=True, **combo)[1]
    for label in facets["my_labels"]:
        assert label["count"] == _list(repo, tag=label["tag"], **combo)[1], label
    ignoring = {k: v for k, v in combo.items() if k not in ("status", "include_trashed")}
    for status, n in facets["status"].items():
        assert n == _list(repo, status=status, **ignoring)[1], status


def test_facets_exclude_invisible_artifacts_and_their_labels(world):
    repo, _tags, arts = world
    labels = {x["tag"] for x in _facets(repo)["my_labels"]}
    assert "ghost" not in labels and labels == {"board", "later"}
    assert arts["e"]["id"] not in {r["id"] for r in _list(repo)[0]}
    assert _facets(repo)["total"] == 5


def test_topic_counts_are_per_distinct_artifact(repos):
    repo, _tags = repos
    _art(repo, "u1", "One", keywords=["Security", "security"])
    assert _facets(repo)["topics"] == [{"topic": "security", "count": 1}]


def test_made_by_my_agents_requires_ownership(world):
    repo, _tags, arts = world
    assert _facets(repo)["made_by_my_agents"] == 2
    assert {r["id"] for r in _list(repo, made_by_agents=True)[0]} == {arts["a"]["id"], arts["b"]["id"]}
    assert {r["id"] for r in _list(repo, agent="a2")[0]} == {arts["c"]["id"]}


def test_access_label_mapping(repos, pg_engine):
    repo, _tags = repos
    only = _art(repo, "u1", "Only", audience="shared")
    every = _art(repo, "u1", "Every", audience="everyone")
    public = _art(repo, "u1", "Public", audience="shared")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET visibility = 'public' WHERE id = :i"), {"i": public["id"]})
    picked = _art(repo, "u1", "Picked", audience="shared")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('rg1', 'g1', 'artifact', :i)"
            ),
            {"i": picked["id"]},
        )
    labels = {r["id"]: r["access_label"] for r in _list(repo, view="mine")[0]}
    assert labels == {
        only["id"]: "only_owner",
        every["id"]: "everyone",
        public["id"]: "public",
        picked["id"]: "selected",
    }


def test_scope_everyone_grant_is_labelled_everyone(repos, pg_engine):
    repo, _tags = repos
    art = _art(repo, "u1", "Org wide", audience="shared")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, scope) "
                "VALUES ('rg-ev', 'g1', 'artifact', :i, 'everyone')"
            ),
            {"i": art["id"]},
        )
    labels = {r["id"]: r["access_label"] for r in _list(repo, view="mine")[0]}
    assert labels[art["id"]] == "everyone"


def test_facets_empty_instance(repos):
    repo, _tags = repos
    assert _facets(repo) == {
        "status": {"draft": 0, "final": 0, "trashed": 0},
        "topics": [],
        "owners": [],
        "agents": [],
        "origins": [],
        "spaces": [],
        "made_by_my_agents": 0,
        "my_labels": [],
        "total": 0,
    }


def test_restricted_principal_has_no_labels_and_is_narrowed(world):
    repo, _tags, arts = world
    out = _facets(repo, principal_ids=[arts["c"]["id"]], principal_agent_id=None)
    assert out["my_labels"] is None and out["total"] == 1


def _bind(repo, artifact_id, number, count):
    entries = [{"kind": "metric", "ref": f"revenue/{i}"} for i in range(count)]
    with repo.engine.begin() as conn:
        repo.set_version_queries(conn, artifact_id, number, queries_key=None, queries_hash=None, metrics=entries)


def test_report_filter_counts_bound_queries_and_agrees_with_facets(repos):
    repo, _tags = repos
    report = _art(repo, "u1", "Report")
    sql_only = _art(repo, "u1", "SQL only")
    hidden = _art(repo, "u2", "Hidden report", audience="shared")
    _bind(repo, report["id"], 1, 3)
    _bind(repo, hidden["id"], 1, 2)
    rows, total = _list(repo, report=True)
    assert [(r["id"], r["verifiable_numbers"]) for r in rows] == [(report["id"], 3)]
    assert total == _facets(repo, report=True)["total"] == 1
    everything = {r["id"]: r["verifiable_numbers"] for r in _list(repo)[0]}
    assert everything == {report["id"]: 3, sql_only["id"]: 0}


def test_report_follows_the_head_version_and_survives_trash(repos):
    repo, _tags = repos
    pub = _art(repo, "u1", "Report")
    _bind(repo, pub["id"], 1, 1)
    second = _reserve(repo, pub["id"], state="live")
    _bind(repo, pub["id"], second, 2)
    with repo.engine.begin() as conn:
        repo.recompute_head(conn, pub["id"])
    assert _list(repo, report=True)[0][0]["verifiable_numbers"] == 2
    with repo.engine.begin() as conn:
        repo.delete_version(conn, pub["id"], second)
        repo.recompute_head(conn, pub["id"])
    assert _list(repo, report=True)[0][0]["verifiable_numbers"] == 1
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :i"), {"i": pub["id"]}
        )
    assert _list(repo, report=True)[0][0]["verifiable_numbers"] == 1
