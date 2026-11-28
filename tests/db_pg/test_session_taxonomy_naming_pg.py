from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)


def _vec(*head: float) -> list[float]:
    return [*head, *([0.0] * (384 - len(head)))]


class ScriptedLLM:
    model = "scripted-model"

    def __init__(
        self, *, assign: set[str] | None = None, keep: set[str] | None = None, new_category: bool = False
    ) -> None:
        self.calls: list[str] = []
        self.assign = assign
        self.keep = keep or set()
        self.new_category = new_category

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        if "assignments" in json_schema["properties"]:
            self.calls.append("induction")
            refs = [ref for ref in re.findall(r'"ref": "(t\d+)"', prompt) if self.assign is None or ref in self.assign]
            return {
                "themes": [{"key": "T", "name": "Revenue operations", "description": "Money in."}],
                "categories": [{"key": "C", "name": "Billing questions", "description": "Bills.", "theme": "T"}],
                "assignments": [{"topic": ref, "category": "C"} for ref in refs],
            }
        self.calls.append("name")
        label = json.loads(prompt.split("BEGIN SAMPLE\n", 1)[1].splitlines()[0])["label"]
        reply = {"name": f"Resolve {label}", "description": "People ask about this."}
        if "category" in json_schema["properties"]:
            reply["category"] = {"id": re.findall(r"- id (\S+) \(theme", prompt)[0]}
            if self.new_category:
                theme = {"id": re.findall(r"- id (\S+): ", prompt)[0]}
                reply["category"] = {"id": "new", "new": {"name": "Weather", "description": "Skies."}, "theme": theme}
        if "keep_name" in json_schema["properties"]:
            reply["keep_name"] = label in self.keep
        return reply


@pytest.fixture
def world(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    static = tmp_path / "config"
    static.mkdir()
    monkeypatch.setenv("CONFIG_DIR", str(static))
    from config import loader

    monkeypatch.setattr(loader, "CONFIG_DIR", Path(static))
    from src import db_pg

    db_pg.dispose()

    def configure(features=None, **taxonomy):
        (static / "instance.yaml").write_text(
            yaml.safe_dump(
                {
                    "instance": {"name": "Test"},
                    "features": features or {},
                    "session_analysis": {"enabled": True, "taxonomy": taxonomy},
                }
            )
        )
        from app.instance_config import reset_cache

        reset_cache()

    configure()
    return configure


GROUPS = {1: ("late invoices", _vec(0.9, 0.1)), 2: ("pipeline forecast", _vec(0.1, 0.9))}


def _seed(*, embedded: bool, run_id: str = "run-1", groups=GROUPS, members: int = 3) -> str:
    from src.ingest.embeddings import builtin_model_name
    from src.repositories import session_facet_embeddings_repo, session_facets_repo, session_topics_repo
    from src.session_analysis.facet_text import EMBEDDING_VERSION
    from src.session_analysis.taxonomy import MatchPolicy

    keys = {topic_id: [("chat", f"t{topic_id}-{i}") for i in range(members)] for topic_id in groups}
    for topic_id, (label, _) in groups.items():
        for source, thread in keys[topic_id]:
            session_facets_repo().upsert(
                {
                    "source": source,
                    "thread_id": thread,
                    "extracted_at": NOW,
                    "model": "m",
                    "prompt_version": 1,
                    "task_label": label,
                    "task_summary": f"A question about {label}.",
                    "conversation_start": NOW,
                    "conversation_end": NOW,
                }
            )
    if embedded:
        session_facet_embeddings_repo().upsert_many(
            [
                {
                    "source": source,
                    "thread_id": thread,
                    "text_sha256": "s",
                    "embedding_version": EMBEDDING_VERSION,
                    "embedding_model": builtin_model_name(),
                    "embedding": centroid,
                    "embedded_at": NOW,
                }
                for topic_id, (_, centroid) in groups.items()
                for source, thread in keys[topic_id]
            ]
        )
    topics = session_topics_repo()
    topics.start_run(
        run_id,
        created_at=NOW,
        random_seed=42,
        n_init=10,
        embedding_model=builtin_model_name(),
        embedding_version=EMBEDDING_VERSION,
    )
    topics.complete_run(
        run_id,
        topics=[
            {
                "topic_id": topic_id,
                "size": members,
                "centroid": centroid,
                "mean_distance": 0.1,
                "medoid_source": "chat",
                "medoid_thread_id": keys[topic_id][0][1],
                "provisional_name": label,
                "is_misc": False,
            }
            for topic_id, (label, centroid) in groups.items()
        ],
        assignments=[
            {
                "source": source,
                "thread_id": thread,
                "topic_id": topic_id,
                "distance": 0.1,
                "assigned_by": "fit",
                "assigned_at": NOW,
            }
            for topic_id in groups
            for source, thread in keys[topic_id]
        ],
        k=len(groups),
        n_conversations=members * len(groups),
        mean_distance=0.1,
        completed_at=NOW,
        match_policy=MatchPolicy(),
    )
    return run_id


def _nodes(level):
    from src.repositories import session_taxonomy_repo

    return session_taxonomy_repo().nodes(level=level)


def test_a_first_fit_is_named_and_grouped_into_categories_and_themes(world):
    from app.worker.kinds_session_taxonomy import run_name

    run_id = _seed(embedded=True)
    llm = ScriptedLLM()
    result = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)

    assert result["mode"] == "cold_start" and llm.calls == ["name", "name", "induction"]
    (theme,) = _nodes("theme")
    (category,) = _nodes("category")
    assert category["parent_id"] == theme["id"]
    topics = _nodes("topic")
    assert {t["name"] for t in topics} == {"Resolve late invoices", "Resolve pipeline forecast"}
    assert all(t["parent_id"] == category["id"] and t["named_centroid"] for t in topics)

    again = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)
    assert again["calls"] == 0 and len(llm.calls) == 3

    grown = {**GROUPS, 3: ("refund requests", _vec(0.5, 0.5, 0.7))}
    later = run_name({"run_id": _seed(embedded=True, run_id="run-2", groups=grown)}, extractor_factory=lambda p: llm)
    assert later["mode"] == "incremental" and llm.calls[3:] == ["name"]
    assert len(_nodes("category")) == 1
    newest = next(t for t in _nodes("topic") if t["name"] == "Resolve refund requests")
    assert newest["parent_id"] == category["id"]


