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
    template = "Check it.\n\nDraft reply:\n$quote.output.reply\nCustomer: $intake.output.customer"
    assert split_task(template) == [
        {"text": "Check it."},
        {"label": "Draft reply", "value": "$quote.output.reply"},
        {"label": "Customer", "value": "$intake.output.customer"},
    ]
    assert split_task("Read the plan.\n[plan]: $x.output.url") is None


def test_a_task_with_a_code_fence_is_never_split():
    assert split_task("````\n```\nKey: $x.output.y\n````\nCustomer: $intake.output.customer") is None
    assert split_task("10. Review the draft:\n    ```\n    Customer: $a.output.b\n    ```\nOrder: $a.output.c") is None
    assert split_task("Check it.\n    ```\nCustomer: $a.output.b") is None
    assert split_task("> ```\n> code\n> ```\nCustomer: $a.output.b") is None
