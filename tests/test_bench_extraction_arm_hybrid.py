from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.hybrid import (
    HybridArm,
    render_span_catalogue,
    resolve_span_citations,
)
from scripts.bench_extraction.corpus import Document

_DOC = Document(
    doc_id="document:aa",
    stable_id="",
    name="n.md",
    path="n.md",
    text="Acme ships widgets.",
    chunk_texts=["Acme ships widgets."],
)


def test_catalogue_numbers_every_span_with_its_type_and_text():
    nodes = [
        {
            "id": "client:acme",
            "type": "client",
            "attrs": {"name": "Acme"},
            "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}],
        },
        {
            "id": "person:mo-diaz",
            "type": "person",
            "attrs": {"name": "Mo Diaz"},
            "evidence": [{"doc_id": "document:aa", "quote": "Mo Diaz led delivery."}],
        },
    ]
    text = render_span_catalogue(nodes)
    assert "s1" in text and "client" in text and "Acme" in text
    assert "s2" in text and "person" in text and "Mo Diaz" in text


def test_span_citations_resolve_to_the_sliced_quote_not_model_text():
    nodes = [
        {
            "id": "client:acme",
            "type": "client",
            "attrs": {"name": "Acme"},
            "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}],
        },
    ]
    edges = [
        {
            "src": "client:acme",
            "type": "in_industry",
            "dst": "industry:manufacturing",
            "attrs": {},
            "evidence": [{"span_id": "s1"}],
        }
    ]
    resolved = resolve_span_citations(edges, nodes)
    assert resolved[0]["evidence"] == [{"doc_id": "document:aa", "quote": "Acme ships widgets."}]


def test_hybrid_caches_its_system_prompt_and_records_cache_tokens():
    """A2's cost bar is a RATIO of A0's, and A0 caches its system prompt.
    Denying A2 the same breakpoint would fail it for a harness reason."""

    class _Recorder:
        def __init__(self):
            self.kwargs = None

        class _M:
            def __init__(self, outer):
                self._outer = outer

            def create(self, **kwargs):
                self._outer.kwargs = kwargs

                class _R:
                    def __init__(self):
                        self.content = [type("B", (), {"text": "NODES\nEDGES\n"})()]
                        self.usage = type(
                            "U",
                            (),
                            {
                                "input_tokens": 10,
                                "output_tokens": 2,
                                "cache_read_input_tokens": 7,
                                "cache_creation_input_tokens": 3,
                            },
                        )()

                return _R()

        @property
        def messages(self):
            return self._M(self)

    class _NoSpans:
        def run(self, doc):
            return ArmResult()

    client = _Recorder()
    arm = HybridArm.__new__(HybridArm)
    arm._gliner = _NoSpans()
    arm._client = client
    arm._model = "m"
    arm._system = "RULES"
    result = arm.run(_DOC)

    system = client.kwargs["system"]
    assert isinstance(system, list), "system must be a block list to carry cache_control"
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert result.cache_read_tokens == 7
    assert result.cache_creation_tokens == 3


def test_an_unresolvable_span_citation_drops_the_fact():
    nodes = [
        {
            "id": "client:acme",
            "type": "client",
            "attrs": {"name": "Acme"},
            "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}],
        }
    ]
    edges = [
        {
            "src": "client:acme",
            "type": "in_industry",
            "dst": "industry:x",
            "attrs": {},
            "evidence": [{"span_id": "s99"}],
        }
    ]
    assert resolve_span_citations(edges, nodes) == []


def test_hybrid_parses_a_reply_split_across_multiple_text_blocks():
    """The real Messages API can return the NODES/EDGES reply as more than
    one content block. Production's own reducer for this
    (`src.anonymization_ner._reply_text`, the same one `_Extractor.call()`
    uses for A0) joins blocks with a newline -- a bare `"".join(block.text
    for block in content)` would instead fuse one block's last line onto the
    next block's first line, corrupting both the JSON on that line and the
    "EDGES" header that was supposed to switch streams."""
    import json

    node = {
        "id": "client:acme",
        "type": "client",
        "attrs": {"name": "Acme"},
        "evidence": [{"span_id": "s1"}],
    }
    edge = {
        "src": "client:acme",
        "type": "in_industry",
        "dst": "industry:manufacturing",
        "attrs": {},
        "evidence": [{"span_id": "s1"}],
    }

    class _Recorder:
        class _M:
            def create(self, **kwargs):
                class _R:
                    def __init__(self):
                        # Two separate content blocks, exactly as the real
                        # `type == "text"` blocks the SDK returns -- the
                        # second does NOT open with a newline, so a join
                        # that doesn't insert one would glue it onto the
                        # first block's trailing JSON line.
                        self.content = [
                            type("B", (), {"type": "text", "text": "NODES\n" + json.dumps(node)})(),
                            type("B", (), {"type": "text", "text": "EDGES\n" + json.dumps(edge)})(),
                        ]
                        self.usage = type(
                            "U",
                            (),
                            {
                                "input_tokens": 1,
                                "output_tokens": 1,
                                "cache_read_input_tokens": 0,
                                "cache_creation_input_tokens": 0,
                            },
                        )()

                return _R()

        @property
        def messages(self):
            return self._M()

    nodes = [
        {
            "id": "client:acme",
            "type": "client",
            "attrs": {"name": "Acme"},
            "evidence": [{"doc_id": "document:aa", "quote": "Acme ships widgets."}],
        }
    ]

    class _OneSpan:
        def run(self, doc):
            return ArmResult(nodes=nodes)

    arm = HybridArm.__new__(HybridArm)
    arm._gliner = _OneSpan()
    arm._client = _Recorder()
    arm._model = "m"
    arm._system = "RULES"
    result = arm.run(_DOC)

    assert result.edges and result.edges[0]["type"] == "in_industry"