def test_naming_waits_while_the_embedding_backfill_drains(world):
    from app.worker.kinds_session_taxonomy import run_name

    run_id = _seed(embedded=False)
    llm = ScriptedLLM()
    result = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)

    assert result["status"] == "held" and llm.calls == [] and result["follow_up"] is True
    assert all(t["named_at"] is None for t in _nodes("topic"))
    from src.repositories import jobs_repo

    (follow_up,) = jobs_repo().list(kind="session-taxonomy-name", limit=10)
    assert follow_up["payload_json"] == {"run_id": run_id, "attempt": 1}


def test_a_superseded_run_writes_nothing(world):
    from src.repositories import session_taxonomy_repo, session_topics_repo

    _seed(embedded=True)
    topic = _nodes("topic")[0]
    _seed(embedded=True, run_id="run-2")
    assert session_topics_repo().active_run()["id"] == "run-2"
    written = session_taxonomy_repo().apply_naming(
        run_id="run-1",
        now=NOW,
        new_nodes=[],
        updates=[(topic["id"], {"name": "Stale"})],
        events=[],
    )
    assert written is False
    assert all(t["name"] != "Stale" for t in _nodes("topic"))


def test_the_call_cap_defers_the_rest_to_the_next_run(world):
    from app.worker.kinds_session_taxonomy import run_name

    world(max_naming_calls_per_run=1)
    run_id = _seed(embedded=True)
    llm = ScriptedLLM()
    result = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)

    assert llm.calls == ["name"] and result["deferred"] == 1
    assert _nodes("category") == []


def test_a_topic_the_grouping_misses_stays_unplaced_until_the_follow_up_places_it(world):
    from app.worker.kinds_session_taxonomy import run_name

    run_id = _seed(embedded=True)
    llm = ScriptedLLM(assign={"t1"})
    first = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)

    assert first["unplaced"] == 1 and first["follow_up"] is True
    assert sorted(t["parent_id"] is None for t in _nodes("topic")) == [False, True]

    llm.assign = None
    second = run_name({"run_id": run_id, "attempt": 1}, extractor_factory=lambda policy: llm)
    (category,) = _nodes("category")
    assert second["mode"] == "incremental" and second["placed"] == 1
    assert all(t["parent_id"] == category["id"] for t in _nodes("topic"))


