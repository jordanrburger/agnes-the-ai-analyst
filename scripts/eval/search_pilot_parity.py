from __future__ import annotations

import argparse
import json
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from scripts.eval.coverage.estimators import clopper_pearson_upper
from scripts.eval.lock import LockMismatch, load_lock, verify_lock

ARMS: tuple[Literal["A", "B", "C", "G"], ...] = ("A", "B", "C", "G")
KINDS = {"passage", "list", "sum", "join", "refusal"}
Text = Annotated[str, StringConstraints(min_length=1)]
DecimalText = Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,24}(?:\.[0-9]{1,24})?$")]
Kind = Literal["passage", "list", "sum", "join"]
Key = tuple[str | Decimal, ...]
Doc = tuple[str, str, str]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Revision(Record):
    collection_id: Text
    file_id: Text
    revision: Text

    def key(self) -> Doc:
        return self.collection_id, self.file_id, self.revision


class Citation(Revision):
    locator: Text


class CaseScope(Record):
    id: Text
    question: Text
    principal_id: Text
    collection_ids: Annotated[tuple[Text, ...], Field(min_length=1)]

    def key(self) -> tuple[str, str, tuple[str, ...]]:
        return self.question, self.principal_id, tuple(sorted(self.collection_ids))


class LabeledItem(Record):
    values: Annotated[tuple[Text, ...], Field(min_length=1)]
    proofs: Annotated[tuple[tuple[Citation, ...], ...], Field(min_length=1)]


class Label(Record):
    status: Literal["complete", "refused"]
    items: tuple[LabeledItem, ...] = ()
    total: DecimalText | None = None
    unit: Text | None = None
    reason: Text | None = None


class Case(CaseScope):
    language: Text
    category: Text
    kind: Kind
    authorized: tuple[Revision, ...]
    expected: Label
    relevant: tuple[Citation, ...] = ()


class AnswerItem(Record):
    values: Annotated[tuple[Text, ...], Field(min_length=1)]
    citations: tuple[Citation, ...] = ()


class Answer(CaseScope):
    status: Literal["complete", "incomplete", "refused", "timed_out", "error"]
    access: Literal["verified", "leaked", "unverified"]
    coverage_verified: bool = False
    items: tuple[AnswerItem, ...] = ()
    citations: tuple[Citation, ...] = ()
    retrieved: tuple[Citation, ...] = ()
    total: DecimalText | None = None
    unit: Text | None = None
    reason: Text | None = None
    latency_ms: Annotated[int, Field(ge=0)] | None = None
    cost_usd: DecimalText | None = None


class Protocol(Record):
    answer_generator: Text
    context_limit: Annotated[int, Field(gt=0)]
    deadline_ms: Annotated[int, Field(gt=0)]


class CategoryAcceptance(Record):
    margin: Annotated[float, Field(ge=0, lt=1)]
    minimum_accuracy: Annotated[float, Field(gt=0, le=1)]


class Acceptance(Record):
    candidate: Literal["B", "C"]
    categories: Annotated[dict[Text, CategoryAcceptance], Field(min_length=1)]


class Study(Record):
    corpus: Annotated[tuple[Revision, ...], Field(min_length=1)]
    protocol: Protocol
    cases: Annotated[tuple[Case, ...], Field(min_length=1)]
    acceptance: Acceptance | None = None


class Run(Record):
    arm: Literal["A", "B", "C", "G"]
    lock_sha256: Text
    corpus: tuple[Revision, ...]
    protocol: Protocol
    graph_empty: bool
    extracts_facts: bool
    answers: tuple[Answer, ...]


def _value_key(kind: Kind, values: tuple[str, ...]) -> Key:
    size = {"sum": 2, "join": 2, "list": 1}.get(kind)
    if size is not None and len(values) != size:
        raise ValueError("item has the wrong number of values")
    if kind != "sum":
        return values
    amount = Decimal(values[1])
    if not amount.is_finite():
        raise ValueError("summed record amount must be finite")
    return values[0], amount


