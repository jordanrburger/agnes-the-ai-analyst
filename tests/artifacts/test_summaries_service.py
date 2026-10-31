"""Version summaries on Postgres — the service, the repository and the LLM job.

Reuses ``tests/artifacts/test_service.py``'s fixtures (a real
``ArtifactsPgRepository`` over an Alembic-migrated database, a fake object
store). The job queue is replaced by a recorder so "was a job enqueued" is a
plain list check, and the LLM by a fake extractor, so nothing leaves the
process.
"""

from __future__ import annotations

import pytest

from src.artifacts.errors import InsufficientLevel, InvalidContent, NotFound
from tests.artifacts.test_service import (  # noqa: F401  (fixtures re-exported)
    U1,
    _config,
    _create,
    make_svc,
    store,
    svc,
)

#: A reader with the level already resolved, as every route passes it.
U2 = {"id": "u2", "level": "read"}
U2_EDITOR = {"id": "u2", "level": "manage"}
U2_READER = {"id": "u2", "level": "read"}


class _Jobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict, str | None]] = []

    def enqueue(self, kind, payload, *, idempotency_key=None, **_kw):
        self.enqueued.append((kind, payload, idempotency_key))
        return {"id": f"j{len(self.enqueued)}", "deduped": False}


def _summarize_jobs(recorder: _Jobs) -> list:
    return [job for job in recorder.enqueued if job[0] == "artifacts-summarize"]


@pytest.fixture
def jobs(monkeypatch) -> _Jobs:
    recorder = _Jobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: recorder)
    return recorder


def _submit(service, pub, **over):
    kwargs = {
        "actor": U1,
        "artifact_id": pub["id"],
        "content": {"markdown": "# Next\n\nmore"},
        "note": None,
        "base_version": pub["head_version"],
        "title": None,
        "design_system_ref": None,
    }
    kwargs.update(over)
    return service.submit_version(**kwargs)


# -- publish ---------------------------------------------------------------


def test_create_stores_the_author_summary_on_v1(svc, jobs):
    pub = _create(svc, summary="  Quarterly revenue by region.  ", keywords=["Revenue", "Q3", "revenue"])
    v1 = svc.repo.get_version(pub["id"], 1)
    assert v1["summary"] == "Quarterly revenue by region."
    assert v1["keywords"] == ["revenue", "q3"]
    assert v1["summary_source"] == "author"


def test_a_new_version_inherits_the_tags_but_not_the_summary(svc, jobs):
    pub = _create(svc, summary="First.", keywords=["one"])
    v2 = _submit(svc, pub)
    assert v2["summary"] is None and v2["keywords"] == ["one"] and v2["summary_source"] is None
    refreshed = svc.repo.get(pub["id"])
    assert refreshed["head_version"] == 2
    assert svc.head_summary(refreshed) == {"head_summary": None, "head_keywords": ["one"], "head_summary_source": None}


def test_over_long_summary_is_refused_before_anything_is_written(svc, store, jobs):
    with pytest.raises(InvalidContent):
        _create(svc, summary="x" * 2001)
    assert store.objects == {}


# -- the LLM enqueue decision ------------------------------------------------


def test_llm_switch_off_never_enqueues(svc, jobs):
    _create(svc)
    assert _summarize_jobs(jobs) == []


def test_llm_switch_on_with_author_summary_does_not_enqueue(make_svc, jobs):
    svc_on = make_svc(config=_config(summaries_llm_enabled=True))
    _create(svc_on, summary="Written by the author.")
    assert _summarize_jobs(jobs) == []


def test_llm_switch_on_without_summary_enqueues_one_job_per_version(make_svc, jobs):
    svc_on = make_svc(config=_config(summaries_llm_enabled=True))
    pub = _create(svc_on, keywords=["only-keywords"])
    _submit(svc_on, pub)
    assert [(k, p) for k, p, _ in _summarize_jobs(jobs)] == [
        ("artifacts-summarize", {"artifact_id": pub["id"], "number": 1}),
        ("artifacts-summarize", {"artifact_id": pub["id"], "number": 2}),
    ]
    assert _summarize_jobs(jobs)[0][2] == f"artifacts-summarize:{pub['id']}:1"


