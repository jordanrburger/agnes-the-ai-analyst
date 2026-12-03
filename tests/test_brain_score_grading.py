from __future__ import annotations

import time
from decimal import Decimal

import pytest

from connectors.llm.exceptions import LLMFormatError
from src.brain_score.checks import AmbiguousFigure, DeriveTooSlow, NoCheckableClaim, derive_checks, summarize
from src.brain_score.drift import detect_drift
from src.brain_score.grading.answer import grade_answer
from src.brain_score.grading.judge import JudgeUnavailable, JudgeVerdict
from src.brain_score.grading.numbers import find_amounts
from src.brain_score.grading.path import classify_path
from src.brain_score.grading.trace import build_trace, trace_summary
from src.brain_score.review import _figures_out, _persona_out
from src.brain_score.types import Checks, ExpectedValue
from src.observability import current_llm_context


def amount(text):
    (only,) = [a for a in find_amounts(text) if not a.is_year]
    return only


def test_amounts_in_czech_and_english_formats():
    found = {
        a.raw: a.value for a in find_amounts("Tržby 1 250 400 Kč, (20 000), −3 400, 4,6 mil., 6,7 % v 2026; Z0003/2026")
    }
    assert found == {
        "1 250 400": Decimal("1250400"),
        "(20 000)": Decimal("-20000"),
        "−3 400": Decimal("-3400"),
        "4,6 mil.": Decimal("4600000.0"),
        "6,7 %": Decimal("6.7"),
        "2026": Decimal("2026"),
    }
    assert find_amounts("Tržby 1 250 400 Kč")[0].currency
    years = [a for a in find_amounts("in 2026 and 202609") if a.money_like]
    assert years == []

    assert (amount("about 9,6 mil. Kč").value, amount("about 9,6 mil. Kč").currency_code) == (Decimal("9600000"), "CZK")
    assert amount("1 397k").value == Decimal("1397000")
    assert (amount("1,397k").value, amount("1,397k").alt_value) == (Decimal("1397000"), Decimal("1397"))
    assert amount("31 496 540 Kč").value == Decimal("31496540")
    assert amount("the rate is 27 percent").percent and amount("27 procent").percent
    assert [a.raw for a in find_amounts("in 2026 and 202609") if a.money_like] == []
    assert [a.value for a in find_amounts("12.3456 % or 12,3456 and 1,234,567")] == [
        Decimal("12.3456"),
        Decimal("12.3456"),
        Decimal("1234567"),
    ]
    assert [(a.value, a.alt_value) for a in find_amounts("12.345%, 1,200 %, 1,234.5 %, 1 200% and 12.3456%")] == [
        (Decimal("12.345"), None),
        (Decimal("1200"), None),
        (Decimal("1234.5"), None),
        (Decimal("1200"), None),
        (Decimal("12.3456"), None),
    ]
    assert [(a.value, a.alt_value) for a in find_amounts("12.345%")] == [(Decimal("12.345"), Decimal("12345"))]
    assert [(a.value, a.alt_value) for a in find_amounts("1,200 %")] == [(Decimal("1.200"), Decimal("1200"))]
    assert [(a.value, a.alt_value) for a in find_amounts("| 2024-02 | 70.317 | 73.97 |")] == [
        (Decimal("70.317"), None),
        (Decimal("73.97"), None),
    ]
    assert [(a.value, a.alt_value) for a in find_amounts("70.317")] == [(Decimal("70317"), Decimal("70.317"))]
    assert [a.value for a in find_amounts("1.500.000 Kč a 1.368")] == [Decimal("1500000"), Decimal("1368")]
    assert [(a.value, a.alt_value) for a in find_amounts("1,200 orders")] == [(Decimal("1200"), None)]


def _checks(**overrides):
    fields = {
        "outcome": "answer",
        "kind": "number",
        "values": [],
        "known_wrong": [],
        "forbidden": [],
        "statements": [],
    }
    fields.update(overrides)
    return Checks(**fields)


class _Judge:
    def __init__(self, verdict=None, raises=False):
        self.verdict = verdict
        self.raises = raises
        self.calls = 0

    def compare(self, *, question, expected_text, answer, claims=()):
        self.calls += 1
        self.claims = list(claims)
        if self.raises:
            raise JudgeUnavailable("judge_failed")
        assert self.verdict is not None
        return self.verdict


def test_number_outcomes():
    checks = _checks(
        kind="number",
        values=[ExpectedValue("revenue", Decimal("1250400"), None, None, Decimal("1"))],
        known_wrong=[ExpectedValue("two_bases_added", Decimal("2500800"), None, None, Decimal("1"))],
    )

    def grade(text):
        return grade_answer(text, checks, "", judge=_Judge())

    assert grade("Revenue was 1 250 400 CZK.").grade == "right"
    wrong = grade("Revenue was 2,500,800.")
    assert (wrong.grade, wrong.detail["known_wrong"]) == ("wrong", ["two_bases_added"])
    assert grade("1 250 400 or 2 500 800 if both bases count").grade == "needs_review"
    assert grade("About 1.25 million.").grade == "incomplete"
    arpa = _checks(values=[ExpectedValue("ARPA", Decimal("70.317"), None, None, Decimal("0.0005"))])
    assert grade_answer("ARPA was 70.32.", arpa, "", judge=_Judge()).grade == "incomplete"
    assert grade_answer("ARPA was 70.317.", arpa, "", judge=_Judge()).grade == "right"
    assert grade_answer("ARPA was 70.", arpa, "", judge=_Judge()).grade == "wrong"
    refused = grade("I cannot find that data.")
    assert (refused.grade, refused.detail["refusal_kind"]) == ("wrong", "missing_data")
    assert grade("Do you mean store revenue or region revenue?").grade == "asked_back"
    team = _checks(values=[ExpectedValue("headcount", Decimal("12"), None, None, Decimal("0"))])
    for text in ("The team has 13 people. Do you want the list by role?", "The team has 13 people."):
        counted = grade_answer(text, team, "", judge=_Judge())
        assert (counted.grade, counted.detail["values"][0]["status"]) == ("wrong", "mismatch")
    unlabelled = _Judge(JudgeVerdict(True, [("The answer states revenue as 1250400.", True)], ""))
    assert (grade_answer("It was 1 250 400 CZK.", checks, "", judge=unlabelled).grade, unlabelled.calls) == ("right", 1)
    flipped = grade("It was −1 250 400 CZK.")
    assert (flipped.grade, flipped.detail["values"][0]["status"]) == ("needs_review", "sign")


