"""A3 -- GLiNER decides which documents are worth an LLM call.

Reports a ROUTING RATE, never a dollar figure: on a corpus that is mostly
filler, converting the rate to money measures the corpus generator rather
than the model (spec 7). A routed-away document's facts are lost invisibly
and permanently, which is why the decision bar is false-negatives only.
"""

from __future__ import annotations

import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document

#: A3's routing floor is a SEPARATE knob from A1's extraction floor, and
#: deliberately lower. The two arms answer different questions: A1 asks "is
#: this extraction correct" (precision), A3 asks "is there anything here worth
#: an LLM call" (recall). Their error costs are asymmetric in opposite
#: directions -- A3 forwarding a barren document costs ONE LLM call and shows
#: up in the cost column, while A3 routing away a fact-bearing document loses
#: those facts invisibly and permanently. The spec's bar for this arm is
#: false-negatives ONLY, so it must not inherit a floor tuned for precision.
DEFAULT_PREFILTER_CONFIDENCE = 0.25


class PrefilterArm:
    name = "A3"

    def __init__(self, *, gliner_arm: Any, downstream: Any, min_entities: int = 1) -> None:
        self._gliner = gliner_arm
        self._downstream = downstream
        self._min_entities = min_entities
        self.routed_away = 0
        self.forwarded = 0

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        spans = self._gliner.run(doc)
        if len(spans.nodes) < self._min_entities:
            self.routed_away += 1
            return ArmResult(seconds=time.perf_counter() - started, skipped=True)

        self.forwarded += 1
        result = self._downstream.run(doc)
        # Total wall clock INCLUDING the routing pass -- that is what the
        # report compares against A0's per-document time.
        result.seconds = time.perf_counter() - started
        return result

    @property
    def routing_rate(self) -> float:
        total = self.routed_away + self.forwarded
        return self.routed_away / total if total else 0.0
