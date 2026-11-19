import pytest

from app.chat.outside_values import extract_from_request, extract_from_text, value_hash


@pytest.mark.parametrize(
    "read,requested",
    [
        ("Write to Dana@Bücher.Example now", {"email": "dana@xn--bcher-kva.example"}),
        ("see https://Evil.Example.:443/x", {"url": "https://evil.example/y"}),
        ("table analytics.churn_v2 here", {"table": "analytics.churn_v2"}),
    ],
)
def test_a_read_value_matches_its_request_form(read, requested):
    seen = {value_hash(v) for v in extract_from_text(read)}
    asked = {value_hash(v) for v in extract_from_request({}, [], requested)}
    assert seen & asked


def test_free_text_fields_are_not_checked():
    assert extract_from_request({}, [], {"description": "mail dana@outside.example"}) == set()