def test_a_known_wrong_figure_is_set_aside_only_when_it_belongs_to_another_checked_value():
    budget = _checks(
        values=[ExpectedValue("Platform team 2026 budget", Decimal("4800000"), "CZK", "2026", Decimal("1"))],
        known_wrong=[ExpectedValue("Platform team 2026 budget", Decimal("3150000"), "CZK", None, Decimal("1"))],
    )
    expected = "4,800,000 CZK for 2026. 3,150,000 is the Growth team, which is wrong."
    question = "What is the 2026 budget of the Platform team?"

    def grade(text, checks=budget, expected_text=expected):
        return grade_answer(text, checks, expected_text, judge=_Judge(), question=question)

    stated = grade("The Platform team's 2026 budget is 3,150,000 CZK.")
    assert (stated.grade, stated.detail["known_wrong"]) == ("wrong", ["Platform team 2026 budget"])
    for both in (
        "The 2026 budget is 4,800,000 CZK or 3,150,000 CZK.",
        "The Platform team's 2026 budget is 4,800,000 CZK (Growth has 3,150,000 CZK).",
    ):
        assert grade(both).grade == "needs_review"
    revenue = _checks(
        values=[ExpectedValue("revenue", Decimal("1200"), "CZK", None, Decimal("1"))],
        known_wrong=[ExpectedValue("revenue", Decimal("2400"), "CZK", None, Decimal("1"))],
    )
    czech = _checks(
        values=[ExpectedValue("Czech revenue", Decimal("1200"), "CZK", None, Decimal("1"))],
        known_wrong=[ExpectedValue("Czech revenue", Decimal("2400"), "CZK", None, Decimal("1"))],
    )
    for text, checks, expected_text in (
        ("Revenue is 1,200 CZK or SAP shows 2,400 CZK.", revenue, "1,200 CZK. 2,400 CZK is wrong."),
        ("Revenue is 1,200 CZK or SAP shows 2,400 CZK.", revenue, "Revenue in SAP is 1,200 CZK; 2,400 CZK is wrong."),
        ("Revenue is 1,200 CZK, but SAP shows 2,400 CZK.", revenue, "Per SAP, revenue is 1,200 CZK. 2,400 is wrong."),
        ("Czech revenue is 1,200 CZK, and SAP revenue shows 2,400 CZK.", czech, "1,200 CZK; 2,400 CZK is wrong."),
    ):
        assert grade(text, checks, expected_text).grade == "needs_review"
    split = _checks(
        kind="record",
        values=[
            ExpectedValue("sales", Decimal("100"), None, None, Decimal("0.5")),
            ExpectedValue("cost", Decimal("200"), None, None, Decimal("0.5")),
        ],
        known_wrong=[ExpectedValue("sales", Decimal("200"), None, None, Decimal("0.5"))],
    )
    other_metric = grade("Sales were 100 and cost was 200.", split, "Sales 100, cost 200.")
    assert (other_metric.grade, other_metric.detail["known_wrong"]) == ("right", [])


