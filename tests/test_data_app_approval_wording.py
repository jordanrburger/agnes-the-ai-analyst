from __future__ import annotations

from unittest import mock

import pytest

from src.data_apps.approval_wording import ApprovalWordingError, parse_approval, render

PARAMS = ["period", "subunit", "finding_pks", "reason", "resolver", "amount", "currency", "note"]
WORDING = {
    "question": "Accept {finding_pks|count} findings for {subunit|label} in {period|month} with this reason?",
    "verb": "Accept",
    "facts": [
        {"label": "Reason", "value": "{reason}"},
        {"label": "Amount", "value": "{amount|money:currency}"},
        {"label": "Note", "value": "{note}"},
    ],
    "note": "Recorded on the certification.",
    "labels": {"subunit": {"ACME-01": "Acme CZ"}},
}


def test_an_app_declares_how_its_write_reads_and_agnes_fills_in_the_values():
    wording = parse_approval(WORDING, "resolve-close-findings", PARAMS)
    card = render(
        wording,
        {
            "period": "202611",
            "subunit": "ACME-01",
            "finding_pks": "a,b, c",
            "reason": "Foreign partners",
            "amount": -25300,
            "currency": "CZK",
        },
    )
    assert card["headline"] == "Accept 3 findings for Acme CZ in November 2026 with this reason?"
    assert card["allow_label"] == "Accept"
    assert card["facts"] == [
        {"label": "Reason", "value": "Foreign partners"},
        {"label": "Amount", "value": "−Kč25,300"},
    ]
    assert card["notes"] == ["Recorded on the certification."]


@pytest.mark.parametrize(
    ("noun", "pks", "reads"),
    [("finding", "a", "1 finding"), ("finding", "a,b", "2 findings"), ("company", "a,b", "2 companies"),
     ("process", "a,b", "2 processes")],
)
def test_a_count_can_carry_its_noun_so_one_reads_right(noun, pks, reads):
    wording = parse_approval({**WORDING, "question": f"Accept {{finding_pks|count:{noun}}}?"}, "x", PARAMS)
    assert render(wording, {"finding_pks": pks})["headline"] == f"Accept {reads}?"


def test_a_value_without_a_label_shows_as_given():
    wording = parse_approval(WORDING, "resolve-close-findings", PARAMS)
    assert "for OTHER-02 in" in render(wording, {"subunit": "OTHER-02", "period": "2026-11"})["headline"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"question": "Accept {nope}?"}, "action_approval_unknown_parameter"),
        ({"question": "Accept {reason|shout}?"}, "action_approval_unknown_filter"),
        ({"facts": [{"label": "Amount", "value": "{amount|money}"}]}, "action_approval_money_needs_currency"),
        ({"verb": ""}, "action_approval_invalid"),
        ({"extra": 1}, "action_approval_invalid"),
        ({"labels": {"nope": {"a": "b"}}}, "action_approval_invalid"),
    ],
)
def test_wording_agnes_cant_render_is_refused_when_the_app_syncs(change, code):
    with pytest.raises(ApprovalWordingError) as refused:
        parse_approval({**WORDING, **change}, "resolve-close-findings", PARAMS)
    assert refused.value.code == code


def test_the_approval_card_uses_the_apps_words_and_says_where_it_runs():
    from app.chat.approval_plain import build_plain_preview

    wording = render(parse_approval(WORDING, "resolve-close-findings", PARAMS), {"subunit": "ACME-01", "period": "202611", "finding_pks": "a"})
    with mock.patch(
        "src.data_apps.views_service.action_approval_preview", return_value={**wording, "app": "Finance"}
    ):
        preview = build_plain_preview(
            "mcp__agnes__data_app_action_call",
            {"slug": "finance", "action": "resolve-close-findings", "parameters": {"subunit": "ACME-01"}},
        )
    assert preview["headline"] == "Accept 1 findings for Acme CZ in November 2026 with this reason?"
    assert preview["allow_label"] == "Accept"
    assert "Runs in Finance as you." in preview["notes"]


def test_without_app_words_the_card_keeps_its_generic_wording():
    from app.chat.approval_plain import build_plain_preview

    with mock.patch("src.data_apps.views_service.action_approval_preview", return_value=None):
        preview = build_plain_preview(
            "mcp__agnes__data_app_action_call", {"slug": "finance", "action": "x", "parameters": {}}
        )
    assert preview["allow_label"] is None and preview["facts"] == []