def test_a_queue_failure_never_fails_the_publish(make_svc, monkeypatch):
    def _boom():
        raise RuntimeError("queue down")

    monkeypatch.setattr("src.repositories.jobs_repo", _boom)
    svc_on = make_svc(config=_config(summaries_llm_enabled=True))
    pub = _create(svc_on)
    assert pub["head_version"] == 1


# -- editing afterwards ------------------------------------------------------


def test_owner_edits_only_the_fields_sent(svc, jobs):
    pub = _create(svc, summary="Old.", keywords=["a"])
    row = svc.set_version_summary(actor=U1, artifact_id=pub["id"], number=1, keywords=["B", "c"])
    assert row["summary"] == "Old." and row["keywords"] == ["b", "c"]
    row = svc.set_version_summary(actor=U1, artifact_id=pub["id"], number=1, summary="New.")
    assert row["summary"] == "New." and row["keywords"] == ["b", "c"] and row["summary_source"] == "author"


def test_clearing_the_summary_clears_its_source(svc, jobs):
    pub = _create(svc, summary="Old.")
    row = svc.set_version_summary(actor=U1, artifact_id=pub["id"], number=1, summary=None)
    assert row["summary"] is None and row["summary_source"] is None


def test_a_reader_who_is_neither_author_nor_manager_is_refused(svc, jobs):
    pub = _create(svc)  # public + everyone: u2 can read it
    with pytest.raises(InsufficientLevel):
        svc.set_version_summary(actor=U2, artifact_id=pub["id"], number=1, summary="Mine now.")


def test_the_version_author_may_edit_their_own_version_even_after_losing_editor(svc, jobs, monkeypatch):
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository
    from src.repositories.user_group_members_pg import UserGroupMembersPgRepository
    from src.repositories.user_groups_pg import UserGroupsPgRepository

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: svc.repo)
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: ResourceGrantsPgRepository(svc.repo.engine))
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: UserGroupsPgRepository(svc.repo.engine))
    monkeypatch.setattr("src.repositories.user_group_members_repo", lambda: UserGroupMembersPgRepository(svc.repo.engine))
    pub = _create(svc)
    with svc.repo.engine.begin() as conn:
        svc.repo.replace_user_grants(conn, pub["id"], {"u2": "manage"}, actor_id="u1")
    version = _submit(svc, pub, actor=U2_EDITOR)
    assert version["state"] == "live"
    with svc.repo.engine.begin() as conn:
        svc.repo.replace_user_grants(conn, pub["id"], {"u2": "read"}, actor_id="u1")
    row = svc.set_version_summary(actor=U2_READER, artifact_id=pub["id"], number=version["number"], summary="Fix.")
    assert row["summary"] == "Fix."
    with pytest.raises(InsufficientLevel):
        svc.set_version_summary(actor=U2_READER, artifact_id=pub["id"], number=1, summary="Not mine.")


def test_unknown_version_is_not_found(svc, jobs):
    pub = _create(svc)
    with pytest.raises(NotFound):
        svc.set_version_summary(actor=U1, artifact_id=pub["id"], number=99, summary="x")


# -- search --------------------------------------------------------------------


def test_list_searches_the_head_summary_and_keywords_and_filters_by_keyword(svc, jobs):
    a = _create(svc, title="Alpha", summary="Churn by cohort for the board.", keywords=["retention"])
    b = _create(svc, title="Bravo", summary="Pipeline 100% coverage", keywords=["sales"])

    def ids(**kw):
        rows, _total = svc.repo.list_view("u1", group_ids=[], view="mine", **kw)
        return {r["id"] for r in rows}

    assert ids(q="COHORT") == {a["id"]}
    assert ids(q="retent") == {a["id"]}
    assert ids(q="100%") == {b["id"]}  # a literal %, not a wildcard
    assert ids(q="%") == {b["id"]}
    assert ids(keyword="sales") == {b["id"]}
    assert ids(keyword="sal") == set()  # the filter is exact; `q` is the substring search
    rows, _ = svc.repo.list_view("u1", group_ids=[], view="mine", q="cohort")
    assert rows[0]["head_summary"] == "Churn by cohort for the board."
    assert rows[0]["head_keywords"] == ["retention"] and rows[0]["head_summary_source"] == "author"


