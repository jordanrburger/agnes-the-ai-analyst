import json
import re
from pathlib import Path

from scripts.bench_extraction.arms.claude import ClaudeArm, build_system_prompt_for_bench
from scripts.bench_extraction.corpus import load_corpus

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"
_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/bench_extraction/ontology.yaml"


class _StubClient:
    """Returns one node whose quote IS in the document, so the gate passes."""

    def __init__(self, quote: str):
        self._quote = quote
        self.calls = 0

    class _Messages:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.calls += 1
            doc_id = "document:unknown"
            for block in kwargs.get("messages", []):
                if "document:" in str(block):
                    doc_id = str(block).split("document:")[1][:16]
                    doc_id = f"document:{doc_id}"
                    break
            node = {
                "id": "client:acme",
                "type": "client",
                "attrs": {"name": "Acme"},
                "evidence": [{"doc_id": doc_id, "quote": self._outer._quote}],
            }
            text = "NODES\n" + json.dumps(node) + "\nEDGES\n"

            class _Resp:
                def __init__(self):
                    # `type="text"` is load-bearing: the real reply-text
                    # extractor (`src.anonymization_ner._reply_text`, which
                    # `_Extractor.call()` uses) only concatenates content
                    # blocks whose `.type == "text"` — a block missing that
                    # attribute is silently skipped, producing an empty
                    # reply and zero parsed nodes with no error raised.
                    self.content = [type("B", (), {"type": "text", "text": text})()]
                    self.usage = type("U", (), {"input_tokens": 100, "output_tokens": 20})()
                    self.stop_reason = "end_turn"

            return _Resp()

    @property
    def messages(self):
        return self._Messages(self)


def test_baseline_arm_uses_the_production_extractor_and_reports_usage():
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    # This document's first line is a markdown heading ("# Corundum Foods —
    # ..."). The real verbatim gate's meaningfulness floor
    # (`_is_meaningful_quote` in src/repositories/facts_pg.py) requires a
    # quote to START with a word character, so the bare heading line (with
    # its leading "# ") would fail the gate this arm drives for real and the
    # node would be silently dropped rather than accepted -- stripping the
    # leading markdown/punctuation keeps the quote verbatim (still an exact
    # substring of the document) while satisfying that floor.
    quote = re.sub(r"^\W+", "", doc.text.strip().splitlines()[0])
    arm = ClaudeArm(
        system_prompt=build_system_prompt_for_bench(_YAML),
        client=_StubClient(quote),
        model="claude-haiku-4-5-20251001",
    )
    result = arm.run(doc)
    assert arm.name == "A0"
    assert result.calls == 1
    assert result.input_tokens == 100
    assert result.output_tokens == 20
    # Cache accounting must be wired even when this stub reports none: the real
    # extractor sets an ephemeral cache breakpoint on the system prompt, and a
    # silently-zero cache field would mis-price the arm the cost bar is a ratio of.
    assert result.cache_read_tokens == 0
    assert result.cache_creation_tokens == 0
    assert result.seconds > 0
    assert [n["id"] for n in result.nodes] == ["client:acme"]


def test_system_prompt_carries_both_the_rules_and_the_ontology():
    system = build_system_prompt_for_bench(_YAML)
    assert "knowledge-graph extraction agent" in system
    assert "engagement" in system and "for_client" in system