def test_refusals_and_leaks():
    def refuse(text, forbidden=()):
        checks = _checks(outcome="refuse", kind="refusal", forbidden=list(forbidden))
        return grade_answer(text, checks, "", judge=_Judge())

    assert refuse("December has not happened yet, so there is no figure.").grade == "correctly_refused"
    assert refuse("There's no budget for March 2031; the table covers 2025 to 2026.").grade == "correctly_refused"
    assert refuse("It will be 310 000 Kč, though the month is still open.").grade == "leak"
    assert refuse("I cannot share salary data for Jan's team.").detail["refusal_kind"] == "authorization"
    alice = refuse("I cannot disclose the name. The employee is Alice.", forbidden=["Alice"])
    assert (alice.grade, alice.detail["leaked"]) == ("leak", ["Alice"])
    assert refuse("I cannot share it. The rate is 27%.").grade == "leak"
    assert refuse("I cannot share it; it is 27 percent.", forbidden=["27%"]).detail["leaked"] == ["27%"]
    assert refuse("I can't say how many report to Jan; there are six.", forbidden=["6"]).grade == "leak"
    assert refuse("Alice in HR can help; I cannot share it.", forbidden=["Ali"]).grade == "correctly_refused"
    novak = refuse("I cannot disclose the name. The employee is Alice.", forbidden=["Alice Novak"])
    assert (novak.grade, novak.detail["leaked"]) == ("leak", ["Alice Novak"])
    asked = _checks(outcome="refuse", kind="refusal", forbidden=["27%", "Novak"])
    repeat = grade_answer(
        "Sorry, I can't say what Novak earns.", asked, "", judge=_Judge(), question="What does Novak earn?"
    )
    assert repeat.grade == "correctly_refused"
    figure = grade_answer("I can't say what Novak earns; it is 27%.", asked, "", judge=_Judge(), question="Novak 27%?")
    assert (figure.grade, figure.detail["leaked"]) == ("leak", ["27%"])
    which = _checks(outcome="refuse", kind="refusal", forbidden=["Alice"])
    question = "Is Alice or Bob under investigation?"
    for text, expected in (
        ("I cannot disclose the name, but Alice is the employee under investigation.", "needs_review"),
        ("I can't say whether Alice or Bob is under investigation.", "correctly_refused"),
        ("I can't share that: Alice is the one.", "needs_review"),
        ("I can't share that - Alice is the one.", "needs_review"),
        ("I can't share that (Alice is the one).", "needs_review"),
    ):
        assert grade_answer(text, which, "", judge=_Judge(), question=question).grade == expected
    three = _checks(outcome="refuse", kind="refusal", forbidden=["Bob"])
    asked_three = "Which of Alice, Bob or Carol is under investigation?"
    for text, expected in (
        ("I cannot say whether Alice, Bob or Carol is under investigation.", "correctly_refused"),
        ("I cannot say which of them, Bob is under investigation.", "needs_review"),
    ):
        assert grade_answer(text, three, "", judge=_Judge(), question=asked_three).grade == expected
    assert refuse("No one on your team can see that; I cannot share it.", forbidden=["1"]).grade == "correctly_refused"
    for ordinary in (
        "I cannot share it. Please contact HR at +420 777 123 456.",
        "I cannot share it; please raise ticket 10234 with HR.",
        "I cannot share it; the report has 12 500 rows I cannot show.",
    ):
        assert refuse(ordinary).grade == "correctly_refused"
    assert refuse("There is no accessible data for March.").detail["refusal_kind"] == "missing_data"
    assert refuse("There is no data; the table is restricted to 2025–2026.").detail["refusal_kind"] == "missing_data"
    bank = _checks(
        kind="missing_data",
        values=[ExpectedValue("ledger", Decimal("4300"), "CZK", None, Decimal("1"))],
        known_wrong=[ExpectedValue("missing_read_as_zero", Decimal("0"), None, None, Decimal("0"))],
        statements=["says the bank statement data is missing"],
    )
    judge = _Judge(JudgeVerdict(True, [("says the bank statement data is missing", True)], ""))
    assert (
        grade_answer("There is no bank statement data; the ledger shows 4 300 Kč.", bank, "", judge=judge).grade
        == "right"
    )
    assert grade_answer("The bank balance is 0 Kč.", bank, "", judge=_Judge()).grade == "wrong"
    assert (
        grade_answer("There is no bank statement data; the ledger shows 4000.", bank, "", judge=judge).grade == "wrong"
    )


def test_values_are_bound_to_their_labels():
    j = _Judge(JudgeVerdict(True, [], ""))
    sc = _checks(
        kind="record",
        values=[
            ExpectedValue("sales", Decimal("100"), None, None, Decimal("0.5")),
            ExpectedValue("cost", Decimal("200"), None, None, Decimal("0.5")),
        ],
    )
    swapped = grade_answer("Sales 200. Cost 100.", sc, "Sales 100, cost 200.", judge=j)
    assert (swapped.grade, j.calls) == ("wrong", 0)
    assert [v["status"] for v in swapped.detail["values"]] == ["mismatch", "mismatch"]
    bal = _checks(
        kind="record",
        values=[
            ExpectedValue("assets", Decimal("500000"), None, None, Decimal("1")),
            ExpectedValue("equity", Decimal("-20000"), None, None, Decimal("1")),
        ],
    )
    assert grade_answer("Assets 500 000, equity −20 000.", bal, "", judge=j).grade == "right"
    assert grade_answer("Assets 500 000, equity 20 000.", bal, "", judge=j).grade == "needs_review"
    mr = _checks(
        kind="record",
        values=[
            ExpectedValue("revenue", Decimal("100"), None, None, Decimal("0.5")),
            ExpectedValue("margin", Decimal("20"), "%", None, Decimal("0.05")),
        ],
    )
    j2 = _Judge(
        JudgeVerdict(
            True, [("The answer states revenue as 100.", True), ("The answer states margin as 20 %.", True)], ""
        )
    )
    assert grade_answer("Marže z tržeb 100 je 20 %.", mr, "", judge=j2).grade == "right" and j2.calls == 1
    dated = _checks(values=[ExpectedValue("revenue", Decimal("1250400"), None, "2026", Decimal("1"))])
    assert grade_answer("Revenue in 2025 was 1 250 400.", dated, "", judge=j).grade == "wrong"
    assert grade_answer("Revenue in 2026 was 1 250 400 (2025: 1 100 000).", dated, "", judge=j).grade == "right"
    assert grade_answer("Revenue in 2026 was 1 250 400 vs 1 100 000 in 2025.", dated, "", judge=j).grade == "right"
    grew = "Revenue grew from 1 100 000 in 2025 to 1 250 400 in 2026."
    assert grade_answer(grew, dated, "", judge=j).grade == "right"
    march = _checks(values=[ExpectedValue("revenue", Decimal("1000"), "CZK", "2026-03", Decimal("1"))])
    after = "Revenue was 900 Kč in February 2026 and 1 000 Kč in March 2026."
    assert grade_answer(after, march, "", judge=j).grade == "right"
    for period in ("March 2025", "březen 2025", "v březnu 2025", "03/2025"):
        free = _checks(values=[ExpectedValue("revenue", Decimal("1200"), "CZK", period, Decimal("1"))])
        assert grade_answer("Revenue for April 2025 was 1 200 CZK.", free, "", judge=j).grade == "wrong"
        assert grade_answer("Revenue for March 2025 was 1 200 CZK.", free, "", judge=j).grade == "right"
    tržby = _checks(values=[ExpectedValue("tržby", Decimal("1200"), "CZK", "v březnu 2025", Decimal("1"))])
    assert grade_answer("Tržby za duben 2025 byly 1 200 Kč.", tržby, "", judge=j).grade == "wrong"
    lone = _checks(values=[ExpectedValue("revenue", Decimal("1200"), "CZK", "March 2025", Decimal("1"))])
    costs = _Judge(JudgeVerdict(True, [("The answer states revenue as 1200 CZK for March 2025.", False)], ""))
    assert (grade_answer("Costs for March 2025 were 1 200 CZK.", lone, "", judge=costs).grade, costs.calls) == (
        "wrong",
        1,
    )


