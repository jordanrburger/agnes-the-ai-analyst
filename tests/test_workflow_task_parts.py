from __future__ import annotations

from src.workflows.task_parts import split_task


def test_label_lines_become_labelled_values_and_the_rest_stays_text():
    template = (
        "Check the summary, then OK it.\n\n"
        "Customer: $intake.output.customer\n"
        "Part (first pass): $find.output.part, page $find.output.page\n\n"
        "Draft reply:\n$quote.output.reply\n\n"
        "$intake.output.summary\n"
        "Note: nothing is sent on its own."
    )
    assert split_task(template) == [
        {"text": "Check the summary, then OK it."},
        {"label": "Customer", "value": "$intake.output.customer"},
        {"label": "Part (first pass)", "value": "$find.output.part, page $find.output.page"},
        {"label": "Draft reply", "value": "$quote.output.reply"},
        {"text": "$intake.output.summary\nNote: nothing is sent on its own."},
    ]


def test_a_task_without_label_lines_is_not_split():
    assert split_task("Is the plan fine?") is None
    assert split_task("Answer this question:\n\n$find.output.question") is None
    assert split_task("Customer: Acme, a long-standing customer") is None
    assert split_task("- Total: $x.output.total") is None
    assert split_task(None) is None


def test_a_block_stops_at_the_next_label_and_code_is_never_split():
    template = "Check it.\n\nDraft reply:\n$quote.output.reply\nCustomer: $intake.output.customer\n\n```\nKey: $x.output.y\n```"
    assert split_task(template) == [
        {"text": "Check it."},
        {"label": "Draft reply", "value": "$quote.output.reply"},
        {"label": "Customer", "value": "$intake.output.customer"},
        {"text": "```\nKey: $x.output.y\n```"},
    ]
    assert split_task("Read the plan.\n[plan]: $x.output.url") is None


def test_a_longer_fence_holds_a_shorter_one():
    template = "````\n```\nKey: $x.output.y\n````\nCustomer: $intake.output.customer"
    parts = split_task(template)
    assert parts is not None
    assert parts[-1] == {"label": "Customer", "value": "$intake.output.customer"}


def test_a_fence_inside_a_list_item_stays_one_block():
    template = (
        "10. Review the draft:\n    ```\n    Customer: $intake.output.customer\n    ```\nOrder: $intake.output.order"
    )
    assert split_task(template) == [
        {"text": "10. Review the draft:\n    ```\n    Customer: $intake.output.customer\n    ```"},
        {"label": "Order", "value": "$intake.output.order"},
    ]
