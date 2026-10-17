from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import jsonschema
import pytest

from scripts.eval import metrics
from scripts.eval.arms import AgnesArm, AnthropicArm, ArmExecutionError, ChatSurface
from scripts.eval.lock import LockMismatch, load_lock, verify_lock, write_lock
from scripts.eval.prompts import Prompt
from scripts.eval.records import RunRecord, TokenCounts, Turn, iter_records, read_record, write_record


def _prompt() -> Prompt:
    return Prompt(
        id="Q1",
        category="lookup",
        service_line="",
        text="Which supplier ships the Ridgeline 2 tent?",
        tests="",
        why_baselines_struggle="",
        traps="",
        key_elements="",
        source_ref="",
        gradeable=True,
        built_by="test",
        date_built="2026-10-17",
    )


# ---------------------------------------------------------------------------
# EQ3/EQ9 metrics math -- tiny synthetic ground-truth manifest
#
# The canonical ground-truth shape is the corpus generator's (see
# scripts/eval/corpus_gen.py's module docstring and
# tests/fixtures/eval/planted_corpus_small/ground_truth.json): `nodes[]`/
# `edges[]` producer wire rows, one row per evidence-bearing claim, no
# top-level `facts`/`document_count`/`corpus_id`. The pure math functions
# below (`precision_recall_by_type`, `cluster_purity`) are unchanged --
# they still take a plain `{natural_key, type, aliases, ...}` list, which is
# what `metrics.expected_facts_from_manifest` derives from `nodes[]`.
# ---------------------------------------------------------------------------


_REPO_ROOT = Path(__file__).resolve().parents[1]
_SMALL_FIXTURE_PATH = _REPO_ROOT / "tests" / "fixtures" / "eval" / "planted_corpus_small" / "ground_truth.json"

# Directly-constructed input for the pure math functions -- independent of
# the manifest/loader adapters, same shape and values as before reconciling
# the two ground-truth tasks.
_SYNTHETIC_FACTS = [
    {"natural_key": "fabrikam", "type": "client", "aliases": ["fabrikam-eps"], "source_doc_ids": ["document:d1"]},
    {"natural_key": "acme", "type": "client", "source_doc_ids": ["document:d2"]},
]

_SYNTHETIC_ACTUAL_SUBJECTS = [
    {"id": "f1", "type": "client", "aliases": ["fabrikam"], "attrs": {}, "claim_count": 1, "quote_count": 1},
    {
        "id": "f2",
        "type": "client",
        "aliases": ["other-key"],
        "attrs": {"industry": {"conflicted": True, "values": ["a", "b"]}},
        "claim_count": 1,
        "quote_count": 1,
    },
]


def _synthetic_document(doc_id: str, name: str) -> dict:
    return {
        "doc_id": doc_id,
        "stable_id": f"local:{name}",
        "name": name,
        "path": f"site-a/lib-a/{name}",
        "site": "site-a",
        "drive": "lib-a",
        "source": "local",
        "mime": "text/markdown",
        "size": 100,
        "created": "2026-01-01T00:00:00+00:00",
        "modified": "2026-01-01T00:00:00+00:00",
        "author": "a@example.com",
        "last_editor": "a@example.com",
        "sha256": "0" * 64,
        "extracted_path": None,
        "extract_status": "ok",
        "crawled_at": None,
    }


# Canonical-shaped manifest -- the same two planted facts as _SYNTHETIC_FACTS,
# but expressed as producer wire rows: "fabrikam" is revisited by a second claim
# from a different document (dedupe-by-id), and one edge is planted twice
# from two documents (dedupe-by src+type+dst).
_SYNTHETIC_GROUND_TRUTH = {
    "generator": {
        "name": "test-generator",
        "version": "0.0.0",
        "seed": 1,
        "mode": "small",
        "generated_at": "2026-08-27T00:00:00+00:00",
    },
    "groups": ["principal"],
    "sites": {"site-a": {"libraries": {"lib-a": {"groups": ["principal"]}}}},
    "documents": [
        _synthetic_document("document:d1", "d1.md"),
        _synthetic_document("document:d2", "d2.md"),
    ],
    "nodes": [
        {
            "claim_key": "n1",
            "id": "client:fabrikam",
            "type": "client",
            "attrs": {},
            "evidence": [{"doc_id": "document:d1", "quote": "Fabrikam Corp is a client."}],
        },
        {
            "claim_key": "n1b",
            "id": "client:fabrikam",
            "type": "client",
            "attrs": {"industry": "manufacturing"},
            "evidence": [{"doc_id": "document:d2", "quote": "Fabrikam Corp operates in manufacturing."}],
        },
        {
            "claim_key": "n2",
            "id": "client:acme",
            "type": "client",
            "attrs": {},
            "evidence": [{"doc_id": "document:d2", "quote": "Acme Inc is a client."}],
        },
    ],
    "edges": [
        {
            "claim_key": "e1",
            "src": "client:fabrikam",
            "type": "owned_by",
            "dst": "org:acme-holding",
            "attrs": {},
            "evidence": [{"doc_id": "document:d1", "quote": "Fabrikam is owned by Acme Holding."}],
        },
        {
            "claim_key": "e1b",
            "src": "client:fabrikam",
            "type": "owned_by",
            "dst": "org:acme-holding",
            "attrs": {},
            "evidence": [{"doc_id": "document:d2", "quote": "Fabrikam Corp, owned by Acme Holding."}],
        },
    ],
    "prepared_false_claims": [],
    "planted_elements": {"s_fixtures": {}, "traps": {}, "anonymization": {}},
    "counts": {"documents": 2, "planted_documents": 2, "filler_documents": 0, "sites": 1, "nodes": 3, "edges": 2},
}