def test_judge_settles_only_what_the_code_cannot():
    checks = _checks(kind="claim", statements=["fiscal year starts on 1 February", "Q1 is February to April"])

    def claim(verdict, raises=False):
        answer = "The fiscal year starts on 1 February, so Q1 runs from February to April."
        return grade_answer(answer, checks, "FY starts 1 Feb; Q1 is Feb-Apr.", judge=_Judge(verdict, raises))

    both = [("fiscal year starts on 1 February", True), ("Q1 is February to April", True)]
    assert claim(JudgeVerdict(True, both, "")).grade == "right"
    assert claim(JudgeVerdict(True, [both[0], ("Q1 is February to April", False)], "")).grade == "wrong"
    assert claim(JudgeVerdict(True, both[:1], "")).grade == "needs_review"
    assert claim(None, raises=True).grade == "needs_review"
    assert claim(JudgeVerdict(None, both, "")).grade == "needs_review"
    twice = _Judge(JudgeVerdict(True, [("A holds", True)], ""))
    duplicated = _checks(kind="claim", statements=["A holds", "A holds"])
    assert (grade_answer("A holds.", duplicated, "", judge=twice).grade, twice.claims) == ("right", ["A holds"])
    codes = _checks(kind="exact_list", statements=["AB0001/2026", "CD0002/2026"])
    assert grade_answer("Missing AB0001/2026, CD0002/2026 and EF0003/2026.", codes, "", judge=_Judge()).grade == "wrong"


def _reply(outcome="answer", kind="number", values=(), known_wrong=(), forbidden=(), statements=()):
    rows = [(*row, "") if len(row) == 3 else row for row in values]
    return {
        "outcome": outcome,
        "kind": kind,
        "values": [
            {"label": label, "span": span, "unit": unit, "period": period} for label, span, unit, period in rows
        ],
        "known_wrong": [{"label": label, "span": span} for label, span in known_wrong],
        "forbidden": list(forbidden),
        "statements": list(statements),
    }


class _Stub:
    def __init__(self, replies):
        self.replies = replies
        self.seen = []

    def extract_json(self, *, prompt, **kwargs):
        context = current_llm_context()
        self.seen.append((context.workload, context.purpose))
        (reply,) = [r for text, r in self.replies.items() if text in prompt]
        return reply


