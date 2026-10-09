import json

import pytest

from src.semantic.volatile_counts import find_volatile_counts, nouns_from_document

NOUNS = ["instance", "opportunity", "glossary term", "orders", *nouns_from_document({})]


@pytest.mark.parametrize(
    "text, number",
    [
        ("There are 7 instances in CRM.", "7"),
        ("The pipeline holds 62 current opportunities.", "62"),
        ("We track 16 glossary terms.", "16"),
        ("About 1,250 orders a day.", "1,250"),
        pytest.param("There are 12 datasets.", "12", id="generic-dataset"),
        pytest.param("The table holds 40 rows.", "40", id="generic-row"),
        pytest.param("Orders has 8 columns.", "8", id="generic-column"),
        pytest.param("We keep 3 glossary entries.", "3", id="generic-entry"),
    ],
)
def test_counts_next_to_a_known_noun_are_found(text, number):
    found = find_volatile_counts(text, NOUNS)
    assert [f.number for f in found] == [number]


@pytest.mark.parametrize(
    "text",
    [
        "Orders before 2019 instances were migrated.",
        "Use the 3rd instance.",
        "Placeholder rows dated 1900-01-01 inflate sums.",
        "One instance per tenant.",
        "1 instance is the sentinel.",
        "The value '7 instances' is a label, not a count.",
        "Duration is 5 hours per opportunity.",
        "Version v2 instances are retired.",
        "Rows with status 0 are placeholders.",
        "Tables archived in 2019 rows were dropped.",
        "Use the 3rd column.",
        "1 row is the sentinel.",
        "The value '40 rows' is a label, not a count.",
    ],
)
def test_allowed_numbers_pass(text):
    assert find_volatile_counts(text, NOUNS) == []


def test_no_nouns_means_no_findings():
    assert find_volatile_counts("There are 7 instances.", []) == []


def test_nouns_come_from_datasets_and_glossary():
    doc = {
        "semantic_model": [
            {
                "name": "crm",
                "datasets": [{"name": "crm_opportunity", "source": "in.c-crm.opportunity"}],
                "custom_extensions": [
                    {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "Instance", "definition": "x"}]})}
                ],
            }
        ]
    }
    nouns = nouns_from_document(doc)
    assert "crm opportunity" in nouns
    assert "opportunity" in nouns
    assert "instance" in nouns


def test_digit_run_beyond_the_int_conversion_limit_is_reported_not_raised():
    found = find_volatile_counts("9" * 5000 + " instances", NOUNS)
    assert [f.number for f in found] == ["9" * 5000]


def test_long_run_of_zeros_is_not_a_count():
    assert find_volatile_counts("0" * 5000 + " instances", NOUNS) == []