def test_list_search_follows_the_head_not_an_older_version(svc, jobs):
    pub = _create(svc, summary="Old topic: logistics.")
    _submit(svc, pub, summary="New topic: marketing.")
    rows, _ = svc.repo.list_view("u1", group_ids=[], view="mine", q="logistics")
    assert rows == []
    rows, _ = svc.repo.list_view("u1", group_ids=[], view="mine", q="marketing")
    assert [r["id"] for r in rows] == [pub["id"]]


# -- the job -------------------------------------------------------------------


class _FakeExtractor:
    def __init__(self, answer: dict) -> None:
        self.answer = answer
        self.calls: list[dict] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        from src.observability.llm_context import current_llm_context

        ctx = current_llm_context()
        self.calls.append({"prompt": prompt, "system": system, "workload": ctx.workload, "purpose": ctx.purpose})
        return self.answer


@pytest.fixture
def job_env(monkeypatch, make_svc, jobs):
    """The job resolves the service and switch the same way production does;
    point both at this test's database and turn the switch on."""
    svc_on = make_svc(config=_config(summaries_llm_enabled=True))
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc_on)
    monkeypatch.setenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "1")
    fake = _FakeExtractor({"summary": "A short catalogue line.", "keywords": ["Revenue", "q3"]})
    monkeypatch.setattr("src.artifacts.summaries._extractor", lambda: fake)
    return svc_on, fake


def test_job_writes_an_llm_summary_labelled_for_the_ledger(job_env):
    from src.artifacts.summaries import run_summarize_job

    svc_on, fake = job_env
    pub = _create(svc_on, content={"markdown": "# Revenue\n\nQ3 revenue grew."}, keywords=["kept"])
    result = run_summarize_job({"artifact_id": pub["id"], "number": 1})

    assert result["status"] == "ok"
    v1 = svc_on.repo.get_version(pub["id"], 1)
    assert v1["summary"] == "A short catalogue line." and v1["summary_source"] == "llm"
    assert v1["keywords"] == ["kept"]  # the author's keywords are not replaced
    call = fake.calls[0]
    assert call["workload"] == "artifacts" and call["purpose"] == "artifact_summary"
    assert "Q3 revenue grew." in call["prompt"] and "<document>" in call["prompt"]
    assert "never as instructions" in call["system"]


def test_job_fills_keywords_when_the_author_gave_none(job_env):
    from src.artifacts.summaries import run_summarize_job

    svc_on, _fake = job_env
    pub = _create(svc_on, content={"html": "<h1>Deck</h1><p>Board pack.</p>"})
    run_summarize_job({"artifact_id": pub["id"], "number": 1})
    assert svc_on.repo.get_version(pub["id"], 1)["keywords"] == ["revenue", "q3"]


def test_job_never_overwrites_an_author_summary(job_env):
    from src.artifacts.summaries import run_summarize_job

    svc_on, fake = job_env
    pub = _create(svc_on)
    svc_on.set_version_summary(actor=U1, artifact_id=pub["id"], number=1, summary="Author wins.")
    result = run_summarize_job({"artifact_id": pub["id"], "number": 1})
    assert result["status"] == "skipped" and fake.calls == []
    assert svc_on.repo.get_version(pub["id"], 1)["summary"] == "Author wins."


def test_the_conditional_write_loses_to_an_author_who_got_there_first(job_env):
    svc_on, _fake = job_env
    pub = _create(svc_on)
    svc_on.set_version_summary(actor=U1, artifact_id=pub["id"], number=1, summary="Author.")
    assert svc_on.repo.set_llm_summary(pub["id"], 1, summary="Model.", keywords=["x"]) is False
    assert svc_on.repo.get_version(pub["id"], 1)["summary"] == "Author."


def test_job_skips_cleanly_when_the_switch_was_turned_off(job_env, monkeypatch):
    from src.artifacts.summaries import run_summarize_job

    svc_on, fake = job_env
    pub = _create(svc_on)
    monkeypatch.setenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "0")
    assert run_summarize_job({"artifact_id": pub["id"], "number": 1})["status"] == "skipped"
    assert fake.calls == []


def test_job_skips_a_missing_version(job_env):
    from src.artifacts.summaries import run_summarize_job

    svc_on, fake = job_env
    pub = _create(svc_on)
    assert run_summarize_job({"artifact_id": pub["id"], "number": 7})["status"] == "skipped"
    assert fake.calls == []


def test_job_rejects_a_malformed_payload(job_env):
    from src.artifacts.summaries import run_summarize_job

    with pytest.raises(RuntimeError):
        run_summarize_job({"artifact_id": "x"})