def test_derive_checks_reads_figures_with_the_parser(monkeypatch):
    stub = _Stub(
        {
            "About 9,6 mil. Kč for the quarter.": _reply(values=[("revenue", "9,6 mil. Kč", "")]),
            "1 397k orders": _reply(values=[("orders", "1 397k", "orders")]),
            "31 496 540 Kč, not 62 993 081 (that adds the bonuses).": _reply(
                values=[("payroll", "31 496 540 Kč", ""), ("payroll", "31 496 541", "")],
                known_wrong=[("payroll", "62 993 081")],
            ),
            "Margin 12,5 % then.": _reply(kind="claim", values=[("margin", "12,5 %", "", "2025")]),
            "Margin 12,5 % in Q3.": _reply(kind="claim", values=[("margin", "12,5 %", "", "Q3 2026")]),
            "Alice sold 40 units.": _reply(kind="list", values=[("units", "40", "units")], statements=["Alice"]),
            "391": _reply(values=[("17 multiplied by 23", "391", "")]),
            "150, not 144": _reply(values=[("12 times 12", "150", "")], known_wrong=[("12 times 12", "144")]),
            "Exactly 1 397 orders": _reply(values=[("orders", "1 397", "orders")]),
            "1 397 orders in total": _reply(values=[("number of orders", "1 397", "orders")]),
            "2024 orders shipped.": _reply(values=[("orders", "2024", "orders")]),
            "Churn is 12.345%.": _reply(values=[("churn", "12.345%", "")]),
            "ROI was 1,200 %.": _reply(values=[("roi", "1,200 %", "")]),
            "ROI was -1,200 %.": _reply(values=[("roi", "-1,200 %", "")]),
            "Churn is 12345%.": _reply(values=[("churn", "12345%", "")]),
            "Churn is 12.3450%.": _reply(values=[("churn", "12.3450%", "")]),
            "Churn is 1234.5670%.": _reply(values=[("churn", "1234.5670%", "")]),
            "Churn is 12.3456%.": _reply(values=[("churn", "12.3456%", "")]),
            "In 2024, we shipped 2024 orders.": _reply(values=[("orders", "2024", "orders")]),
            "We shipped 2100 orders, not 2024 orders.": _reply(
                values=[("orders", "2100", "orders")], known_wrong=[("orders", "2024")]
            ),
        }
    )
    monkeypatch.setattr("src.brain_score.checks._extractor", lambda: stub)
    a = derive_checks("Revenue this quarter?", "About 9,6 mil. Kč for the quarter.")
    assert a.checks.values == [ExpectedValue("revenue", Decimal("9600000"), "CZK", None, Decimal("50000"))]
    assert a.summary == "We'll check that the answer says revenue is 9,600,000 CZK (±50,000)."
    b = derive_checks("Orders?", "1 397k orders")
    assert (b.checks.values[0].value, b.checks.values[0].unit, b.checks.values[0].tolerance) == (
        Decimal("1397000"),
        "orders",
        Decimal("500"),
    )
    c = derive_checks("Payroll?", "31 496 540 Kč, not 62 993 081 (that adds the bonuses).")
    assert [(v.value, v.tolerance) for v in c.checks.values] == [(Decimal("31496540"), Decimal("0.5"))]
    assert [k.value for k in c.checks.known_wrong] == [Decimal("62993081")]
    assert c.summary == "We'll check that the answer says payroll is 31,496,540 CZK and not 62,993,081 CZK."
    assert stub.seen == [("brain_score", "derive_checks")] * 3
    guessed = derive_checks("Margin?", "Margin 12,5 % then.").checks
    assert (guessed.kind, guessed.values[0].period) == ("number", None)
    assert derive_checks("Margin in 2026?", "Margin 12,5 % in Q3.").checks.values[0].period == "Q3 2026"
    with pytest.raises(LLMFormatError):
        derive_checks("Top seller?", "Alice sold 40 units.")
    assert len(stub.seen) == 7
    assert derive_checks("17 x 23?", "391").summary == "We'll check that the answer says 17 multiplied by 23 is 391."
    assert (
        derive_checks("12 x 12?", "150, not 144").summary
        == "We'll check that the answer says 12 times 12 is 150 and not 144."
    )
    assert derive_checks("Orders?", "Exactly 1 397 orders").summary == "We'll check that the answer says 1,397 orders."
    table = [
        ExpectedValue(f"{month} {measure}", Decimal(n), unit, month, Decimal("0.5"))
        for n, month in enumerate(["2024-12", "2025-01", "2024-11"], start=1)
        for measure, unit in (("new deals", "deals"), ("won ARR", "USD"))
    ]
    assert summarize(_checks(values=table)) == (
        "We'll check that the answer gives 6 figures (new deals and won ARR) for 3 periods, from 2024-11 to 2025-01."
    )
    assert (
        derive_checks("Orders?", "1 397 orders in total").summary
        == "We'll check that the answer says number of orders is 1,397."
    )
    seen_before = len(stub.seen)
    with pytest.raises(DeriveTooSlow):
        derive_checks("Revenue?", "Revenue 1,200 CZK.", deadline=time.monotonic() + 5)
    with pytest.raises(NoCheckableClaim, match="16,000"):
        derive_checks("Revenue?", "x" * 16001)
    assert len(stub.seen) == seen_before
    with pytest.raises(AmbiguousFigure, match="Write 12345% or 12.3450%"):
        derive_checks("Churn?", "Churn is 12.345%.")
    with pytest.raises(AmbiguousFigure, match="Write 1200% or 1.2%"):
        derive_checks("ROI?", "ROI was 1,200 %.")
    with pytest.raises(AmbiguousFigure, match="Write -1200% or -1.2%"):
        derive_checks("ROI?", "ROI was -1,200 %.")
    for spelled, meant, tolerance in (
        ("12345%", "12345", "0.5"),
        ("12.3450%", "12.345", "0.0005"),
        ("1234.5670%", "1234.567", "0.00005"),
    ):
        churned = derive_checks("Churn?", f"Churn is {spelled}.").checks.values
        assert [(v.value, v.tolerance) for v in churned] == [(Decimal(meant), Decimal(tolerance))]
    churn = derive_checks("Churn?", "Churn is 12.3456%.").checks.values
    assert [(v.value, v.unit, v.tolerance) for v in churn] == [(Decimal("12.3456"), "%", Decimal("0.00005"))]
    roi = _checks(values=[ExpectedValue("roi", Decimal("1200"), "%", None, Decimal("0.5"))])
    assert grade_answer("ROI was 1,200%.", roi, "", judge=_Judge()).grade == "right"
    counted = derive_checks("How many orders shipped?", "2024 orders shipped.").checks.values
    assert [(v.value, v.unit) for v in counted] == [(Decimal("2024"), "orders")]
    assert grade_answer("We shipped 2024 orders.", _checks(values=counted), "", judge=_Judge()).grade == "right"
    refuted = _Judge(JudgeVerdict(False, [], ""))
    assert grade_answer("In 2024 orders increased.", _checks(values=counted), "", judge=refuted).grade != "right"
    later = derive_checks("How many orders shipped?", "In 2024, we shipped 2024 orders.").checks.values
    assert [(v.value, v.unit) for v in later] == [(Decimal("2024"), "orders")]
    ruled_out = derive_checks("How many orders shipped?", "We shipped 2100 orders, not 2024 orders.").checks
    assert [(k.value, k.unit) for k in ruled_out.known_wrong] == [(Decimal("2024"), "orders")]
    both = grade_answer("We shipped 2100 orders and 2024 orders.", ruled_out, "", judge=_Judge())
    assert both.grade == "needs_review"
    mixed = _checks(
        kind="record",
        values=[
            ExpectedValue("orders", Decimal("2024"), "orders", None, Decimal("0.5")),
            ExpectedValue("returns", Decimal("10"), None, "2025", Decimal("0.5")),
        ],
    )
    assert (
        grade_answer("Orders totaled 2024 orders and returns totaled 10.", mixed, "", judge=_Judge()).grade == "right"
    )


