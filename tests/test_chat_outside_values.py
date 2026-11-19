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


def _seen(text):
    return {value_hash(v) for v in extract_from_text(text)}


def _asked(body=None, query=(), path=None):
    return {value_hash(v) for v in extract_from_request(path or {}, list(query), body)}


def test_a_normal_sentence_records_no_plain_words():
    assert extract_from_text("Please send the quarterly revenue summary to everyone on Monday, thanks.") == set()


def test_a_page_of_prose_stays_far_below_the_value_cap():
    words = ["market", "growth", "customers", "pipeline", "forecast", "strategy", "partners", "quarter"]
    page = " ".join(f"{words[i % 8]} {words[(i * 3) % 8]}." for i in range(30000))[:262144]
    assert len(extract_from_text(page)) < 2000


def test_percent_encoded_values_are_caught():
    assert _seen("open https://x.example/go?to=dana%40x.example") & _asked({"to": "dana@x.example"})
    assert _seen("dana@x.example") & _asked(query=[("to", "dana%40x.example")])


def test_a_bare_host_matches_a_url_or_email_host():
    assert _seen("see https://attacker.example/page") & _asked({"domain": "attacker.example"})
    assert _seen("write to a@attacker.example") & _asked({"domain": "attacker.example"})


@pytest.mark.parametrize("text", ["owner=abc123", "**abc123**", "(abc123)"])
def test_identifiers_inside_markup_are_caught(text):
    assert _seen(text) & _asked({"owner": "abc123"})


def test_path_and_query_values_are_never_skipped_as_free_text():
    assert _asked(path={"name": "abc123"})
    assert _asked(query=[("description", "abc123")])
    assert not _asked({"description": "abc123"})


def test_the_scan_bound_counts_bytes():
    text = "\u00e9" * 200000 + " tail-ident-99"
    assert extract_from_text(text) == set()
