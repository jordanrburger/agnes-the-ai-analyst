"""Jev (TypeSafe AI) as a stage behind another arm.

Jev cannot extract -- it has no spans and nothing to anchor -- so this adapter
wraps a base arm and satisfies the same `Arm` protocol:

- ``gate`` runs per document, inside ``run()``: each of the base arm's edges is
  judged against the document it was cited from, and edges Jev does not find
  stated are dropped.
- ``adjudicate`` needs the whole corpus, because the same entity is usually
  mentioned in different documents. It runs in ``finalize()``, which
  ``_run_over_corpus`` calls once every document is done: the merge map is
  computed corpus-wide, then applied to EVERY per-document result, so the
  per-document breakdown stays consistent with the aggregate.

Cost: the scoreboard's ``cost_usd`` covers the BASE arm only. Jev is not in
``src/llm_pricing``, and folding its tokens into the base arm's counts would
price them at the base model's rate. Jev's token usage is printed to stderr
instead; wall-clock ``seconds`` do include it.

A failed Jev call is never scored around: the stage raises instead, so it can
never report its base model's numbers under its own name.

The key comes from ``TYPESAFE_API_KEY``. The client is created lazily, so a
model can be declared, and the registry tested, with neither the SDK nor a key.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from scripts.bench_extraction.arms.base import Arm, ArmResult, merge
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.errors import BenchError
from scripts.bench_extraction.stages import jev as J

STAGES = ("gate", "adjudicate")
LINKAGES = ("single", "complete")

#: The thresholds the planted-corpus spike measured. Imported by the registry
#: rather than re-typed there, so the two cannot drift apart.
DEFAULT_GATE_THRESHOLD = 0.5
DEFAULT_MERGE_THRESHOLD = 0.75


def default_client() -> Any:
    """The real TypeSafe client. Fails clean, naming the fix, when either the
    SDK (an optional extra) or the key is missing."""
    try:
        from typesafe_sdk import AsyncTypeSafeClient
    except ImportError as exc:
        raise BenchError("a jev stage needs the TypeSafe SDK: install it with  uv pip install '.[jev]'") from exc
    if not os.environ.get("TYPESAFE_API_KEY"):
        raise BenchError("a jev stage needs TYPESAFE_API_KEY in the environment")
    return AsyncTypeSafeClient(timeout=60.0)


class JevAdapter:
    def __init__(
        self,
        *,
        base: Arm,
        stages: Sequence[str],
        name: str,
        gate_threshold: float = DEFAULT_GATE_THRESHOLD,
        merge_threshold: float = DEFAULT_MERGE_THRESHOLD,
        linkage: str | None = None,
        model: str = J.MODEL,
        client_factory: Callable[[], Any] = default_client,
    ) -> None:
        if isinstance(stages, str) or not stages or any(s not in STAGES for s in stages):
            raise BenchError(f"model {name!r}: `stages` must be a non-empty list drawn from {list(STAGES)}")
        if "adjudicate" in stages and linkage not in LINKAGES:
            # No default, on purpose: single linkage chains two distinct
            # entities through one ambiguous id, complete linkage does not, and
            # which one a model uses belongs in its declaration, visibly.
            raise BenchError(f"model {name!r}: an adjudicate stage must declare `linkage`, one of {list(LINKAGES)}")
        self._base = base
        self._stages = tuple(stages)
        self.name = name
        self._gate_threshold = gate_threshold
        self._merge_threshold = merge_threshold
        self._linkage = linkage
        self._model = model
        self._client_factory = client_factory

    def run(self, doc: Document) -> ArmResult:
        result = self._base.run(doc)
        if "gate" not in self._stages:
            return result
        t0 = time.perf_counter()
        # Two kinds of claim are never sent, and apply_gate keeps both unasked:
        # one with no document text cannot be judged against its evidence, and a
        # META edge (evidenced_by, possible_duplicate_of) is kept whatever Jev
        # says. Asking about a meta edge was a wasted call -- and, since any
        # failed call now fails the document, a failure there would have thrown
        # away the document's real facts for a verdict nothing reads.
        claims = [c for c in J.edge_claims(result, [doc]) if c["document"] and not c["meta"]]
        verdicts = self._judge(
            claims,
            questions=J.gate_questions,
            parse=J.parse_gate,
            state=lambda c: {"document": c["document"], "claim": c["claim"]},
            what="edges",
        )
        gated = J.apply_gate(result, verdicts, self._gate_threshold)
        return replace(gated, seconds=gated.seconds + (time.perf_counter() - t0))

    def finalize(self, results: list[ArmResult], docs: list[Document]) -> list[ArmResult]:
        if "adjudicate" not in self._stages or not results:
            return results
        t0 = time.perf_counter()
        corpus = merge(results)
        verdicts = self._judge(
            J.entity_pairs(corpus),
            questions=J.adjudication_questions,
            parse=J.parse_adjudication,
            state=lambda p: p["state"],
            what="entity pairs",
        )
        # `linkage` is guaranteed set here: __init__ refuses an adjudicate
        # stage without one, so there is deliberately no fallback to pick.
        mapping = J.merge_map(corpus, verdicts, self._merge_threshold, linkage=str(self._linkage))
        merged = [J.apply_merges(r, mapping) for r in results]
        # Adjudication is one corpus-level pass; its time lands on the last
        # result so the aggregate is right, at the cost of one per-document row.
        merged[-1] = replace(merged[-1], seconds=merged[-1].seconds + (time.perf_counter() - t0))
        return merged

    def _judge(
        self,
        items: list[dict],
        *,
        questions: Callable[[], dict[str, Any]],
        parse: Callable[[dict], dict],
        state: Callable[[dict], Any],
        what: str,
    ) -> dict[str, dict]:
        if not items:
            return {}

        async def go() -> dict[str, dict]:
            # The client is created first, so a missing SDK or key surfaces as
            # the clean BenchError above rather than as an ImportError from
            # building the questions.
            async with self._client_factory() as client:
                return await J.judge(client, items, state=state, questions=questions(), parse=parse, model=self._model)

        verdicts = asyncio.run(go())
        failed = [v for v in verdicts.values() if not v.get("ok")]
        usage = [v.get("usage") or {} for v in verdicts.values() if v.get("ok")]
        print(
            f"[bench] {self.name}: jev judged {len(verdicts) - len(failed)}/{len(verdicts)} {what}; "
            f"{sum(u.get('input_tokens', 0) for u in usage)} in / "
            f"{sum(u.get('output_tokens', 0) for u in usage)} out tokens, not in cost_usd",
            file=sys.stderr,
        )
        if failed:
            # A stage whose judgments did not all happen must not be scored.
            # apply_gate keeps what it was never asked about and merge_map makes
            # no merge it has no verdict for -- both right as local rules, but
            # together a stage whose every call failed silently reports its BASE
            # model's score under the stage's name. The SDK has already retried.
            # Raised from run() this is a per-document crash (a CRASHED row, and
            # ModelFailedEverywhere if every document fails); from finalize() it
            # stops the run with the reason.
            raise BenchError(
                f"model {self.name!r}: jev failed on {len(failed)} of {len(verdicts)} {what} "
                f"(first: {failed[0].get('error')}); refusing to score a stage whose judgments did not all happen"
            )
        return verdicts
