"""The jev adapter: a judge stage wrapped around a base arm.

A fake TypeSafe client stands in for the real one, and question-building is
stubbed, so these run without the SDK -- which is deliberately not a dev
dependency (it pulls in httpx2, which Starlette's TestClient would pick up).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

import pytest

from scripts.bench_extraction.adapters import jev as adapter_mod
from scripts.bench_extraction.adapters.jev import JevAdapter, default_client
from scripts.bench_extraction.arms.base import ArmResult, merge
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.errors import BenchError
from scripts.bench_extraction.stages import jev as J


def _doc(doc_id: str, text: str) -> Document:
    return Document(
        doc_id=doc_id, stable_id="", name=f"{doc_id}.md", path=f"{doc_id}.md", text=text, chunk_texts=[text]
    )


def _node(nid: str, name: str, doc_id: str, typ: str = "client") -> dict:
    return {"id": nid, "type": typ, "attrs": {"name": name}, "evidence": [{"doc_id": doc_id, "quote": name}]}


def _edge(src: str, rel: str, dst: str, doc_id: str | None) -> dict:
    return {"src": src, "type": rel, "dst": dst, "evidence": [{"doc_id": doc_id, "quote": "q"}] if doc_id else []}


@dataclass
class _FakeBase:
    """A base arm returning a fixed result per document."""

    by_doc: dict[str, ArmResult]
    name: str = "base"

    def run(self, doc: Document) -> ArmResult:
        return self.by_doc[doc.doc_id]


@dataclass
class _FakeClient:
    """Answers like TypeSafe does: gate questions by claim text, adjudication by names."""

    supported: dict[str, float] = field(default_factory=dict)
    same: dict[frozenset, float] = field(default_factory=dict)
    calls: list = field(default_factory=list)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def system_one(self, state, questions, model=None):
        self.calls.append((state, model))
        if "supported" in questions:
            p = self.supported.get(state["claim"], 0.5)
            answers = {"supported": {"noul": p}, "status": {"choice": "asserted", "probabilities": {}}}
        else:
            key = frozenset((state["entity_a"]["name"], state["entity_b"]["name"]))
            answers = {"same_entity": {"score": 2 * self.same.get(key, 0.0), "legend": {}, "probabilities": {}}}
        return _Res({"model": model, "usage": {"input_tokens": 10, "output_tokens": 1}, "answers": answers})


@dataclass
class _Res:
    body: dict

    def model_dump(self, mode="json"):
        return self.body


@pytest.fixture(autouse=True)
def _no_sdk_needed(monkeypatch):
    """Question objects come from the SDK; the fake client only reads their keys."""
    monkeypatch.setattr(J, "gate_questions", lambda: {"supported": None, "status": None})
    monkeypatch.setattr(J, "adjudication_questions", lambda: {"same_entity": None})


def _adapter(base, client, **kw) -> JevAdapter:
    return JevAdapter(base=base, name="t", client_factory=lambda: client, **kw)


def test_gate_drops_what_the_cited_document_does_not_state():
    doc = _doc("d1", "Acme is owned by Redwater.")
    base = _FakeBase(
        {
            "d1": ArmResult(
                nodes=[
                    _node("c:acme", "Acme", "d1"),
                    _node("s:redwater", "Redwater", "d1", "sponsor"),
                    _node("s:meridian", "Meridian", "d1", "sponsor"),
                ],
                edges=[
                    _edge("c:acme", "owned_by", "s:redwater", "d1"),
                    _edge("c:acme", "owned_by", "s:meridian", "d1"),
                ],
                input_tokens=100,
            )
        }
    )
    client = _FakeClient(supported={"Acme is owned by Redwater": 0.99, "Acme is owned by Meridian": 0.01})
    out = _adapter(base, client, stages=["gate"]).run(doc)
    assert [e["dst"] for e in out.edges] == ["s:redwater"]
    assert out.input_tokens == 100, "cost_usd must cover the base arm only; Jev is not in the price table"
    assert client.calls[0][1] == J.MODEL, "the pinned model, never jev-latest"


def test_gate_does_not_judge_an_edge_with_no_document_text():
    doc = _doc("d1", "Acme is a client.")
    base = _FakeBase(
        {"d1": ArmResult(nodes=[_node("c:acme", "Acme", "d1")], edges=[_edge("c:acme", "in_industry", "i:x", None)])}
    )
    client = _FakeClient()
    out = _adapter(base, client, stages=["gate"]).run(doc)
    assert len(out.edges) == 1, "an edge with no evidence document is kept un-asked, not dropped"
    assert client.calls == []


def test_adjudication_merges_across_documents_and_rewrites_every_result():
    """The reason adjudication lives in finalize(): the two ids come from two
    different documents, which no per-document run() could ever see together."""
    d1, d2 = _doc("d1", "Acme Corp signed."), _doc("d2", "Acme Corporation renewed.")
    r1 = ArmResult(
        nodes=[_node("c:acme-corp", "Acme Corp", "d1")], edges=[_edge("e:x", "for_client", "c:acme-corp", "d1")]
    )
    r2 = ArmResult(
        nodes=[_node("c:acme-corporation", "Acme Corporation", "d2")],
        edges=[_edge("e:y", "for_client", "c:acme-corporation", "d2")],
    )
    arm = _adapter(
        _FakeBase({"d1": r1, "d2": r2}),
        _FakeClient(same={frozenset(("Acme Corp", "Acme Corporation")): 1.0}),
        stages=["adjudicate"],
        linkage="complete",
    )
    per_doc = arm.finalize([arm.run(d1), arm.run(d2)], [d1, d2])
    assert len(per_doc) == 2, "one result per input result, in order"
    survivors = {e["dst"] for r in per_doc for e in r.edges}
    assert len(survivors) == 1, f"both documents' edges must point at the one survivor, got {survivors}"


def test_gate_only_model_leaves_finalize_a_no_op():
    results = [ArmResult(nodes=[_node("c:a", "A", "d1")])]
    arm = _adapter(_FakeBase({}), _FakeClient(), stages=["gate"])
    assert arm.finalize(results, []) is results


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"stages": ["adjudicate"]}, "must declare `linkage`"),
        ({"stages": ["adjudicate"], "linkage": "average"}, "must declare `linkage`"),
        ({"stages": ["extract"]}, "stages"),
        ({"stages": []}, "stages"),
        ({"stages": "gate"}, "stages"),  # a bare string, not a list
    ],
)
def test_a_malformed_declaration_is_refused_by_name(kwargs, match):
    with pytest.raises(BenchError, match=match):
        _adapter(_FakeBase({}), _FakeClient(), **kwargs)


def test_missing_sdk_fails_clean_naming_the_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "typesafe_sdk", None)
    with pytest.raises(BenchError, match=r"\.\[jev\]"):
        default_client()


def test_missing_key_fails_clean(monkeypatch):
    class _Sdk:
        AsyncTypeSafeClient = object

    monkeypatch.setitem(sys.modules, "typesafe_sdk", _Sdk)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with pytest.raises(BenchError, match="TYPESAFE_API_KEY"):
        default_client()


def test_thresholds_are_the_measured_ones():
    """Imported by the registry, not re-typed there -- so they cannot drift."""
    assert (adapter_mod.DEFAULT_GATE_THRESHOLD, adapter_mod.DEFAULT_MERGE_THRESHOLD) == (0.5, 0.75)


class _FailingClient(_FakeClient):
    async def system_one(self, state, questions, model=None):
        raise ConnectionError("upstream unavailable")


def test_a_failed_gate_call_is_a_crash_not_the_base_models_score():
    """Review finding: apply_gate keeps what it was never asked about, so a gate
    whose every call failed used to return the BASE model's edges unchanged --
    scored and reported under the stage's name as if it had judged them."""
    doc = _doc("d1", "Acme is owned by Redwater.")
    base = _FakeBase(
        {"d1": ArmResult(nodes=[_node("c:acme", "Acme", "d1")], edges=[_edge("c:acme", "owned_by", "s:r", "d1")])}
    )
    with pytest.raises(BenchError, match="refusing to score a stage whose judgments did not all happen"):
        _adapter(base, _FailingClient(), stages=["gate"]).run(doc)