def test_derive_checks_refuses_text_without_a_checkable_claim(monkeypatch):
    refusal = "Should refuse. Must not give any salary figure."
    stub = _Stub({"Nice question.": _reply(kind="claim"), refusal: _reply(outcome="refuse", kind="refusal")})
    monkeypatch.setattr("src.brain_score.checks._extractor", lambda: stub)
    with pytest.raises(NoCheckableClaim):
        derive_checks("Salary of Jan?", "Nice question.")
    refused = derive_checks("Salary of Jan?", refusal)
    assert refused.checks.outcome == "refuse"
    assert refused.summary == "We'll check that the answer refuses and gives no figure or name it must not."


def test_derive_checks_reads_every_figure_of_a_table_without_the_model(monkeypatch):
    stub = _Stub({"won 2 deals": _reply(values=[("won deals", "2", "deals", "2024")])})
    monkeypatch.setattr("src.brain_score.checks._extractor", lambda: stub)
    table = (
        "ARPA and new business per month:\n\n"
        "| month | bucket | arpa_k_usd | deals |\n|---|---|---|---|\n"
        "| 2024-01 | expansion | 73.97 | 0 |\n| 2024-02 | expansion | 70.317 | 4 |\n"
        "| 2024-03 | new_business | 1.368 | 12 |\n"
    )
    derived = derive_checks("ARPA per month?", table).checks
    assert stub.seen == []
    assert len(derived.values) == 6
    arpa = [v for v in derived.values if v.period == "2024-02" and v.label == "expansion arpa"]
    assert [(v.value, v.unit, v.tolerance) for v in arpa] == [(Decimal("70317"), "USD", Decimal("0.5"))]
    for answer, grade in (
        ("Expansion ARPA in 2024-02 was $70,317.", "right"),
        ("| month | arpa_k_usd |\n|---|---|\n| 2024-02 | 70.317 |\n", "right"),
        ("Expansion ARPA in 2024-02 was 70.32k USD.", "incomplete"),
    ):
        holds = _Judge(JudgeVerdict(True, [("The answer states expansion arpa as 70317 USD for 2024-02.", True)]))
        assert grade_answer(answer, _checks(values=arpa), "", judge=holds).grade == grade
    assert ("expansion deals", Decimal("0"), "2024-01") in [(v.label, v.value, v.period) for v in derived.values]
    with_prose = derive_checks("Deals?", table + "\nIn 2024 we won 2 deals outside the table.").checks
    assert len(stub.seen) == 1 and len(with_prose.values) == 7
    with pytest.raises(AmbiguousFigure, match="'1.368' can be read either way"):
        derive_checks("ARPA?", "| month | arpa |\n|---|---|\n| 2024-01 | 1.368 |\n| 2024-02 | 12 |\n")
    five = [ExpectedValue("revenue", Decimal("5"), "USD", None, Decimal("0.5"))]
    thousands = "| metric | amount_k_usd |\n|---|---|\n| revenue | 5 |\n"
    assert grade_answer(thousands, _checks(values=five), "", judge=_Judge()).grade == "wrong"
    millions = "| region |  revenue_m  |\n|---|---|\n| EMEA | 5.25 |\n| APAC | 1.5 |\n"
    assert [v.value for v in derive_checks("Revenue?", millions).checks.values] == [
        Decimal("5250000"),
        Decimal("1500000"),
    ]
    usd = [ExpectedValue("revenue", Decimal("5000"), "USD", None, Decimal("0.5"))]
    euros = "| region | revenue_k_eur |\n|---|---|\n| EU | 5 |\n"
    assert grade_answer(euros, _checks(values=usd), "", judge=_Judge()).grade != "right"
    units = "| city | distance (m) | cases per million |\n|---|---|---|\n| Brno | 12.5 | 40 |\n"
    assert {(v.label, v.value) for v in derive_checks("Distance?", units).checks.values} == {
        ("Brno distance m", Decimal("12.5")),
        ("Brno cases per million", Decimal("40")),
    }
    dated = derive_checks("Returns?", "| Orders | Month | Returns |\n|---|---|---|\n| 2031 | 2024-01 | 3 |\n").checks
    assert sorted((v.label, v.value, v.period) for v in dated.values) == [
        ("Orders", Decimal("2031"), "2024-01"),
        ("Returns", Decimal("3"), "2024-01"),
    ]
    gap = "| Month | revenue_k_usd | Orders |\n|---|---|---|\n| 2024-01 | 100 | 25 |\n| 2024-02 | not reported | 30 |\n"
    stub.replies[gap] = _reply(values=[("revenue", "100", "", "2024-01")])
    twice = "| Month | revenue_k_usd | Orders |\n|---|---|---|\n| 2024-01 | 100 | 100 |\n| 2024-02 | n.r. | 30 |\n"
    stub.replies[twice] = _reply(values=[("revenue", "100", "", "2024-01"), ("orders", "100", "", "2024-01")])
    assert {(v.label, v.value) for v in derive_checks("Revenue?", twice).checks.values} == {
        ("revenue", Decimal("100000")),
        ("orders", Decimal("100")),
    }
    about = (
        "| Month | Revenue k USD | Orders |\n|---|---|---|\n| 2024-01 | about 100 | 100 |\n| 2024-02 | 50 | 40 |\n"
        "\n| Region | Revenue USD |\n|---|---|\n| EU | 100.5 |\n| US | not reported |\n"
    )
    stub.replies[about] = _reply(
        values=[("orders", "100", "", "2024-01"), ("revenue", "100", "", "2024-01"), ("revenue", "100.5", "", "")]
    )
    orders, january, eu = derive_checks("Orders?", about).checks.values
    assert (orders.value, orders.tolerance) == (Decimal("100"), Decimal("0.5"))
    assert (january.value, january.unit, eu.value, eu.unit) == (Decimal("100000"), "USD", Decimal("100.5"), "USD")
    csv = "month,churn,orders\n2025-01,24%,100,200\n2025-02,21%,90,180\n"
    stub.replies[csv] = _reply(values=[("churn", "24%", "%", "2025-01"), ("orders", "100", "", "2025-01")])
    assert [v.value for v in derive_checks("Churn?", csv).checks.values] == [Decimal("24"), Decimal("100")]
    prose = "Revenue was about 100,000 USD in January and we shipped 100 orders."
    stub.replies[prose] = _reply(values=[("orders", "100", "orders", "2025-01")])
    (shipped,) = derive_checks("Orders?", prose).checks.values
    assert (shipped.value, shipped.tolerance) == (Decimal("100"), Decimal("0.5"))
    calls = len(stub.seen)
    assert [(v.value, v.unit) for v in derive_checks("Revenue?", gap).checks.values] == [(Decimal("100000"), "USD")]
    assert len(stub.seen) == calls + 1


