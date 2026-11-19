from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.secret_masking import MASKED_HEADER_VALUE, mask_credential_fields, mask_secret_headers

CASES = json.loads((Path(__file__).parent / "fixtures" / "secret_header_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_mask_matches_the_shared_cases(case):
    source = copy.deepcopy(case["input"])
    assert mask_secret_headers(source) == case["expected"]
    assert source == case["input"]


def test_unchanged_values_are_returned_as_the_same_object():
    plain = {"token_count": 3, "nested": {"headers_count": 2}}
    assert mask_secret_headers(plain) is plain


def test_masked_value_is_the_web_placeholder():
    assert MASKED_HEADER_VALUE == "•" * 8


def test_mask_credential_fields_hides_credential_keys_and_counts_them():
    masked, hidden = mask_credential_fields({"name": "x", "api_key": "s", "nested": [{"password": "p", "keep": 1}]})
    assert masked == {"name": "x", "api_key": "(hidden)", "nested": [{"password": "(hidden)", "keep": 1}]}
    assert hidden == 2


def test_mask_credential_fields_hides_camel_case_pairs_and_url_credentials():
    masked, hidden = mask_credential_fields(
        {
            "accessToken": "a",
            "clientSecret": "b",
            "apiKey": "c",
            "headers": [{"name": "X-Auth-Token", "value": "d"}, {"name": "Accept", "value": "ok"}],
            "endpoint": "https://user:pw@example.com/x?token=abc&page=2",
            "keep": "plain",
        }
    )
    assert masked["accessToken"] == masked["clientSecret"] == masked["apiKey"] == "(hidden)"
    assert masked["headers"] == [{"name": "X-Auth-Token", "value": "(hidden)"}, {"name": "Accept", "value": "ok"}]
    assert masked["endpoint"] == "https://(hidden)@example.com/x?token=(hidden)&page=2"
    assert masked["keep"] == "plain"
    assert hidden == 6
