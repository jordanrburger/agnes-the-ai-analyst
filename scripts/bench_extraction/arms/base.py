from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from scripts.bench_extraction.corpus import Document


@dataclass
class ArmResult:
    nodes: list[dict] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    # Cache-aware token kinds (src.llm_pricing.cost_usd prices these
    # separately: reads at 0.1x input, writes at 1.25x input). The baseline
    # arm drives a real extractor carrying a prompt-cache breakpoint, so a
    # cached run must not be priced as if every token were fresh input.
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    calls: int = 0
    seconds: float = 0.0
    model: str | None = None
    skipped: bool = False  # A3 routed this document away
    skipped_docs: int = 0  # merge(): count of per-document results with skipped=True


class Arm(Protocol):
    """One model configuration under test: `run(doc) -> ArmResult`, per document.

    An arm may also define `finalize(results, docs) -> results`, called once by
    the runner after every document has run, for work that needs the whole
    corpus. It must return one result per input result, in order.
    """

    name: str

    def run(self, doc: Document) -> ArmResult: ...


def merge(results: list[ArmResult]) -> ArmResult:
    """Fold per-document results into one corpus-level result."""
    out = ArmResult()
    for r in results:
        out.nodes.extend(r.nodes)
        out.edges.extend(r.edges)
        out.input_tokens += r.input_tokens
        out.output_tokens += r.output_tokens
        out.cache_read_tokens += r.cache_read_tokens
        out.cache_creation_tokens += r.cache_creation_tokens
        out.calls += r.calls
        out.seconds += r.seconds
        out.model = out.model or r.model
        if r.skipped:
            out.skipped_docs += 1
    return out