def test_a_name_that_keeps_colliding_never_falls_back_to_one_conversations_label(world):
    from app.worker.kinds_session_taxonomy import run_name

    twins = {1: ("late invoices", _vec(0.9, 0.1)), 2: ("late invoices", _vec(0.1, 0.9))}
    llm = ScriptedLLM()
    run_name({"run_id": _seed(embedded=True, groups=twins)}, extractor_factory=lambda policy: llm)

    assert sorted(t["name"] for t in _nodes("topic")) == ["Resolve late invoices", "Resolve late invoices (2)"]


def _age_names(pg_engine):
    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE session_taxonomy_nodes SET named_at = named_at - interval '30 days'"))


def _topic(name):
    return next(t for t in _nodes("topic") if t["name"] == name)


def test_a_topic_whose_members_moved_is_renamed_and_one_that_still_fits_is_not(world, pg_engine_at_head):
    from app.worker.kinds_session_taxonomy import run_name
    from src.repositories import session_taxonomy_repo

    centroids = {1: _vec(0.9, 0.1), 2: _vec(0.1, 0.9), 3: _vec(0.5, 0.5, 0.7), 4: _vec(0.1, 0.1, 0.1, 0.9)}
    first = {1: "late invoices", 2: "pipeline forecast", 3: "refund requests", 4: "cloud budget"}
    moved = {1: "late invoices", 2: "weather alerts", 3: "ferry timetables", 4: "garden planning"}
    naming = ScriptedLLM(keep={"garden planning"})

    def groups(labels):
        return {topic_id: (label, centroids[topic_id]) for topic_id, label in labels.items()}

    run_name({"run_id": _seed(embedded=True, groups=groups(first), members=6)}, extractor_factory=lambda policy: naming)
    session_taxonomy_repo().rename(
        _topic("Resolve refund requests")["id"], name="Refunds, pinned", description=None, actor_user_id="a", now=NOW
    )
    _age_names(pg_engine_at_head)
    naming.calls.clear()

    run_id = _seed(embedded=True, run_id="run-2", groups=groups(moved), members=6)
    off = run_name({"run_id": run_id}, extractor_factory=lambda policy: naming)
    assert off["calls"] == 0 and naming.calls == []

    world(features={"session_topic_name_fit_check": True})
    on = run_name({"run_id": run_id}, extractor_factory=lambda policy: naming)
    assert on["name_fit_checked"] == 2 and len(naming.calls) == 2

    names = {t["name"] for t in _nodes("topic")}
    assert names == {"Resolve late invoices", "Resolve weather alerts", "Refunds, pinned", "Resolve cloud budget"}
    renames = [
        e
        for e in session_taxonomy_repo().events(kinds=("renamed",))
        if (e["after"] or {}).get("reason") == "members_changed"
    ]
    assert [(e["before"]["name"], e["after"]["name"], e["after"]["name_fit"]) for e in renames] == [
        ("Resolve pipeline forecast", "Resolve weather alerts", 0.0)
    ]

    naming.calls.clear()
    assert run_name({"run_id": run_id}, extractor_factory=lambda policy: naming)["calls"] == 0


def test_a_collision_on_a_name_check_keeps_the_name_and_spends_one_call(world, pg_engine_at_head):
    import sqlalchemy as sa

    from app.worker.kinds_session_taxonomy import run_name

    labels = {1: ("late invoices", _vec(0.9, 0.1)), 2: ("pipeline forecast", _vec(0.1, 0.9))}
    llm = ScriptedLLM()
    run_name({"run_id": _seed(embedded=True, groups=labels, members=6)}, extractor_factory=lambda policy: llm)
    _age_names(pg_engine_at_head)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE session_taxonomy_nodes SET description = 'Forecasts.' WHERE level = 'topic'"))
    world(features={"session_topic_name_fit_check": True})
    llm.calls.clear()

    moved = {1: ("late invoices", _vec(0.9, 0.1)), 2: ("late invoices", _vec(0.1, 0.9))}
    result = run_name(
        {"run_id": _seed(embedded=True, run_id="run-2", groups=moved, members=6)}, extractor_factory=lambda policy: llm
    )

    assert result["calls"] == 1 and result["name_fit_checked"] == 1
    assert {t["name"] for t in _nodes("topic")} == {"Resolve late invoices", "Resolve pipeline forecast"}
    assert _topic("Resolve pipeline forecast")["description"] == "Forecasts."


