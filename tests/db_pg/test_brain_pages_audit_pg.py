from __future__ import annotations

import json

import pytest

from tests.db_pg import test_brain_pages_sync_pg as sync_tests

pytestmark = pytest.mark.pg

world = sync_tests.world
_sync = sync_tests._sync


class FakeAuditor:
    def __init__(
        self, *, flag_first: bool = False, repeat_first: bool = False, fail: bool = False, bill: float = 0.0
    ) -> None:
        self.flag_first = flag_first
        self.repeat_first = repeat_first
        self.fail = fail
        self.bill = bill
        self.prompts: list[str] = []
        self.flagged: list[str] = []

    def extract_json(self, prompt, *, max_tokens, json_schema, schema_name, system):
        assert schema_name == "brain_pages_audit"
        self.prompts.append(prompt)
        if self.bill:
            sync_tests._bill("brain_pages_audit", self.bill)
            sync_tests._bill("brain_pages_write", self.bill)
        if self.fail:
            raise RuntimeError("auditor down")
        lines = prompt.splitlines()
        sentences = [json.loads(line) for line in lines[lines.index("Page sentences:") + 1 :]]
        unsupported, repeated = [], []
        if len(self.prompts) == 1 and (self.flag_first or self.repeat_first):
            (unsupported if self.flag_first else repeated).append(sentences[-1]["ref"])
            self.flagged.append(sentences[-1]["text"])
        return {"unsupported": unsupported, "dropped_item_ids": [], "blended": [], "repeated": repeated}


def _repo():
    from src.repositories import brain_pages_repo

    return brain_pages_repo()


def test_audit_stores_findings_and_run_error_rate(world):
    import sqlalchemy as sa

    from src.brain_pages.audit import audit
    from src.db_pg import get_engine

    _sync(world.extractor)
    result = audit(limit=2, extractor=FakeAuditor(flag_first=True))
    assert result["pages"] == 2 and result["pages_with_findings"] == 1 and result["error_rate"] == 0.5
    assert result["unsupported"] == 1 and result["failed"] == 0 and result["claims"] > 0
    open_findings = _repo().open_audit_findings()
    assert len(open_findings) == 1
    (rows,) = open_findings.values()
    assert rows[0]["findings"]["unsupported"] and rows[0]["revision"] >= 1
    with get_engine().connect() as conn:
        run = conn.execute(sa.text("SELECT pages, pages_with_findings, error_rate FROM brain_audit_runs")).one()
    assert (run.pages, run.pages_with_findings, run.error_rate) == (2, 1, 0.5)


def test_page_with_findings_rewritten_next_sync_and_resolved(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    auditor = FakeAuditor(flag_first=True)
    audit(limit=1, extractor=auditor)
    before = len(world.extractor.write_prompts)
    result = _sync(world.extractor)
    assert result["rewritten"] == 1
    (prompt,) = world.extractor.write_prompts[before:]
    assert "Problems to fix:" in prompt and auditor.flagged[0] in prompt.split("Problems to fix:")[1]
    assert _repo().open_audit_findings() == {}
    assert _sync(world.extractor)["rewritten"] == 0


def test_sample_takes_the_least_recently_audited_pages_first(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    first = [c["artifact_id"] for c in _repo().audit_candidates(3)]
    assert len(first) == 3 and first == sorted(first)
    audit(limit=2, extractor=FakeAuditor())
    assert [c["artifact_id"] for c in _repo().audit_candidates(3)][0] == first[2]


def test_failed_page_audit_counts_and_rate_stays_unset(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    first = [c["artifact_id"] for c in _repo().audit_candidates(3)]
    result = audit(limit=2, extractor=FakeAuditor(fail=True))
    assert (result["pages"], result["failed"], result["error_rate"]) == (0, 2, None)
    assert _repo().open_audit_findings() == {}
    assert _repo().audit_candidates(1)[0]["artifact_id"] == first[2]


def test_repeated_only_rewrites_but_keeps_the_error_rate_at_zero(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    result = audit(limit=2, extractor=FakeAuditor(repeat_first=True))
    assert (result["pages"], result["repeated"], result["pages_with_findings"], result["error_rate"]) == (2, 1, 0, 0.0)
    assert len(_repo().open_audit_findings()) == 1
    assert _sync(world.extractor)["rewritten"] == 1
    assert _repo().open_audit_findings() == {}


def test_fallback_pages_are_not_sampled(world, monkeypatch):
    from src.brain_pages.audit import audit

    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 1)
    world.extractor.check_error = True
    _sync(world.extractor)
    world.extractor.check_error = False
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 25)
    _sync(world.extractor)
    fallback = [a for a in sync_tests._page_artifacts() if sync_tests._record(a)["layout"] == "fallback"]
    assert len(fallback) == 1
    candidates = [c["artifact_id"] for c in _repo().audit_candidates(10)]
    assert len(candidates) == 2 and fallback[0] not in candidates
    assert audit(limit=10, extractor=FakeAuditor())["pages"] == 2


def test_page_without_sentences_rotates_to_the_back(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    first = _repo().audit_candidates(3)
    head = first[0]
    _repo().save_page_state(
        head["artifact_id"],
        statements_hash="h",
        published_revision=int(head["revision"]),
        record={"order": [], "sentences": {}, "items": {}},
    )
    auditor = FakeAuditor()
    result = audit(limit=1, extractor=auditor)
    assert result["pages"] == 0 and auditor.prompts == []
    assert _repo().audit_candidates(1)[0]["artifact_id"] == first[1]["artifact_id"]


def test_resolve_closes_only_findings_up_to_the_replaced_revision(world):
    repo = _repo()
    run_id = repo.start_audit_run("m")
    findings = {"unsupported": ["bs_a"], "dropped_item_ids": [], "blended": [], "repeated": []}
    repo.record_page_audit(run_id, "art1", 1, findings, 3, 1)
    repo.record_page_audit(run_id, "art1", 3, findings, 3, 1)
    assert repo.resolve_audits("art1", 2) == 1
    assert [r["revision"] for r in repo.open_audit_findings()["art1"]] == [3]


def test_audit_spend_is_counted_apart_from_the_sync(world):
    from src.brain_pages.audit import audit

    _sync(world.extractor)
    result = audit(limit=1, extractor=FakeAuditor(bill=0.5))
    assert result["spend_usd"] == {"brain_pages_audit": pytest.approx(0.5)}


def test_audit_skipped_when_switch_off(world, monkeypatch):
    from src.brain_pages.audit import audit, run_audit_job

    _sync(world.extractor)
    sync_tests._switches(monkeypatch, brain_pages=False)
    auditor = FakeAuditor()
    assert run_audit_job({}) == {"skipped": "disabled"}
    assert audit(extractor=auditor) == {"skipped": "disabled"}
    assert auditor.prompts == []


def test_job_limit_is_clamped(world, monkeypatch):
    from src.brain_pages import audit as audit_module

    seen: list[int] = []
    monkeypatch.setattr(audit_module, "audit", lambda limit=20, **_: seen.append(limit) or {})
    for payload in ({}, {"limit": 0}, {"limit": 5000}, {"limit": "7"}, {"limit": "x"}):
        audit_module.run_audit_job(payload)
    assert seen == [20, 1, 200, 7, 20]
