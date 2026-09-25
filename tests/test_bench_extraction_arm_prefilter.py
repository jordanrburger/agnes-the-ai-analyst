from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.prefilter import PrefilterArm
from scripts.bench_extraction.corpus import Document

_DOC = Document(
    doc_id="document:aa",
    stable_id="",
    name="n.md",
    path="n.md",
    text="Acme ships widgets.",
    chunk_texts=["Acme ships widgets."],
)


class _Gliner:
    def __init__(self, n):
        self._n = n

    def run(self, doc):
        return ArmResult(
            nodes=[{"id": f"client:c{i}", "type": "client", "attrs": {}, "evidence": []} for i in range(self._n)]
        )


class _Downstream:
    def __init__(self):
        self.calls = 0

    def run(self, doc):
        self.calls += 1
        return ArmResult(
            nodes=[{"id": "client:acme", "type": "client", "attrs": {}, "evidence": []}],
            input_tokens=100,
            output_tokens=20,
            calls=1,
            model="m",
        )


def test_a_document_with_no_entities_never_reaches_the_llm():
    downstream = _Downstream()
    arm = PrefilterArm(gliner_arm=_Gliner(0), downstream=downstream)
    result = arm.run(_DOC)
    assert downstream.calls == 0
    assert result.skipped is True
    assert result.input_tokens == 0
    assert arm.routed_away == 1


def test_the_routing_floor_is_independent_of_the_extraction_floor():
    """A1's floor is tuned for precision; A3's bar is false-negatives only.
    Sharing one number would fail A3 for a reason unrelated to routing."""
    from scripts.bench_extraction.arms.gliner import DEFAULT_ENTITY_CONFIDENCE
    from scripts.bench_extraction.arms.prefilter import DEFAULT_PREFILTER_CONFIDENCE

    assert DEFAULT_PREFILTER_CONFIDENCE < DEFAULT_ENTITY_CONFIDENCE


def test_a_document_with_entities_is_forwarded_and_billed():
    downstream = _Downstream()
    arm = PrefilterArm(gliner_arm=_Gliner(2), downstream=downstream)
    result = arm.run(_DOC)
    assert downstream.calls == 1
    assert result.skipped is False
    assert result.input_tokens == 100
    assert arm.routed_away == 0