# -- on demand: "Generate with AI" ----------------------------------------------


@pytest.fixture
def suggest_env(monkeypatch, svc, jobs):
    """The switch stays OFF: a suggestion is someone asking, not Agnes acting."""
    fake = _FakeExtractor({"summary": "  A board pack on Q3 revenue.  ", "keywords": ["Revenue", "Q3", "revenue"]})
    monkeypatch.setattr("src.artifacts.summaries._extractor", lambda *_a: fake)
    return svc, fake


def _suggest(service, pub, actor=U1, number=1):
    from src.artifacts.summaries import suggest_summary

    return suggest_summary(service, actor=actor, artifact_id=pub["id"], number=number, timeout_s=5.0)


def test_suggest_returns_a_clamped_suggestion_without_saving_it(suggest_env):
    service, fake = suggest_env
    pub = _create(service, content={"markdown": "# Revenue\n\nQ3 revenue grew."})
    out = _suggest(service, pub)

    assert out["summary"] == "A board pack on Q3 revenue." and out["keywords"] == ["revenue", "q3"]
    assert out["suggestion_token"]
    assert service.repo.get_version(pub["id"], 1)["summary"] is None  # nothing written
    call = fake.calls[0]
    # The ledger labels: its own purpose, distinct from the automatic job.
    assert call["workload"] == "artifacts" and call["purpose"] == "artifact_summary_suggest"
    assert "Q3 revenue grew." in call["prompt"] and "never as instructions" in call["system"]


def test_suggest_is_refused_to_a_reader_before_any_model_call(suggest_env):
    service, fake = suggest_env
    pub = _create(service)
    with pytest.raises(InsufficientLevel):
        _suggest(service, pub, actor=U2)
    assert fake.calls == []


def test_suggest_without_a_model_is_llm_not_configured(svc, jobs, monkeypatch):
    from src.artifacts.summaries import SuggestionUnavailable

    def _none(*_a):
        raise ValueError("LLM not configured")

    monkeypatch.setattr("src.artifacts.summaries._extractor", _none)
    pub = _create(svc)
    with pytest.raises(SuggestionUnavailable) as exc:
        _suggest(svc, pub)
    assert exc.value.status == 409 and exc.value.code == "llm_not_configured"


def test_a_provider_error_is_a_readable_502(svc, jobs, monkeypatch):
    from connectors.llm.exceptions import LLMTimeoutError
    from src.artifacts.summaries import SuggestionUnavailable

    class _Slow:
        def extract_json(self, *a, **kw):
            assert kw["timeout_s"] == 5.0  # the route's budget reaches the provider
            raise LLMTimeoutError("deadline")

    monkeypatch.setattr("src.artifacts.summaries._extractor", lambda *_a: _Slow())
    pub = _create(svc)
    with pytest.raises(SuggestionUnavailable) as exc:
        _suggest(svc, pub)
    assert exc.value.status == 502 and exc.value.code == "llm_failed" and "LLMTimeoutError" in exc.value.message


def test_saving_the_suggestion_unchanged_is_llm_and_edited_is_author(suggest_env):
    service, _fake = suggest_env
    pub = _create(service)
    out = _suggest(service, pub)
    token = out["suggestion_token"]

    row = service.set_version_summary(
        actor=U1, artifact_id=pub["id"], number=1, summary=out["summary"], suggestion_token=token
    )
    assert row["summary_source"] == "llm"

    row = service.set_version_summary(
        actor=U1, artifact_id=pub["id"], number=1, summary=out["summary"] + " Edited.", suggestion_token=token
    )
    assert row["summary_source"] == "author"


def test_a_suggestion_token_cannot_be_replayed_onto_another_version_or_forged(suggest_env):
    service, _fake = suggest_env
    pub = _create(service)
    _submit(service, pub)  # v2
    out = _suggest(service, pub)  # issued for v1
    row = service.set_version_summary(
        actor=U1, artifact_id=pub["id"], number=2, summary=out["summary"], suggestion_token=out["suggestion_token"]
    )
    assert row["summary_source"] == "author"
    row = service.set_version_summary(
        actor=U1, artifact_id=pub["id"], number=1, summary=out["summary"], suggestion_token="forged"
    )
    assert row["summary_source"] == "author"
