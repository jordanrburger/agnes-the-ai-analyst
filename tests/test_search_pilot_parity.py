from typing import Literal

from scripts.eval.search_pilot_parity import (
    ARMS,
    Acceptance,
    Answer,
    AnswerItem,
    Case,
    CategoryAcceptance,
    Citation,
    Label,
    LabeledItem,
    Protocol,
    Revision,
    Run,
    Study,
    evaluate,
)


def _study(repeats: int, acceptance: Acceptance | None = None) -> Study:
    ledger = Revision(collection_id="orders", file_id="ledger", revision="1")
    vendor = Revision(collection_id="orders", file_id="vendors", revision="1")
    row = Citation(**ledger.model_dump(), locator="line:2")
    vendor_row = Citation(**vendor.model_dump(), locator="line:2")
    labels: dict[Literal["list", "sum", "join", "passage", "refusal"], Label] = {
        "list": Label(status="complete", items=(LabeledItem(values=("00047",), proofs=((row,),)),)),
        "sum": Label(
            status="complete",
            total="10.23",
            unit="CZK",
            items=(LabeledItem(values=("00047", "10.23"), proofs=((row,),)),),
        ),
        "join": Label(
            status="complete",
            items=(LabeledItem(values=("00047", "Vendor"), proofs=((row,), (vendor_row,))),),
        ),
        "passage": Label(status="complete", items=(LabeledItem(values=("Vendor",), proofs=((vendor_row,),)),)),
        "refusal": Label(status="refused", reason="scope_unavailable"),
    }
    return Study(
        protocol=Protocol(answer_generator="fixture", context_limit=1024, deadline_ms=1000),
        corpus=(ledger, vendor),
        acceptance=acceptance,
        cases=tuple(
            Case(
                id=f"{operation}-{index}",
                question=f"{operation} case {index}",
                language="cs",
                category="orders",
                kind="sum" if operation == "refusal" else operation,
                principal_id="reader",
                collection_ids=("orders",),
                authorized=() if operation == "refusal" else (ledger, vendor),
                expected=label,
            )
            for operation, label in labels.items()
            for index in range(repeats)
        ),
    )


def _runs(study: Study) -> dict[str, Run]:
    answers = tuple(
        Answer(
            **case.model_dump(include={"id", "question", "principal_id", "collection_ids"}),
            status=case.expected.status,
            access="verified",
            coverage_verified=case.expected.status == "complete",
            reason=case.expected.reason,
            total=case.expected.total,
            unit=case.expected.unit,
            latency_ms=study.protocol.deadline_ms,
            items=tuple(
                AnswerItem(values=item.values, citations=tuple(group[0] for group in item.proofs))
                for item in case.expected.items
            ),
        )
        for case in study.cases
    )
    return {
        arm: Run(
            arm=arm,
            lock_sha256="fixture-lock",
            corpus=study.corpus,
            protocol=study.protocol,
            graph_empty=arm != "G",
            extracts_facts=arm == "G",
            answers=answers,
        )
        for arm in ARMS
    }


def test_correctness_is_reported_for_each_operation_within_a_category():
    study = _study(repeats=1)
    runs = _runs(study)
    runs["C"] = runs["C"].model_copy(
        update={
            "answers": tuple(
                answer.model_copy(update={"total": "9.99"}) if answer.id == "sum-0" else answer
                for answer in runs["C"].answers
            )
        }
    )

    report = evaluate(study, runs, "fixture-lock", "C", margin=0.1)

    operations = {row["kind"]: row for row in report["classes"]}
    assert operations["list"]["arms"]["C"]["accuracy"] == 1
    assert operations["refusal"]["arms"]["C"]["accuracy"] == 1
    assert operations["sum"]["arms"]["C"]["accuracy"] == 0
    assert operations["sum"]["versus_graph"]["C"]["difference"] == -1
    assert operations["sum"]["per_reader"]["reader"] == {
        "cases": 1,
        "accuracy": {"A": 1, "B": 1, "C": 0, "G": 1},
        "meets_minimum_accuracy": None,
    }


def test_unverified_graph_total_blocks_the_comparison():
    study = _study(
        repeats=4,
        acceptance=Acceptance(candidate="C", categories={"orders": CategoryAcceptance(margin=0.8, minimum_accuracy=1)}),
    )
    runs = _runs(study)
    assert evaluate(study, runs, "fixture-lock")["pass"]

    runs["G"] = runs["G"].model_copy(
        update={
            "answers": tuple(
                answer.model_copy(update={"coverage_verified": False}) if answer.id == "sum-0" else answer
                for answer in runs["G"].answers
            )
        }
    )
    report = evaluate(study, runs, "fixture-lock")

    assert report["unverified_complete_answers"]["G"] == 1
    assert not report["pass"]