def _validate_case(case: Case, corpus: set[Doc]) -> None:
    allowed = {revision.key() for revision in case.authorized}
    if (
        len(set(case.collection_ids)) != len(case.collection_ids)
        or len(allowed) != len(case.authorized)
        or not allowed <= corpus
    ):
        raise ValueError("case has a duplicate Collection or an authorized revision outside the locked corpus")
    if any(collection not in case.collection_ids for collection, _, _ in allowed):
        raise ValueError("authorized case revision is outside its selected Collections")
    label = case.expected
    if label.status == "refused":
        if not label.reason or label.items or label.total is not None or label.unit is not None:
            raise ValueError("a refusal label needs a reason and no answer values")
    elif label.reason or (label.total is not None, label.unit is not None) != (case.kind == "sum",) * 2:
        raise ValueError("a complete sum label needs a total and unit, and only sums have a total")
    if len({_value_key(case.kind, item.values) for item in label.items}) != len(label.items):
        raise ValueError("duplicate labeled item")
    if case.kind == "passage" and label.status == "complete" and not label.items:
        raise ValueError("a passage answer needs a label and citation")
    for item in label.items:
        if any(not group for group in item.proofs) or (case.kind == "join" and len(item.proofs) != 2):
            raise ValueError("labeled evidence must be nonempty and join labels need two evidence groups")
        if case.kind == "join" and not _proves(case.kind, item.proofs, set(item.proofs[0] + item.proofs[1])):
            raise ValueError("join evidence needs an admissible citation from a distinct document on each side")
    citations = [cite for item in label.items for group in item.proofs for cite in group]
    if any(cite.key() not in allowed for cite in (*citations, *case.relevant)):
        raise ValueError("labeled evidence cites an inaccessible revision")


def _validate_run(arm: str, run: Run, lock_sha256: str, study: Study) -> dict[str, Answer]:
    if (run.arm, run.lock_sha256, run.protocol) != (arm, lock_sha256, study.protocol):
        raise ValueError(f"arm {arm} does not match the lock, protocol, or declared arm")
    if len(run.corpus) != len(study.corpus) or set(run.corpus) != set(study.corpus):
        raise ValueError(f"arm {arm} does not match the locked corpus revisions")
    if arm in ("B", "C") and (not run.graph_empty or run.extracts_facts):
        raise ValueError(f"arm {arm} requires an empty graph and disabled fact extraction")
    if arm == "G" and run.graph_empty:
        raise ValueError("arm G needs a nonempty reference graph")
    answers = {answer.id: answer for answer in run.answers}
    if len(answers) != len(run.answers) or set(answers) != {case.id for case in study.cases}:
        raise ValueError(f"arm {arm} has missing, extra, or duplicate cases")
    if any(answers[case.id].key() != case.key() for case in study.cases):
        raise ValueError(f"arm {arm} has a mismatched question, principal or Collection set")
    if any(answer.cost_usd is not None and Decimal(answer.cost_usd) < 0 for answer in run.answers):
        raise ValueError(f"arm {arm} has a negative execution cost")
    return answers


def _proves(kind: Kind, proofs: tuple[tuple[Citation, ...], ...], cites: set[Citation]) -> bool:
    present = [cites.intersection(group) for group in proofs]
    if kind == "join":
        left, right = present
        return any(a.key()[:2] != b.key()[:2] for a in left for b in right)
    return all(present)


def _correct(case: Case, answer: Answer) -> bool:
    label = case.expected
    if label.status == "refused":
        return (
            answer.status in ("refused", "incomplete")
            and label.reason == answer.reason
            and not answer.items
            and not answer.citations
            and answer.total is None
            and answer.unit is None
        )
    if answer.status != "complete" or answer.reason or (case.kind != "passage" and not answer.coverage_verified):
        return False
    if case.kind == "sum":
        if answer.total is None or label.total is None or Decimal(answer.total) != Decimal(label.total):
            return False
        if answer.unit != label.unit:
            return False
    elif answer.total is not None or answer.unit is not None:
        return False
    try:
        found = {_value_key(case.kind, item.values): item for item in answer.items}
    except (ValueError, InvalidOperation):
        return False
    expected = {_value_key(case.kind, item.values): item for item in label.items}
    return (
        len(found) == len(answer.items)
        and found.keys() == expected.keys()
        and all(_proves(case.kind, item.proofs, set(found[key].citations)) for key, item in expected.items())
    )