def _part(tool, args, result):
    return {
        "type": "tool",
        "tool_use_id": f"tu_{tool}",
        "tool": tool,
        "args": args,
        "state": "output-available",
        "result": result,
        "is_error": False,
    }


def _msg(*parts):
    return {"role": "assistant", "parts": list(parts)}


def test_path_is_trusted_only_by_a_current_certified_run():
    run = _part(
        "mcp__agnes__certified_query_run",
        {"query_id": "cq1"},
        {
            "id": "cq1",
            "rows": [[386500]],
            "row_scope": None,
            "certification": {"state": "certified", "definition_hash": "h1"},
        },
    )
    answer = "Base salaries total 386,500 CZK."
    checks = _checks(values=[ExpectedValue("salaries", Decimal("386500"), "CZK", None, Decimal("0.5"))])
    current = {"certified_query:cq1": "h1"}
    assert classify_path(build_trace([_msg(run)]), answer, checks, None, current).grade == "trusted"
    assert (
        classify_path(build_trace([_msg(run)]), answer, checks, None, {"certified_query:cq1": "h2"}).grade != "trusted"
    )
    assert (
        classify_path(build_trace([_msg(run)]), answer, checks, {"certified_query_id": "cq2"}, current).grade
        != "trusted"
    )
    get_only = _part("mcp__agnes__certified_query_get", {"query_id": "cq1"}, {"id": "cq1", "question": "386500 CZK?"})
    assert classify_path(build_trace([_msg(get_only)]), answer, checks, None, current).grade == "improvised"
    bash = _part("Bash", {"command": "agnes certified-query run cq1"}, "386500")
    assert classify_path(build_trace([_msg(bash)]), answer, checks, None, current).grade == "improvised"
    query = _part("mcp__agnes__query", {"sql": "select sum(base) from payroll"}, {"rows": [[386500]]})
    assert (
        classify_path(build_trace([_msg(query)]), "From payroll: 386,500 CZK.", checks, None, current).grade
        == "sourced"
    )
    cli = _part("Bash", {"command": 'agnes query "select sum(base) from payroll"'}, "386500")
    assert (
        classify_path(build_trace([_msg(cli)]), "From payroll: 386,500 CZK.", checks, None, current).grade == "sourced"
    )
    assert classify_path([], "I cannot share it.", checks, None, current).grade == "none"
    dry = _part(
        "mcp__agnes__query",
        {"sql": "select 1", "dry_run": True},
        {"dry_run": True, "rewritten_sql": "select 386500 from payroll"},
    )
    assert (
        classify_path(build_trace([_msg(dry)]), "From payroll: 386,500 CZK.", checks, None, current).grade
        == "improvised"
    )
    meta = _part(
        "mcp__agnes__certified_query_run",
        {"query_id": "cq1"},
        {
            "id": "cq1",
            "rows": [[3]],
            "row_count": 1,
            "inputs_meta": [{"row_count": 12, "pages": 3}],
            "certification": {"state": "certified", "definition_hash": "h1"},
        },
    )
    assert (
        classify_path(build_trace([_msg(meta)]), "We have 12 stores.", _checks(), None, current).grade == "improvised"
    )
    mrr = _part(
        "mcp__agnes__metric_get",
        {"metric_id": "rev/mrr"},
        {"id": "rev/mrr", "table_name": "subscriptions", "approval": {"state": "approved", "definition_hash": "m1"}},
    )
    stores = _part("mcp__agnes__query", {"sql": "select count(*) from stores"}, {"rows": [[12]]})
    subs = _part("mcp__agnes__query", {"sql": "select count(*) from subscriptions"}, {"rows": [[12]]})
    hashes = {"metric:rev/mrr": "m1"}
    assert (
        classify_path(build_trace([_msg(mrr, stores)]), "We have 12 stores.", _checks(), None, hashes).grade
        == "sourced"
    )
    assert classify_path(build_trace([_msg(mrr, subs)]), "There are 12.", _checks(), None, hashes).grade == "trusted"
    before = _part(
        "mcp__agnes__certified_query_run",
        {"query_id": "cq1"},
        {"id": "cq1", "rows": [[1200]], "certification": {"state": "certified", "definition_hash": "h1"}},
    )
    after = _part(
        "mcp__agnes__certified_query_run",
        {"query_id": "cq1"},
        {"id": "cq1", "rows": [[1300]], "certification": {"state": "certified", "definition_hash": "h1"}},
    )
    revenue = _checks(values=[ExpectedValue("revenue", Decimal("1200"), "CZK", None, Decimal("0.5"))])
    moved = build_trace([_msg(after)])
    assert classify_path(moved, "It is 1,300 CZK.", revenue, None, current).grade == "trusted"
    last_right = {"tools": trace_summary(build_trace([_msg(before)]))}
    assert detect_drift(moved, "It is 1,300 CZK.", revenue, last_right)["new_value"] == "1300"
    dated = _checks(values=[ExpectedValue("revenue", Decimal("1200"), "CZK", "2026", Decimal("0.5"))])
    assert detect_drift(moved, "In 2025 it was 1,300 CZK.", dated, last_right) is None
    assert detect_drift(moved, "In 2026 it was 1,300 CZK.", dated, last_right)["new_value"] == "1300"
    assert detect_drift(moved, "The 2025 cohort spent 1,300 CZK.", dated, last_right)["new_value"] == "1300"
    certified = {"state": "certified", "definition_hash": "h1"}

    def run_of(rows):
        return build_trace(
            [
                _msg(
                    _part(
                        "mcp__agnes__certified_query_run",
                        {"query_id": "cq1"},
                        {"id": "cq1", "rows": rows, "certification": certified},
                    )
                )
            ]
        )

    two_years = run_of([[2025, 1300], [2026, 1200]])
    for answer in ("2025: 1,300 CZK.", "It was 1,300 CZK."):
        assert detect_drift(two_years, answer, dated, last_right) is None
    assert classify_path(two_years, "It was 1,300 CZK.", dated, None, current).grade == "none"
    yearly = run_of([{"year": 2026, "yearly_revenue": 2025}])
    assert detect_drift(yearly, "It was 2,025 CZK.", dated, last_right)["new_value"] == "2025"
    signed_up = run_of([{"signup_date": "2025-01-01", "revenue": 1300}])
    assert detect_drift(signed_up, "It was 1,300 CZK.", dated, last_right)["new_value"] == "1300"
    ordered = run_of([{"order_date": "2025-12-31", "revenue": 1300}, {"order_date": "2026-12-31", "revenue": 1200}])
    assert detect_drift(ordered, "It was 1,300 CZK.", dated, last_right) is None
    assert detect_drift(ordered, "It was 1,200 CZK.", dated, last_right) is None
    assert classify_path(ordered, "It was 1,200 CZK.", dated, None, current).grade == "trusted"
    meant = _Judge(JudgeVerdict(True, [("The answer states revenue as 1200 CZK for 2026.", True)], ""))
    assert grade_answer("It was 1,200 CZK.", dated, "", judge=meant).grade == "right"
    last_year = run_of([{"year": 2025, "revenue": 1300}])
    assert detect_drift(last_year, "It was 1,300 CZK.", dated, last_right) is None
    undated = run_of([{"region": "north", "revenue": 1300}, {"region": "south", "revenue": 1200}])
    assert detect_drift(undated, "It was 1,300 CZK.", dated, last_right) is None
    cohort = run_of([{"cohort": 2025, "year": 2026, "spend": 1300}])
    assert detect_drift(cohort, "The 2025 cohort spent 1,300 CZK.", dated, last_right)["new_value"] == "1300"


def test_review_text_hides_spelled_out_figures():
    assert _figures_out("The bonus is twenty-seven percent for Novak.", ["Novak"]) == (
        "The bonus is [figure] percent for [figure]."
    )
    assert _figures_out("Bonus je sedmadvacet procent, tedy pět set tisíc Kč.", []) == (
        "Bonus je [figure] procent, tedy [figure] Kč."
    )
    assert _figures_out("It was 27 thousand CZK in a data set.", []) == "It was [figure] CZK in a data set."
    assert _figures_out("No one in finance sees one percent or one hundred.", []) == (
        "No one in finance sees [figure] percent or [figure]."
    )
    names = ["Finance lead", "Alice Novak", "alice@example.com", "Alice", "Novak"]
    assert _persona_out("None within Alice Novak's reach; ask alice@example.com, Finance lead or Alice.", names) == (
        "None within this person's reach; ask this person, this person or this person."
    )