def test_a_topic_pinned_during_its_call_adds_no_category(world):
    from app.worker.kinds_session_taxonomy import run_name
    from src.repositories import session_taxonomy_repo

    llm = ScriptedLLM()
    run_name({"run_id": _seed(embedded=True)}, extractor_factory=lambda policy: llm)
    grown = {**GROUPS, 3: ("sky forecasts", _vec(0.5, 0.5, 0.7))}
    run_id = _seed(embedded=True, run_id="run-2", groups=grown)
    new_topic = next(t for t in _nodes("topic") if t["named_at"] is None)
    repo = session_taxonomy_repo()
    repo.rename(new_topic["id"], name="Skies, pinned", description=None, actor_user_id="a", now=NOW)
    before = len(_nodes("category"))

    applied = repo.apply_naming(
        run_id=run_id,
        now=NOW,
        new_nodes=[
            {"id": "new-cat", "level": "category", "name": "Weather", "description": "Skies.", "parent_id": None}
        ],
        updates=[(new_topic["id"], {"name": "Resolve sky forecasts", "parent_id": "new-cat"})],
        events=[{"kind": "created", "node_id": "new-cat", "after": {"name": "Weather"}}],
    )

    assert applied is True and len(_nodes("category")) == before
    assert next(t for t in _nodes("topic") if t["id"] == new_topic["id"])["name"] == "Skies, pinned"


def test_a_new_category_recorded_beside_a_rename_does_not_lose_the_name(world):
    from app.worker.kinds_session_taxonomy import run_name
    from src.repositories import session_taxonomy_repo

    llm = ScriptedLLM()
    run_name({"run_id": _seed(embedded=True)}, extractor_factory=lambda policy: llm)
    llm.new_category = True

    grown = {**GROUPS, 3: ("sky forecasts", _vec(0.5, 0.5, 0.7))}
    result = run_name({"run_id": _seed(embedded=True, run_id="run-2", groups=grown)}, extractor_factory=lambda p: llm)

    assert result["new_categories"] == 1
    weather = next(c["id"] for c in _nodes("category") if c["name"] == "Weather")
    assert _topic("Resolve sky forecasts")["parent_id"] == weather
    kinds = [e["kind"] for e in session_taxonomy_repo().events(node_id=_topic("Resolve sky forecasts")["id"])]
    assert "renamed" in kinds and "moved" in kinds


def test_stored_junk_descriptions_are_repaired_without_a_call_and_pinned_ones_stay(world, pg_engine_at_head):
    import sqlalchemy as sa

    from app.worker.kinds_session_taxonomy import run_name
    from src.repositories import session_taxonomy_repo

    llm = ScriptedLLM()
    run_id = _seed(embedded=True)
    run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)
    junk = "People ask about bills.','category':'new'} -- placeholder, replaced below. {"
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE session_taxonomy_nodes SET description = :d WHERE level = 'topic'"), {"d": junk})
    pinned = _topic("Resolve pipeline forecast")["id"]
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE session_taxonomy_nodes SET name_pinned = true WHERE id = :i"), {"i": pinned})
    llm.calls.clear()
    named_at = _topic("Resolve late invoices")["named_at"]

    result = run_name({"run_id": run_id}, extractor_factory=lambda policy: llm)

    assert result["descriptions_repaired"] == 1 and llm.calls == []
    repaired = _topic("Resolve late invoices")
    assert repaired["description"] == "People ask about bills." and repaired["named_at"] == named_at
    assert _topic("Resolve pipeline forecast")["description"] == junk
    (event,) = session_taxonomy_repo().events(kinds=("description_changed",))
    assert event["before"]["description"] == junk and event["after"]["reason"] == "description_repaired"


def test_reconciling_batches_keeps_topics_assigned_to_existing_categories():
    from app.worker.kinds_session_taxonomy import _Namer, _reconcile
    from src.session_analysis.naming import Induction, NamingPolicy, TaxonomyView, ViewCategory, ViewTheme

    existing = TaxonomyView(themes=(ViewTheme("th", "Theme", ""),), categories=(ViewCategory("cat", "Cat", "", "th"),))
    parts = [Induction(assignments={"t1": "cat"}), Induction(assignments={"t2": "cat"})]
    llm = ScriptedLLM()

    merged = _reconcile(_Namer(llm, NamingPolicy()), "run-1", parts, existing)

    assert merged.assignments == {"t1": "cat", "t2": "cat"} and llm.calls == []