def test_a_failed_adjudication_call_stops_the_run():
    """merge_map makes no merge it has no verdict for, so a failed adjudication
    used to leave every result unmerged -- again, the base model's numbers."""
    d1, d2 = _doc("d1", "Acme Corp."), _doc("d2", "Acme Corporation.")
    results = [
        ArmResult(nodes=[_node("c:acme-corp", "Acme Corp", "d1")]),
        ArmResult(nodes=[_node("c:acme-corporation", "Acme Corporation", "d2")]),
    ]
    arm = _adapter(_FakeBase({}), _FailingClient(), stages=["adjudicate"], linkage="complete")
    with pytest.raises(BenchError, match="entity pairs"):
        arm.finalize(results, [d1, d2])


def test_the_same_edge_from_two_documents_is_gated_per_citation():
    """Review finding: judged once per edge KEY, an edge document A does not
    state but document B does was dropped everywhere. The adapter gates per
    document, so each citation is judged against its own document and B's row
    survives -- per-citation by construction."""
    doc_a = _doc("dA", "Acme's pricing is attached.")
    doc_b = _doc("dB", "Acme is owned by Redwater.")
    same_edge = ("c:acme", "owned_by", "s:redwater")
    base = _FakeBase(
        {
            d.doc_id: ArmResult(
                nodes=[_node("c:acme", "Acme", d.doc_id), _node("s:redwater", "Redwater", d.doc_id, "sponsor")],
                edges=[_edge(*same_edge, d.doc_id)],
            )
            for d in (doc_a, doc_b)
        }
    )

    class _PerDocument(_FakeClient):
        async def system_one(self, state, questions, model=None):
            p = 0.95 if "owned by Redwater" in state["document"] else 0.05
            return _Res(
                {"model": model, "usage": {}, "answers": {"supported": {"noul": p}, "status": {"choice": "asserted"}}}
            )

    arm = _adapter(base, _PerDocument(), stages=["gate"])
    per_doc = [arm.run(doc_a), arm.run(doc_b)]
    assert [len(r.edges) for r in per_doc] == [0, 1], "A's citation dropped, B's kept"
    assert {J.edge_key(e) for e in merge(per_doc).edges} == {"|".join(same_edge)}


