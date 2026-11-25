from typing import Literal

from scripts.eval.search_pilot_parity import (
    ARMS,
    Answer,
    AnswerItem,
    Case,
    Citation,
    Label,
    LabeledItem,
    Protocol,
    Revision,
    Run,
    Study,
    evaluate,
)


def _study(repeats: int) -> Study:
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


def test_unverified_graph_total_blocks_the_comparison():
    study = _study(repeats=4)
    runs = _runs(study)
    assert evaluate(study, runs, "fixture-lock", "C", margin=0.8)["pass"]

    runs["G"] = runs["G"].model_copy(
        update={
            "answers": tuple(
                answer.model_copy(update={"coverage_verified": False}) if answer.id == "sum-0" else answer
                for answer in runs["G"].answers
            )
        }
    )
    report = evaluate(study, runs, "fixture-lock", "C", margin=0.8)

    assert report["unverified_complete_answers"]["G"] == 1
    assert not report["pass"]