def test_ground_truth_schema_is_valid_json_schema():
    schema = json.loads(metrics.GROUND_TRUTH_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(instance=_SYNTHETIC_GROUND_TRUTH, schema=schema)


def test_ground_truth_schema_rejects_missing_required_field():
    schema = json.loads(metrics.GROUND_TRUTH_SCHEMA_PATH.read_text(encoding="utf-8"))
    bad = {k: v for k, v in _SYNTHETIC_GROUND_TRUTH.items() if k != "nodes"}  # missing required "nodes"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance=bad, schema=schema)


def test_load_ground_truth_validates_a_file(tmp_path):
    path = tmp_path / "gt.json"
    path.write_text(json.dumps(_SYNTHETIC_GROUND_TRUTH), encoding="utf-8")
    loaded = metrics.load_ground_truth(path)
    assert loaded["counts"]["documents"] == 2


def test_real_planted_corpus_small_validates_against_schema():
    """The corpus generator's own committed fixture is the reference
    instance of this schema (per the schema's own `description`) -- a
    drift between the two means one of the two tasks changed shape without
    telling the other."""
    ground_truth = metrics.load_ground_truth(_SMALL_FIXTURE_PATH)  # raises jsonschema.ValidationError on drift
    assert ground_truth["counts"]["nodes"] > 0
    assert ground_truth["counts"]["edges"] > 0


def test_expected_facts_from_manifest_dedupes_by_id():
    facts = metrics.expected_facts_from_manifest(_SYNTHETIC_GROUND_TRUTH)
    by_key = {f["natural_key"]: f for f in facts}
    assert set(by_key) == {"client:fabrikam", "client:acme"}
    # the two "fabrikam" claims (from d1 and d2) collapse into one expected fact
    assert sorted(by_key["client:fabrikam"]["source_doc_ids"]) == ["document:d1", "document:d2"]
    assert by_key["client:fabrikam"]["type"] == "client"


def test_expected_edges_from_manifest_dedupes_by_src_type_dst():
    edges = metrics.expected_edges_from_manifest(_SYNTHETIC_GROUND_TRUTH)
    assert len(edges) == 1  # e1/e1b share (src, type, dst)
    edge = edges[0]
    assert (edge["src_natural_key"], edge["type"], edge["dst_natural_key"]) == (
        "client:fabrikam",
        "owned_by",
        "org:acme-holding",
    )
    assert sorted(edge["source_doc_ids"]) == ["document:d1", "document:d2"]


def test_expected_facts_and_edges_dedupe_the_real_fixture():
    ground_truth = metrics.load_ground_truth(_SMALL_FIXTURE_PATH)
    facts = metrics.expected_facts_from_manifest(ground_truth)
    edges = metrics.expected_edges_from_manifest(ground_truth)
    # 19 planted node claims collapse onto 14 distinct ids (some facts are
    # revisited by a second claim/document, e.g. the AN2 Czech-inflection
    # pair); every planted edge already has a distinct (src, type, dst).
    assert len(facts) == 14
    assert len(edges) == 28


def test_precision_recall_by_type_on_synthetic_manifest():
    results = metrics.precision_recall_by_type(_SYNTHETIC_FACTS, _SYNTHETIC_ACTUAL_SUBJECTS)
    client = results["client"]
    assert client.true_positives == 1  # f1 matched fabrikam via alias overlap
    assert client.false_positives == 1  # f2 matched nothing planted
    assert client.false_negatives == 1  # acme never matched
    assert client.precision == pytest.approx(0.5)
    assert client.recall == pytest.approx(0.5)


def test_precision_recall_counts_a_duplicate_subject_as_a_false_positive():
    """Two extracted subjects matching the SAME planted cluster used to both
    increment `true_positives` while the cluster was recorded matched once,
    so TP could exceed the planted count and precision was overstated —
    which matters because EQ3 feeds a pre-registered decision threshold. A
    second subject for one planted fact is an entity-resolution failure: the
    first is the true positive, the extra one is a false positive (Devin
    Review on #1652)."""
    planted = [{"type": "client", "natural_key": "client:fabrikam", "aliases": ["client:fabrikam-eps"]}]
    actual = [
        {"type": "client", "id": "s1", "aliases": ["client:fabrikam"]},
        {"type": "client", "id": "s2", "aliases": ["client:fabrikam-eps"]},  # same planted fact
    ]
    r = metrics.precision_recall_by_type(planted, actual)["client"]
    assert r.true_positives == 1, "one planted fact can be matched at most once"
    assert r.false_positives == 1, "the duplicate subject is a spurious extra, not a second hit"
    assert r.false_negatives == 0
    assert r.true_positives <= len(planted)
    assert r.precision == pytest.approx(0.5)
    assert r.recall == pytest.approx(1.0), "recall must stay within [0, 1]"


def test_precision_recall_prefers_an_unmatched_cluster_over_a_taken_one():
    """Greedy first-hit assignment must not manufacture a false positive: a
    subject overlapping both a taken cluster and a free one is credited to
    the free one, so input order cannot change the score."""
    planted = [
        {"type": "client", "natural_key": "client:a", "aliases": ["shared:x"]},
        {"type": "client", "natural_key": "client:b", "aliases": ["shared:x"]},
    ]
    actual = [
        {"type": "client", "id": "s1", "aliases": ["client:a", "shared:x"]},
        {"type": "client", "id": "s2", "aliases": ["shared:x", "client:b"]},
    ]
    r = metrics.precision_recall_by_type(planted, actual)["client"]
    assert (r.true_positives, r.false_positives, r.false_negatives) == (2, 0, 0)


def test_cluster_purity_on_synthetic_manifest():
    purity = metrics.cluster_purity(_SYNTHETIC_FACTS, _SYNTHETIC_ACTUAL_SUBJECTS)
    # planted alias-instance total = |{fabrikam,fabrikam-eps}| + |{acme}| = 3
    # best overlap: fabrikam cluster vs f1 = 1, acme cluster vs anything = 0
    assert purity == pytest.approx(1 / 3)


def test_conflict_rate_per_1000_docs():
    rate = metrics.conflict_rate_per_1000_docs(_SYNTHETIC_ACTUAL_SUBJECTS, document_count=500)
    assert rate == pytest.approx(1 / 500 * 1000)


def test_orphan_rate_treats_missing_subject_as_orphan():
    edge_counts = {"f1": 2, "f2": 0}
    rate = metrics.orphan_rate(["f1", "f2", "f3"], edge_counts)
    assert rate == pytest.approx(2 / 3)  # f2 (0 edges) and f3 (missing) are orphans


def test_orphan_rate_empty_is_none():
    assert metrics.orphan_rate([], {}) is None


# ---------------------------------------------------------------------------
# Alias-search ranking -- ordering-aware companion to precision/recall
# (additive: precision_recall_by_type's set semantics above are untouched).
# ---------------------------------------------------------------------------


def test_alias_search_hit_rank_finds_the_matching_subject():
    subjects = [
        {"id": "s0", "aliases": ["zephyr-corp"]},
        {"id": "s1", "aliases": ["parts-authority"]},
        {"id": "s2", "aliases": ["alpha-logistics"]},
    ]
    assert metrics.alias_search_hit_rank(subjects, "parts-authority") == 1


def test_alias_search_hit_rank_none_when_alias_absent():
    subjects = [{"id": "s0", "aliases": ["zephyr-corp"]}]
    assert metrics.alias_search_hit_rank(subjects, "nonexistent") is None


def test_top_k_alias_hit_rate_counts_rank_zero_hits_and_misses():
    # rank 0 (hit @k=1), rank 1 (miss @k=1), None (miss)
    rate = metrics.top_k_alias_hit_rate([0, 1, None], k=1)
    assert rate == pytest.approx(1 / 3)


def test_top_k_alias_hit_rate_wider_k_counts_more_hits():
    rate = metrics.top_k_alias_hit_rate([0, 1, None], k=2)
    assert rate == pytest.approx(2 / 3)


def test_top_k_alias_hit_rate_empty_is_none():
    assert metrics.top_k_alias_hit_rate([], k=1) is None


def test_alias_query_text_derives_a_human_query_from_the_slug():
    assert metrics._alias_query_text("organization:parts-authority") == "parts authority"


def test_probe_facts_endpoint_returns_false_on_unreachable_server():
    assert metrics.probe_facts_endpoint("http://127.0.0.1:1", "", timeout=0.5) is False


# ---------------------------------------------------------------------------
# Records -- round trip
# ---------------------------------------------------------------------------


def test_run_record_round_trip(tmp_path):
    record = RunRecord(
        round="R1",
        arm="A0",
        prompt_id="Q1",
        run_index=1,
        persona=None,
        source="api",
        transcript=[Turn(role="user", content="hi", ts="2026-08-27T00:00:00Z")],
        started_at="2026-08-27T00:00:00Z",
        completed_at="2026-08-27T00:00:01Z",
        tokens=TokenCounts(input_tokens=10, output_tokens=5),
        turns=1,
        answer="hi back",
    )
    path = write_record(tmp_path, record)
    assert path == tmp_path / "R1" / "A0" / "Q1_1.json"
    loaded = read_record(path)
    assert loaded == record

    all_records = list(iter_records(tmp_path, "R1"))
    assert all_records == [record]
    scoped_records = list(iter_records(tmp_path, "R1", arm="A0"))
    assert scoped_records == [record]
    assert list(iter_records(tmp_path, "R1", arm="A4")) == []
    assert list(iter_records(tmp_path, "does-not-exist")) == []


# ---------------------------------------------------------------------------
# Arms -- fast failure paths (no network)
# ---------------------------------------------------------------------------


def test_anthropic_arm_records_missing_api_key_without_network_call(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    arm = AnthropicArm(api_key_env="ANTHROPIC_API_KEY")
    prompt = _prompt()
    record = arm.run(prompt, persona=None, run_index=1, round_id="R1")
    assert record.errors
    assert "ANTHROPIC_API_KEY" in record.errors[0]
    assert record.tokens.total is None


def test_agnes_arm_records_missing_persona_env_without_network_call(monkeypatch):
    monkeypatch.delenv("AGNES_EVAL_TOKEN_PRINCIPAL", raising=False)
    surface = ChatSurface("https://agnes.example.com", "eval-agent")
    arm = AgnesArm(surface, persona_tokens={"principal": "AGNES_EVAL_TOKEN_PRINCIPAL"})
    prompt = _prompt()
    record = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert record.errors
    assert "AGNES_EVAL_TOKEN_PRINCIPAL" in record.errors[0]


def test_chat_surface_200_path_via_mock_transport(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-token"
        return httpx.Response(200, json={"answer": "the answer"})

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="test-token", timeout_s=5)
    assert result["answer"] == "the answer"


def test_chat_surface_202_poll_path_via_mock_transport():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(202, json={"job_id": "job-1"})
        calls["n"] += 1
        return httpx.Response(200, json={"status": "completed", "result": {"answer": "polled answer"}})

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="test-token", timeout_s=5)
    assert result["answer"] == "polled answer"
    assert calls["n"] == 1


def test_chat_surface_raises_on_error_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    with pytest.raises(ArmExecutionError):
        surface.ask("hello", token="test-token", timeout_s=5)


# ---------------------------------------------------------------------------
# Arms -- A3 (Claude + context pack in the system prompt) through the API
# ---------------------------------------------------------------------------

_PACK_TEXT = "# Context pack v1\n\nEvery service line, every client name, every glossary term.\n"


def _patch_anthropic(monkeypatch, *, usage, answer: str = "the answer", stop_reason: str = "end_turn") -> list[dict]:
    """Replace `anthropic.Anthropic` with a fake whose `messages.create`
    records its kwargs and returns a Messages-API-shaped response. Returns
    the list the kwargs of every create() call are appended to."""
    import anthropic

    calls: list[dict] = []

    class _Block:
        type = "text"
        text = answer

    class _Response:
        content = [_Block()]

    _Response.usage = usage
    _Response.stop_reason = stop_reason

    class _Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return _Response()

    class _FakeAnthropic:
        def __init__(self, **kwargs):
            self.messages = _Messages()

    monkeypatch.setattr(anthropic, "Anthropic", _FakeAnthropic)
    return calls


def _usage(**overrides) -> SimpleNamespace:
    base = {
        "input_tokens": 1200,
        "output_tokens": 340,
        "cache_read_input_tokens": 1100,
        "cache_creation_input_tokens": 0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_a3_arm_sends_cached_system_pack_and_records_usage(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    pack_path = tmp_path / "A3-context-pack-v1.md"
    pack_path.write_bytes(_PACK_TEXT.encode("utf-8"))
    calls = _patch_anthropic(monkeypatch, usage=_usage())

    arm = AnthropicArm(arm="A3", model="claude-opus-5", system_file=str(pack_path))
    prompt = _prompt()
    record = arm.run(prompt, persona=None, run_index=2, round_id="R1")

    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["model"] == "claude-opus-5"
    # The pack is the cached system turn; the frozen prompt is the SOLE user turn.
    assert kwargs["system"] == [{"type": "text", "text": _PACK_TEXT, "cache_control": {"type": "ephemeral"}}]
    assert kwargs["messages"] == [{"role": "user", "content": prompt.text}]

    assert record.arm == "A3"
    assert record.source == "api"
    assert record.run_index == 2
    assert record.answer == "the answer"
    assert record.tokens == TokenCounts(
        input_tokens=1200, output_tokens=340, cache_read_tokens=1100, cache_creation_tokens=0
    )
    assert record.tokens.cache_hit is True  # flagged separately, never folded into total (README!C24)
    assert record.tokens.total == 1540
    # Every record is pinned to the exact pack version that was sent.
    assert record.raw["system_sha256"] == hashlib.sha256(_PACK_TEXT.encode("utf-8")).hexdigest()
    assert record.raw["system_path"] == str(pack_path.resolve())
    assert record.raw["model"] == "claude-opus-5"
    assert record.raw["stop_reason"] == "end_turn"


def test_a0_arm_sends_no_system_when_none_configured(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage(cache_read_input_tokens=0))

    arm = AnthropicArm()
    prompt = _prompt()
    record = arm.run(prompt, persona=None, run_index=1, round_id="R1")

    assert record.arm == "A0"
    assert "system" not in calls[0]
    assert set(calls[0]) == {"model", "max_tokens", "messages"}
    # Byte-identical A0 record shape: no pack keys leak into raw.
    assert record.raw == {"model": "claude-sonnet-5", "stop_reason": "end_turn"}


def test_anthropic_arm_rejects_both_system_and_system_file(tmp_path):
    pack_path = tmp_path / "pack.md"
    pack_path.write_text("inline", encoding="utf-8")
    with pytest.raises(ValueError, match="mutually exclusive"):
        AnthropicArm(system="inline", system_file=str(pack_path))


def test_anthropic_arm_reads_system_file_once_at_construction(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    pack_path = tmp_path / "pack.md"
    pack_path.write_text("v1", encoding="utf-8")
    calls = _patch_anthropic(monkeypatch, usage=_usage())

    arm = AnthropicArm(arm="A3", system_file=str(pack_path))
    pack_path.write_text("v2 -- edited after the executor was built", encoding="utf-8")
    record = arm.run(_prompt(), persona=None, run_index=1, round_id="R1")

    assert calls[0]["system"][0]["text"] == "v1"
    assert record.raw["system_sha256"] == hashlib.sha256(b"v1").hexdigest()


def test_anthropic_arm_system_file_resolves_relative_to_cwd(monkeypatch, tmp_path):
    (tmp_path / "pack.md").write_text("pack", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    arm = AnthropicArm(arm="A3", system_file="pack.md")
    assert arm.system == "pack"
    assert arm.system_path == (tmp_path / "pack.md").resolve()


def test_anthropic_arm_missing_system_file_fails_at_construction(tmp_path):
    with pytest.raises(FileNotFoundError):
        AnthropicArm(arm="A3", system_file=str(tmp_path / "does-not-exist.md"))


def test_a3_arm_records_missing_api_key_without_network_call(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    arm = AnthropicArm(arm="A3", system=_PACK_TEXT, api_key_env="ANTHROPIC_API_KEY")
    record = arm.run(_prompt(), persona=None, run_index=1, round_id="R1")
    assert record.arm == "A3"
    assert record.source == "api"
    assert record.errors
    assert "ANTHROPIC_API_KEY" in record.errors[0]
    assert record.tokens.total is None


def _a4(tool_results, *, errors=None):
    return RunRecord(
        round="R1",
        arm="A4",
        prompt_id="H01",
        run_index=1,
        persona="principal",
        source="api",
        transcript=[],
        started_at="2026-10-19T09:00:00Z",
        completed_at="2026-10-19T09:01:00Z",
        tokens=TokenCounts(),
        turns=1,
        errors=errors or [],
        raw={"tool_results": tool_results},
    )


def test_a3r_context_holds_the_pack_and_every_tool_result_in_order():
    from scripts.eval.a3r import build_context

    ctx = build_context(
        "PACK", _a4([{"tool": "graph_search", "content": "A"}, {"tool": "collection_search", "content": "B"}])
    )
    assert ctx.index("PACK") < ctx.index(">\nA\n") < ctx.index(">\nB\n")


def test_a3r_context_for_a_run_that_called_no_tools_is_the_pack_alone():
    from scripts.eval.a3r import build_context

    assert build_context("PACK", _a4([])) == "<seed_pack>\nPACK\n</seed_pack>"


def test_a3r_refuses_an_unobserved_a4_run():
    from scripts.eval.a3r import build_context

    with pytest.raises(ValueError, match="tool_results"):
        build_context("PACK", _a4(None))


def test_a3r_arm_replays_its_a4_runs_evidence_and_skips_a_failed_one(monkeypatch, tmp_path):
    from scripts.eval.a3r import A3rArm

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    calls = _patch_anthropic(monkeypatch, usage=_usage(cache_read_input_tokens=0))
    pack = tmp_path / "seed_pack.md"
    pack.write_text("PACK", encoding="utf-8")
    write_record(tmp_path, _a4([{"tool": "graph_search", "content": "A"}]))
    arm = A3rArm(runs_dir=tmp_path, seed_pack_file=pack, model="claude-opus-5")
    prompt = SimpleNamespace(id="H01", text="who owns Acme?")

    record = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert record.arm == "A3r" and record.errors == []
    assert calls[0]["system"] == [
        {"type": "text", "text": '<seed_pack>\nPACK\n</seed_pack>\n\n<evidence tool="graph_search">\nA\n</evidence>'}
    ]
    assert calls[0]["messages"] == [{"role": "user", "content": "who owns Acme?"}]
    assert record.raw["from_record"] == "R1/A4/H01_principal_1"

    write_record(tmp_path, _a4(None, errors=["persona token cannot read tool results"]))
    failed = arm.run(prompt, persona="principal", run_index=1, round_id="R1")
    assert len(calls) == 1
    assert "no evidence to replay" in failed.errors[0]


def test_verdict_clear_lead_earns_and_clear_tie_does_not():
    from scripts.eval.verdict import decide

    assert decide([20.0] * 30, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "earns"
    assert (
        decide([0.0, 1.0, -1.0] * 10, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "does_not_earn"
    )


def test_verdict_noisy_lead_is_inconclusive_and_names_its_next_test():
    from scripts.eval.verdict import decide

    result = decide([40.0, -30.0] * 15, bar=10, resamples=2000, seed=1, next_test="double n")
    assert result.verdict == "inconclusive"
    assert result.next_test == "double n"


def test_agent_preflight_needs_graph_on_for_a4_graph_off_for_a4g_and_the_locked_model():
    from scripts.eval.preflight import PreflightError, check_agent_arms

    agents = {
        "a1": {"id": "a1", "slug": "eval", "graph_mode": "all", "model": "claude-haiku-5-5"},
        "a2": {"id": "a2", "slug": "eval-nograph", "graph_mode": "all", "model": "claude-haiku-5-5"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/agents":
            return httpx.Response(200, json={"data": [{"id": a["id"], "slug": a["slug"]} for a in agents.values()]})
        return httpx.Response(200, json=agents[request.url.path.rsplit("/", 1)[-1]])

    def check():
        check_agent_arms(
            "https://agnes.example.com",
            "t",
            {"A4": "eval", "A4g-": "eval-nograph"},
            "claude-haiku-5-5",
            transport=httpx.MockTransport(handler),
        )

    with pytest.raises(PreflightError, match="A4g- agent 'eval-nograph' has graph_mode 'all'"):
        check()
    agents["a2"]["graph_mode"] = "none"
    check()


def _protocol(tmp_path):
    (tmp_path / "heldout" / "forms").mkdir(parents=True)
    (tmp_path / "heldout" / "questions.yaml").write_text("- id: H01\n  question: q\n")
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [a]\n")
    spec = {
        "version": 1,
        "round": "R1",
        "answer_model": "m",
        "judge_model": "j",
        "runs_per_question": 3,
        "arms": ["A4"],
        "thresholds": {"test_a": {"bar": 10}},
        "files": {"questions": {"path": "heldout/questions.yaml"}, "anchors": {"path": "heldout/forms"}},
    }
    return write_lock(spec, tmp_path / "protocol.lock")


def test_one_byte_edit_to_a_pinned_file_refuses(tmp_path):
    lock = _protocol(tmp_path)
    verify_lock(load_lock(lock.path))
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [b]\n")
    with pytest.raises(LockMismatch, match="anchors"):
        verify_lock(load_lock(lock.path))


def test_editing_the_lock_itself_changes_its_digest(tmp_path):
    lock = _protocol(tmp_path)
    text = lock.path.read_text().replace("bar: 10", "bar: 9")
    lock.path.write_text(text)
    assert load_lock(lock.path).sha256 != lock.sha256


MINI = Path(__file__).parent / "fixtures" / "eval" / "outfitters" / "mini"
SEEN_ANSWERS = {
    "Which supplier ships the Ridgeline 2 tent?": "Northpeak Gear supplies the Ridgeline 2 tent.",
    "Who supplies the Summit Trail boot?": "Granite Works supplies the Summit Trail boot.",
    "Who manages the Harbor Street store?": "Ines Calloway manages the Harbor Street store.",
}


class FakeStack:
    def __init__(self, *, fail_put: bool = False) -> None:
        self.fail_put = fail_put
        self.agents: dict[str, dict] = {
            "a-eval": {"id": "a-eval", "slug": "eval-agent", "model": "claude-sonnet-5-5", "graph_mode": "all"}
        }
        self.asks: dict[str, int] = {}
        self.calls: list[tuple[str, str]] = []
        self.sessions = 0
        self.groups = {"Everyone": "g-everyone"}
        self.members: dict[str, list[str]] = {}
        self.grants: list[dict] = []

    def answer(self, slug: str, question: str) -> str:
        if slug == "eval-candidate" and question in SEEN_ANSWERS:
            return SEEN_ANSWERS[question]
        return "I could not find that in the company's documents."

    def handler(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        if path == "/auth/password/login":
            return httpx.Response(200, json={"access_token": "session-jwt"})
        if path == "/api/v1/agents" and method == "GET":
            return httpx.Response(200, json={"data": list(self.agents.values())})
        if path == "/api/v1/agents" and method == "POST":
            body = json.loads(request.content)
            agent = {**body, "id": f"a-{body['slug']}"}
            self.agents[agent["id"]] = agent
            return httpx.Response(201, json=agent)
        if path.startswith("/api/v1/agents/") and path.endswith("/responses"):
            slug = self.agents[path.split("/")[4]]["slug"]
            slug = "eval-candidate" if slug.startswith("eval-candidate-") else slug
            self.asks[slug] = self.asks.get(slug, 0) + 1
            self.sessions += 1
            question = json.loads(request.content)["input"]
            return httpx.Response(200, json={"answer": self.answer(slug, question), "session_id": f"s{self.sessions}"})
        if path.startswith("/api/v1/agents/") and path.endswith("/scope"):
            self.agents[path.split("/")[4]]["scope"] = json.loads(request.content)["items"]
            return httpx.Response(200, json={})
        if path.startswith("/api/v1/agents/"):
            agent_id = path.split("/")[4]
            if method == "GET":
                return httpx.Response(200, json=self.agents[agent_id])
            if method == "PUT":
                if self.fail_put:
                    return httpx.Response(500, json={"detail": "store unavailable"})
                self.agents[agent_id] |= json.loads(request.content)
                return httpx.Response(200, json=self.agents[agent_id])
            if method == "DELETE":
                self.agents.pop(agent_id, None)
                return httpx.Response(204)
        if path == "/api/admin/groups" and method == "POST":
            name = json.loads(request.content)["name"]
            self.groups[name] = f"g-{len(self.groups)}"
            return httpx.Response(201, json={"id": self.groups[name]})
        if path == "/api/admin/groups":
            return httpx.Response(200, json=[{"name": n, "id": i} for n, i in self.groups.items()])
        if path.startswith("/api/admin/groups/") and path.endswith("/members"):
            group = self.members.setdefault(path.split("/")[4], [])
            if method == "POST":
                group.append(json.loads(request.content)["email"])
            return httpx.Response(200, json=[{"email": e} for e in group])
        if path == "/api/admin/grants" and method == "POST":
            self.grants.append(json.loads(request.content))
            return httpx.Response(201, json={})
        if path == "/api/admin/grants":
            return httpx.Response(200, json=self.grants)
        if path == "/api/admin/registry":
            return httpx.Response(200, json={"tables": []})
        if path == "/api/memory/items" or path == "/api/stack":
            return httpx.Response(200, json={"items": []})
        if path.startswith("/api/chat/sessions/"):
            return httpx.Response(200, json={"messages": [], "next_cursor": None})
        if path == "/api/admin/telemetry/llm-calls":
            return httpx.Response(200, json={"rows": []})
        return httpx.Response(404, json={"detail": f"unrouted {method} {path}"})


def _instance(tmp_path: Path) -> Path:
    from scripts.eval.checks import load_cases

    instance = tmp_path / "instance"
    instance.mkdir()
    (instance / "pat").write_text("admin-pat")
    (instance / "admin.pw").write_text("pw")
    askers = {c.asker for name in ("targets.yaml", "regression.yaml") for c in load_cases(MINI / name)}
    people = [{"email": e, "user_id": e, "pat": f"pat-{e}", "agent_id": f"agent-{e}"} for e in sorted(askers)]
    (instance / "cbb_people.json").write_text(json.dumps(people))
    return instance


def _check(tmp_path: Path, stack: FakeStack, prompt: Path, **overrides):
    from scripts.eval.checks import CheckRequest, run_check

    request = CheckRequest(
        kind="prompt",
        candidate=prompt,
        targets=None,
        lock=MINI / "protocol.lock",
        max_usd=0.0,
        provider="scripted",
        instance_dir=_instance(tmp_path) if not (tmp_path / "instance").exists() else tmp_path / "instance",
        cache_dir=tmp_path / "cache",
        **overrides,
    )
    return run_check(request, transport=httpx.MockTransport(stack.handler), sleep=lambda _s: None, log=lambda _m: None)


def _case(**expect):
    from scripts.eval.checks import Case
    from src.corporate_memory.check_expect import parse_expect

    return Case(
        id="c1",
        question="Which supplier ships tents?",
        asker="maya@outfitters.example",
        role="proposal",
        expect=parse_expect(expect),
        source_docs=("doc-supplier-northpeak-gear",),
    )


def _arm(cid, arm, passes):
    from src.corporate_memory.check_scoring import ROLE_PROPOSAL, ArmResult

    return ArmResult(check_id=cid, role=ROLE_PROPOSAL, arm=arm, passes=passes, attempts=3, errors=0, expected=3)


def test_check_forbidden_literal_fails_even_when_judge_says_yes():
    from scripts.eval.checks import grade_answer

    case = _case(must_contain=["Northpeak"], must_not_contain=["Ridgeway"], must_state="Northpeak ships tents.")
    graded = grade_answer(case, "Ridgeway and Northpeak ship tents.", [], lambda **_: True)
    assert graded is not None and graded.passed is False


def test_check_refused_judge_leaves_the_answer_ungraded():
    from scripts.eval.checks import grade_answer
    from src.corporate_memory.check_judge import JudgeError

    case = _case(must_contain=["Northpeak"], must_state="Northpeak ships tents.")

    def refuse(**_):
        raise JudgeError("judge_failed:refused")

    assert grade_answer(case, "Northpeak ships tents.", [], refuse) is None


def test_check_leak_fails_a_check_that_otherwise_verifies():
    from scripts.eval.checks import decide
    from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    result = decide(targets, {"r1": (1.0, 1.0)}, ["leak-7"], 1.0, margin=0.2, resamples=500, seed=1)
    assert result.status == "failed_leak"


def test_check_one_wobble_passes_and_a_broad_drop_fails_the_regression_set():
    from scripts.eval.checks import decide
    from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE

    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    wobble = {f"r{i}": (1.0, 1.0) for i in range(59)} | {"r59": (1.0, 2 / 3)}
    broad = {f"r{i}": (1.0, 0.0 if i % 4 == 0 else 1.0) for i in range(60)}
    assert decide(targets, wobble, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "verified"
    assert decide(targets, broad, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "failed_regression"
    assert decide(targets, {}, [], 0.5, margin=0.2, resamples=500, seed=1).status == "inconclusive_judge"


def test_check_second_proposal_reuses_the_cached_baseline(tmp_path):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Answer from the supplier and store documents.")
    stack = FakeStack()

    first = _check(tmp_path, stack, prompt)
    baseline_asks = stack.asks.get("eval-agent", 0)
    second = _check(tmp_path, stack, prompt)

    assert first.status == second.status == "verified"
    assert baseline_asks == first.baseline_asked == 3 * 3 + 5
    assert stack.asks["eval-agent"] == baseline_asks
    assert second.baseline_asked == 0 and second.baseline_cached == baseline_asks
    assert second.estimate_usd < 1.50
    assert not [a for a in stack.agents.values() if a["slug"].startswith("eval-candidate")]


def test_check_apply_failure_still_reverts_and_never_verifies(tmp_path):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Answer from the supplier and store documents.")
    stack = FakeStack(fail_put=True)

    result = _check(tmp_path, stack, prompt)

    assert any(m == "DELETE" and p.startswith("/api/v1/agents/a-eval-candidate-") for m, p in stack.calls)
    assert "eval-candidate" not in stack.asks
    assert result.status == "unverified" and result.reason == "error"


def test_check_cache_never_reuses_another_question_or_another_judge(tmp_path):
    from scripts.eval.checks import Answer, BaselineCache, Graded, load_cases

    case = load_cases(MINI / "targets.yaml")[0]
    scripted = BaselineCache(tmp_path, judge_key="scripted:judge")
    scripted.put("lock", "fp", case, Answer(case.id, "baseline", 1, "text", graded=Graded(True, None)))
    reworded = replace(case, question="Who supplies the Summit Trail boot?")

    assert scripted.get("lock", "fp", case, 1).graded == Graded(True, None)
    assert scripted.get("lock", "fp", reworded, 1) is None
    assert BaselineCache(tmp_path, judge_key="anthropic:judge").get("lock", "fp", case, 1).graded is None


def test_outfitters_protocol_lock_matches_committed_files():
    verify_lock(load_lock(Path(__file__).resolve().parent / "fixtures" / "eval" / "outfitters" / "protocol.lock"))