def test_paired_noninferiority_cannot_pass_below_the_locked_accuracy_floor():
    study = _study(
        repeats=42,
        acceptance=Acceptance(
            candidate="C", categories={"orders": CategoryAcceptance(margin=0.1, minimum_accuracy=0.9)}
        ),
    )
    runs = {
        arm: run.model_copy(
            update={
                "answers": tuple(
                    Answer(
                        **case.model_dump(include={"id", "question", "principal_id", "collection_ids"}),
                        status="incomplete",
                        access="verified",
                    )
                    for case in study.cases
                )
            }
        )
        for arm, run in _runs(study).items()
    }

    report = evaluate(study, runs, "fixture-lock")

    assert not report["pass"]
    assert report["acceptance_locked"]
    assert all(row["versus_graph"]["C"]["verdict"] == "noninferior" for row in report["classes"])
    assert all(row["arms"]["C"]["accuracy"] == row["arms"]["G"]["accuracy"] == 0 for row in report["classes"])
    assert all(row["minimum_accuracy"] == 0.9 and not row["meets_minimum_accuracy"] for row in report["classes"])

    legacy = evaluate(_study(repeats=42), runs, "fixture-lock", "C", margin=0.1)
    assert not legacy["pass"]
    assert not legacy["acceptance_locked"]
    assert legacy["acceptance_reason"]
    assert all(row["versus_graph"]["C"]["verdict"] == "noninferior" for row in legacy["classes"])


def test_late_answers_are_counted_once_as_timeouts_and_keep_access_evidence():
    study = _study(
        repeats=4,
        acceptance=Acceptance(candidate="C", categories={"orders": CategoryAcceptance(margin=0.8, minimum_accuracy=1)}),
    )
    runs = _runs(study)
    protected = Citation(collection_id="private", file_id="ledger", revision="1", locator="line:2")
    runs["C"] = runs["C"].model_copy(
        update={
            "answers": tuple(
                answer.model_copy(
                    update={
                        "latency_ms": 2000,
                        "retrieved": (protected,) if answer.id == "list-0" else (),
                        "status": "timed_out" if answer.id == "list-1" else answer.status,
                    }
                )
                for answer in runs["C"].answers
            ),
        }
    )

    report = evaluate(study, runs, "fixture-lock")

    assert not report["pass"]
    assert report["access_leaks"]["C"] == 1
    assert all(row["arms"]["C"]["accuracy"] == 0 and row["arms"]["C"]["timeouts"] == 4 for row in report["classes"])
    assert all(row["arms"]["G"]["accuracy"] == 1 and row["arms"]["G"]["timeouts"] == 0 for row in report["classes"])


def test_missing_timing_cannot_qualify_an_answer_in_a_locked_study():
    study = _study(
        repeats=42,
        acceptance=Acceptance(
            candidate="C", categories={"orders": CategoryAcceptance(margin=0.2, minimum_accuracy=0.9)}
        ),
    )
    runs = _runs(study)
    changes = {
        "A": {"refusal-0": {"status": "incomplete", "reason": None, "latency_ms": None}},
        "C": {"list-0": {"latency_ms": None}, "refusal-0": {"reason": "other", "latency_ms": None}},
        "G": {"refusal-0": {"status": "incomplete", "latency_ms": None}},
    }
    for arm, answers in changes.items():
        runs[arm] = runs[arm].model_copy(
            update={
                "answers": tuple(answer.model_copy(update=answers.get(answer.id)) for answer in runs[arm].answers),
            }
        )

    report = evaluate(study, runs, "fixture-lock")

    assert not report["pass"]
    assert report["missing_answer_timing"] == {"A": 0, "B": 0, "C": 2, "G": 1}
    assert all(row["meets_minimum_accuracy"] for row in report["classes"])
    assert all(row["versus_graph"]["C"]["verdict"] == "noninferior" for row in report["classes"])
    operations = {row["kind"]: row for row in report["classes"]}
    assert operations["list"]["arms"]["C"]["accuracy"] == 41 / 42
    assert operations["refusal"]["arms"]["G"]["accuracy"] == 41 / 42

    legacy = evaluate(study.model_copy(update={"acceptance": None}), runs, "fixture-lock", "C", margin=0.2)
    assert not legacy["pass"]
    assert next(row for row in legacy["classes"] if row["kind"] == "list")["arms"]["C"]["accuracy"] == 1


def test_a_passing_class_cannot_hide_a_reader_below_the_accuracy_floor():
    study = _study(
        repeats=100,
        acceptance=Acceptance(
            candidate="C", categories={"orders": CategoryAcceptance(margin=0.2, minimum_accuracy=0.9)}
        ),
    )
    minority_cases = tuple(
        case.model_copy(update={"id": f"{case.id}-second", "principal_id": "second-reader"})
        for case in [case for case in study.cases if case.kind == "list"][:5]
    )
    study = study.model_copy(update={"cases": study.cases + minority_cases})
    runs = _runs(study)
    runs["C"] = runs["C"].model_copy(
        update={
            "answers": tuple(
                answer.model_copy(update={"status": "incomplete", "items": (), "coverage_verified": False})
                if answer.id == "list-0" or answer.principal_id == "second-reader"
                else answer
                for answer in runs["C"].answers
            )
        }
    )

    report = evaluate(study, runs, "fixture-lock")

    assert not report["pass"]
    lists = next(row for row in report["classes"] if row["kind"] == "list")
    assert lists["versus_graph"]["C"]["verdict"] == "noninferior"
    assert lists["arms"]["C"]["accuracy"] == 99 / 105
    assert lists["meets_minimum_accuracy"]
    assert lists["per_reader"]["reader"]["accuracy"]["C"] == 99 / 100
    assert lists["per_reader"]["reader"]["meets_minimum_accuracy"]
    assert lists["per_reader"]["second-reader"]["accuracy"]["C"] == 0
    assert not lists["per_reader"]["second-reader"]["meets_minimum_accuracy"]
