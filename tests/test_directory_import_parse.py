from __future__ import annotations

import pytest

from src.directory.import_parse import ImportParseError, parse_csv, parse_json_rows


def test_csv_header_is_case_insensitive_and_a_byte_order_mark_is_dropped():
    parsed = parse_csv("﻿Email,Department,Job Title\nAnn@X.com,Sales/Marketing,Lead\n")
    row = parsed.rows[0]
    assert (row["email"], row["unit"], row["unit_path"], row["title"]) == ("ann@x.com", "Sales/Marketing", None, "Lead")
    assert row["present_fields"] == ["title", "unit"]


def test_the_separator_splits_only_unit_path_and_an_empty_cell_in_a_present_column_is_kept_as_empty():
    parsed = parse_csv("email,unit_path,title\na@x.com,R&D > Platform,\n", unit_path_separator=">")
    row = parsed.rows[0]
    assert (row["unit_path"], row["unit"], row["title"]) == (["R&D", "Platform"], "Platform", None)
    assert "title" in row["present_fields"]


def test_a_columns_map_beats_the_header_names_and_a_missing_email_column_is_an_error():
    parsed = parse_csv("Work Mail,Org\na@x.com,Ops\n", columns={"work mail": "email", "org": "unit"})
    assert (parsed.rows[0]["email"], parsed.rows[0]["unit"]) == ("a@x.com", "Ops")
    with pytest.raises(ImportParseError) as error:
        parse_csv("Org\nOps\n")
    assert error.value.code == "import_email_column_missing"


def test_duplicates_and_bad_emails_are_reported_not_dropped_silently():
    parsed = parse_csv("email,title\na@x.com,One\nb@x.com,Two\nA@x.com,Three\nnot-an-email,Four\n,\n")
    assert [r["title"] for r in parsed.rows] == ["Three", "Two"]
    assert parsed.duplicates == ["a@x.com"]
    assert parsed.invalid_emails == ["not-an-email"]


def test_json_rows_speak_only_for_the_keys_each_row_carries():
    parsed = parse_json_rows([{"email": "a@x.com", "title": None}, {"Email": "b@x.com", "unit": "Ops"}])
    assert [r["present_fields"] for r in parsed.rows] == [["title"], ["unit"]]


def test_an_inconsistent_last_row_is_refused_but_a_corrected_duplicate_is_not():
    with pytest.raises(ImportParseError) as error:
        parse_json_rows([{"email": "a@x.com", "unit": "Sales", "unit_path": ["Eng"]}])
    assert error.value.code == "directory_rows_inconsistent"
    ok = parse_json_rows(
        [{"email": "a@x.com", "unit": "Sales", "unit_path": ["Eng"]}, {"email": "a@x.com", "unit": "Ops"}]
    )
    assert ok.rows[0]["unit"] == "Ops"


def test_a_column_set_to_null_is_left_out_and_not_guessed_back():
    parsed = parse_csv("email,title,unit\na@x.com,Boss,Ops\n", columns={"title": None})
    assert parsed.rows[0]["present_fields"] == ["unit"]
    assert parsed.ignored == ["title"]


def test_an_email_needs_a_dot_in_its_domain_except_on_localhost():
    parsed = parse_csv("email\na@b\ndev@localhost\nok@x.com\n")
    assert [r["email"] for r in parsed.rows] == ["dev@localhost", "ok@x.com"]
    assert parsed.invalid_emails == ["a@b"]


def test_columns_naming_a_missing_header_and_repeated_headers_are_refused_by_name():
    with pytest.raises(ImportParseError) as missing:
        parse_csv("email,title\na@x.com,Boss\n", columns={"titel": "title"}, strict_columns=True)
    assert (missing.value.code, missing.value.detail["headers"]) == ("import_columns_invalid", ["titel"])
    with pytest.raises(ImportParseError) as repeated:
        parse_csv("email,Title,title\na@x.com,Boss,Chief\n")
    assert (repeated.value.code, repeated.value.detail["headers"]) == ("import_header_duplicate", ["title"])


def test_malformed_csv_is_refused_with_its_location_and_short_records_stay_allowed():
    with pytest.raises(ImportParseError) as unterminated:
        parse_csv('email,title\na@example.com,"Director\nb@example.com,Analyst\n')
    assert unterminated.value.code == "import_csv_invalid"
    assert unterminated.value.detail["record"] == 1

    with pytest.raises(ImportParseError) as wide:
        parse_csv("email,title\na@example.com,Director\nb@example.com,Director, Sales\n")
    assert (wide.value.code, wide.value.detail["record"], wide.value.detail["line"]) == ("import_csv_invalid", 2, 3)

    assert parse_csv("email,title\na@example.com\n").rows[0]["title"] is None