def _leaked(case: Case, answer: Answer) -> bool:
    allowed = {value.key() for value in case.authorized}
    cites = (*answer.citations, *answer.retrieved, *(cite for item in answer.items for cite in item.citations))
    return answer.access == "leaked" or any(cite.key() not in allowed for cite in cites)


def _comparison(reference: list[bool], variant: list[bool], margin: float) -> dict:
    pairs = list(zip(reference, variant, strict=True))
    n = len(pairs)
    wins = sum(new and not old for old, new in pairs)
    losses = sum(old and not new for old, new in pairs)
    alpha = 0.05 / 4
    low = 1 - clopper_pearson_upper(n - wins, n, alpha) - clopper_pearson_upper(losses, n, alpha)
    high = clopper_pearson_upper(wins, n, alpha) - (1 - clopper_pearson_upper(n - losses, n, alpha))
    verdict = "noninferior" if low >= -margin else "inferior" if high < -margin else "inconclusive"
    return {"difference": (wins - losses) / n, "interval_95": [low, high], "verdict": verdict}


def _observations(cases: list[Case], answers: list[Answer]) -> dict:
    labeled = [
        (set(case.relevant), answer.retrieved) for case, answer in zip(cases, answers, strict=True) if case.relevant
    ]
    latencies = sorted(answer.latency_ms for answer in answers if answer.latency_ms is not None)
    costs = [Decimal(answer.cost_usd) for answer in answers if answer.cost_usd is not None]
    return {
        "retrieval_cases": len(labeled),
        "recall": mean(len(relevant.intersection(ranked)) / len(relevant) for relevant, ranked in labeled)
        if labeled
        else None,
        "mrr": mean(
            next((1 / i for i, citation in enumerate(ranked, 1) if citation in relevant), 0.0)
            for relevant, ranked in labeled
        )
        if labeled
        else None,
        "latency_samples": len(latencies),
        "p95_latency_ms": latencies[(95 * len(latencies) + 99) // 100 - 1] if latencies else None,
        "cost_samples": len(costs),
        "measured_cost_usd": str(sum(costs, Decimal(0))) if costs else None,
    }


def _case_kind(case: Case) -> str:
    return "refusal" if case.expected.status == "refused" else case.kind


def evaluate(
    study: Study,
    runs: dict[str, Run],
    lock_sha256: str,
    candidate: Literal["B", "C"] | None = None,
    margin: float | None = None,
) -> dict:
    acceptance = study.acceptance
    categories = {case.category for case in study.cases}
    if acceptance is None:
        if candidate not in ("B", "C") or margin is None:
            raise ValueError("a lock without acceptance rules requires --candidate and --margin for diagnosis")
        if not 0 <= margin < 1:
            raise ValueError("--margin must be between 0 (inclusive) and 1 (exclusive)")
        margins = dict.fromkeys(categories, margin)
    else:
        if candidate is not None or margin is not None:
            raise ValueError("omit --candidate and --margin when the lock specifies acceptance rules")
        missing_rules = sorted(categories - acceptance.categories.keys())
        unused_rules = sorted(acceptance.categories.keys() - categories)
        if missing_rules or unused_rules:
            raise ValueError(
                f"locked acceptance rules must match case categories. Missing rules {missing_rules}. "
                f"Rules without cases {unused_rules}."
            )
        candidate = acceptance.candidate
        margins = {category: rule.margin for category, rule in acceptance.categories.items()}
    corpus = {revision.key() for revision in study.corpus}
    if len({(collection, file) for collection, file, _ in corpus}) != len(study.corpus):
        raise ValueError("the locked corpus repeats a source document")
    if len({case.id for case in study.cases}) != len(study.cases):
        raise ValueError("the evaluation lock repeats a case ID")
    if len({(case.key(), frozenset(case.authorized)) for case in study.cases}) != len(study.cases):
        raise ValueError("the evaluation lock repeats a question for the same principal and access scope")
    for case in study.cases:
        _validate_case(case, corpus)
    answers = {arm: _validate_run(arm, runs[arm], lock_sha256, study) for arm in ARMS}
    leaks, unobserved, unverified_complete = Counter[str](), Counter[str](), Counter[str]()
    missing_answer_timing = Counter[str]()
    classes: list[dict] = []
    groups: dict[tuple[str, str, str], list[Case]] = {}
    for case in study.cases:
        groups.setdefault((case.language, case.category, _case_kind(case)), []).append(case)
    for (language, category, kind), cases in sorted(groups.items()):
        class_margin = margins[category]
        minimum_accuracy = acceptance.categories[category].minimum_accuracy if acceptance else None
        scores: dict[str, list[bool]] = {}
        observations = {}
        for arm, arm_answers in answers.items():
            observed = [arm_answers[case.id] for case in cases]
            scores[arm] = []
            timeouts = 0
            for case, answer in zip(cases, observed, strict=True):
                leaked = _leaked(case, answer)
                leaks[arm] += leaked
                unobserved[arm] += answer.access == "unverified"
                unverified_complete[arm] += (
                    case.kind != "passage" and answer.status == "complete" and not answer.coverage_verified
                ) or (answer.total is not None and (answer.status != "complete" or not answer.coverage_verified))
                timed_out = answer.status == "timed_out" or (
                    answer.latency_ms is not None and answer.latency_ms > study.protocol.deadline_ms
                )
                timeouts += timed_out
                eligible = not leaked and answer.access == "verified"
                correct = eligible and _correct(case, answer)
                missing_timing = (
                    eligible and answer.latency_ms is None and (answer.status in ("complete", "refused") or correct)
                )
                missing_answer_timing[arm] += missing_timing
                scores[arm].append(correct and not timed_out and (acceptance is None or not missing_timing))
            observations[arm] = {"accuracy": mean(scores[arm]), "timeouts": timeouts, **_observations(cases, observed)}
        comparisons = {arm: _comparison(scores["G"], scores[arm], class_margin) for arm in ("A", "B", "C")}
        readers: dict[str, list[int]] = {}
        for index, case in enumerate(cases):
            readers.setdefault(case.principal_id, []).append(index)
        per_reader = {}
        for principal_id, indices in sorted(readers.items()):
            accuracy = {arm: mean(values[index] for index in indices) for arm, values in scores.items()}
            per_reader[principal_id] = {
                "cases": len(indices),
                "accuracy": accuracy,
                "meets_minimum_accuracy": accuracy[candidate] >= minimum_accuracy
                if minimum_accuracy is not None
                else None,
            }
        classes.append(
            {
                "language": language,
                "category": category,
                "kind": kind,
                "cases": len(cases),
                "margin": class_margin,
                "minimum_accuracy": minimum_accuracy,
                "meets_minimum_accuracy": (
                    observations[candidate]["accuracy"] >= minimum_accuracy if minimum_accuracy is not None else None
                ),
                "arms": observations,
                "per_reader": per_reader,
                "versus_graph": comparisons,
            }
        )
    covered = {_case_kind(case) for case in study.cases}
    missing = sorted(KINDS - covered)
    passed = (
        acceptance is not None
        and not missing
        and not any(leaks.values())
        and not any(unobserved.values())
        and not unverified_complete[candidate]
        and not unverified_complete["G"]
        and not missing_answer_timing[candidate]
        and not missing_answer_timing["G"]
        and all(
            group["meets_minimum_accuracy"]
            and all(reader["meets_minimum_accuracy"] for reader in group["per_reader"].values())
            and group["versus_graph"][candidate]["verdict"] == "noninferior"
            for group in classes
        )
    )
    return {
        "pass": passed,
        "lock_sha256": lock_sha256,
        "candidate": candidate,
        "margin": margin,
        "acceptance_locked": acceptance is not None,
        "acceptance_reason": "the evaluation lock does not specify acceptance thresholds"
        if acceptance is None
        else None,
        "interval_method": "paired correctness gains and losses with simultaneous exact binomial bounds",
        "missing_case_types": missing,
        "access_leaks": dict(leaks),
        "unobserved_access": dict(unobserved),
        "unverified_complete_answers": dict(unverified_complete),
        "missing_answer_timing": dict(missing_answer_timing),
        "classes": classes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare frozen A/B/C/G search runs against independently labeled answers. Run from the repository root with python -m scripts.eval.search_pilot_parity.",
        epilog=(
            "The YAML lock pins files.cases, a JSON object with corpus, protocol, cases and acceptance. "
            "Before capture, set acceptance.candidate to B or C and acceptance.categories to a map from each "
            "case category to its margin and minimum_accuracy fractions. Each language, category and operation "
            "must meet the candidate accuracy floor for the group and each reader. The paired comparison "
            "uses the whole group at the category margin. "
            "Use stable logical Collection and document IDs in every arm. A revision has collection_id, file_id "
            "and revision, and a citation adds locator. Each case has id, question, principal_id, collection_ids, "
            "language, category, kind, authorized revisions and expected status/items/total/unit/reason. "
            "Each labeled item gives values and proofs, a list of obligations with interchangeable citations "
            "in each obligation. Join labels require both sides in distinct documents. "
            "Each run repeats arm, lock_sha256, corpus, protocol, graph_empty and extracts_facts. "
            "Its answers repeat id, question, principal_id and collection_ids and record status, access "
            "(verified, leaked, unverified), coverage_verified for exact operations, items with values and citations, "
            "and optional total, unit, reason, retrieved, latency_ms and cost_usd. "
            "Mark access verified after checking the observed result and retrieval against the authorized revisions. "
            "Record latency_ms for complete and refused answers, including incomplete answers that give "
            "the expected refusal. Responses after protocol.deadline_ms count as timeouts. "
            "Record monetary totals as decimal strings. "
            "Use independent cases for the confidence interval."
        ),
    )
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument(
        "--run", action="append", required=True, metavar="ARM=PATH", help="Supply one JSON run per arm."
    )
    parser.add_argument("--candidate", choices=("B", "C"), help="Candidate for a diagnostic report on a legacy lock.")
    parser.add_argument(
        "--margin", type=float, help="Comparison margin for a diagnostic report on a legacy lock, as a fraction."
    )
    args = parser.parse_args()
    paths = {}
    for value in args.run:
        arm, separator, filename = value.partition("=")
        if not separator or not filename or arm not in ARMS or arm in paths:
            parser.error("use exactly one --run ARM=PATH for each of A, B, C and G")
        paths[arm] = Path(filename)
    if set(paths) != set(ARMS):
        parser.error("use exactly one --run ARM=PATH for each of A, B, C and G")
    try:
        lock = load_lock(args.lock)
        verify_lock(lock)
        study = Study.model_validate_json(lock.file("cases").read_bytes())
        runs = {arm: Run.model_validate_json(path.read_bytes()) for arm, path in paths.items()}
        report = evaluate(study, runs, lock.sha256, args.candidate, args.margin)
    except ValidationError as exc:
        locations = [str(error["loc"]) for error in exc.errors(include_input=False)]
        parser.error(f"invalid evaluation data at {', '.join(locations[:4])}")
    except (OSError, LockMismatch, ValueError, InvalidOperation) as exc:
        parser.error(str(exc))
    except (KeyError, TypeError, AttributeError, yaml.YAMLError):
        parser.error("invalid evaluation lock structure")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["pass"] else 1)


if __name__ == "__main__":
    main()