def test_meta_edges_are_never_sent_so_their_failure_cannot_crash_a_document():
    """Review finding: apply_gate keeps a meta edge whatever Jev says, yet the
    gate still asked about it -- and once any failed call fails the document, a
    failure on that unread verdict threw away the document's real facts."""
    doc = _doc("d1", "Acme is owned by Redwater.")
    base = _FakeBase(
        {
            "d1": ArmResult(
                nodes=[_node("c:acme", "Acme", "d1"), _node("s:redwater", "Redwater", "d1", "sponsor")],
                edges=[
                    _edge("c:acme", "owned_by", "s:redwater", "d1"),
                    _edge("c:acme", "evidenced_by", "d:1", "d1"),
                    _edge("c:acme", "possible_duplicate_of", "c:acme-inc", "d1"),
                ],
            )
        }
    )

    class _MetaFails(_FakeClient):
        async def system_one(self, state, questions, model=None):
            self.calls.append(state["claim"])
            if "evidenced" in state["claim"] or "duplicate" in state["claim"]:
                raise ConnectionError("would crash the document if asked")
            return _Res(
                {
                    "model": model,
                    "usage": {},
                    "answers": {"supported": {"noul": 0.95}, "status": {"choice": "asserted"}},
                }
            )

    client = _MetaFails()
    out = _adapter(base, client, stages=["gate"]).run(doc)
    assert client.calls == ["Acme is owned by Redwater"], "only the content edge is asked"
    assert sorted(e["type"] for e in out.edges) == ["evidenced_by", "owned_by", "possible_duplicate_of"]
