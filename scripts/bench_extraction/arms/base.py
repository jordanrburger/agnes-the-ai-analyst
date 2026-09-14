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
    calls: int = 0
    seconds: float = 0.0
    model: str | None = None
    skipped: bool = False  # A3 routed this document away


class Arm(Protocol):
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
        out.calls += r.calls
        out.seconds += r.seconds
        out.model = out.model or r.model
    return out
