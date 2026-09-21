"""Pure schema/naming primitives for app-owned tables (`src/data_apps/tables.py`).

No filesystem/DuckDB I/O anywhere in this module under test — every case
here is in-memory. The parquet-writing counterpart lives in
`tests/test_data_app_tables_store.py`.
"""

from __future__ import annotations

import json

import pytest

from src.data_apps.tables import (
    COLUMN_NAME_RE,
    SYSTEM_COLUMNS,
    TABLE_NAME_RE,
    SchemaConflict,
    SchemaError,
    diff_schema,
    parse_tables_file,
    source_name_for,
    validate_rows,
    validate_schema,
    validate_table_name,
    view_name_for,
)


def _err(exc_info) -> SchemaError:
    return exc_info.value


# --------------------------------------------------------------------------
# regexes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["answers", "q1", "a" * 41, "score_2026"])
def test_table_name_regex_accepts(name):
    assert TABLE_NAME_RE.match(name)


@pytest.mark.parametrize("name", ["", "_answers", "Answers", "1answers", "a" * 42, "an-swer", "an swer"])
def test_table_name_regex_rejects(name):
    assert not TABLE_NAME_RE.match(name)


@pytest.mark.parametrize("name", ["q1", "score", "a" * 63])
def test_column_name_regex_accepts(name):
    assert COLUMN_NAME_RE.match(name)


@pytest.mark.parametrize("name", ["", "_q1", "Q1", "1q", "a" * 64, "q 1"])
def test_column_name_regex_rejects(name):
    assert not COLUMN_NAME_RE.match(name)


def test_system_columns_shape():
    assert SYSTEM_COLUMNS == (
        ("_submission_id", "UUID"),
        ("_submitted_at", "TIMESTAMPTZ"),
        ("_submitted_by", "VARCHAR"),
    )


# --------------------------------------------------------------------------
# validate_table_name
# --------------------------------------------------------------------------


def test_validate_table_name_ok():
    assert validate_table_name("answers") == "answers"


def test_validate_table_name_rejects_leading_underscore():
    with pytest.raises(SchemaError) as exc_info:
        validate_table_name("_answers")
    assert _err(exc_info).code == "invalid_table_name"


def test_validate_table_name_rejects_non_string():
    with pytest.raises(SchemaError) as exc_info:
        validate_table_name(None)
    assert _err(exc_info).code == "invalid_table_name"


# --------------------------------------------------------------------------
# validate_schema — type allowlist
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_type,expected",
    [
        ("VARCHAR", "VARCHAR"),
        ("boolean", "BOOLEAN"),
        ("  Integer ", "INTEGER"),
        ("BIGINT", "BIGINT"),
        ("Double", "DOUBLE"),
        ("date", "DATE"),
        ("TIMESTAMP", "TIMESTAMP"),
        ("timestamptz", "TIMESTAMPTZ"),
        ("uuid", "UUID"),
        ("DECIMAL(10,2)", "DECIMAL(10,2)"),
        (" decimal( 10 , 2 ) ", "DECIMAL(10,2)"),
        ("DECIMAL(1,0)", "DECIMAL(1,0)"),
        ("DECIMAL(38,38)", "DECIMAL(38,38)"),
    ],
)
def test_validate_schema_accepts_type(raw_type, expected):
    columns, pk = validate_schema([{"name": "c", "type": raw_type}], None, max_columns=10)
    assert columns == [{"name": "c", "type": expected}]
    assert pk is None


@pytest.mark.parametrize(
    "raw_type",
    [
        "JSON",
        "BLOB",
        "VARCHAR); DROP TABLE x;--",
        "TEXT",
        "INT",
        "",
        123,
    ],
)
def test_validate_schema_rejects_unsupported_type(raw_type):
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "c", "type": raw_type}], None, max_columns=10)
    assert _err(exc_info).code == "unsupported_type"


@pytest.mark.parametrize(
    "raw_type",
    [
        "DECIMAL(0,0)",  # precision below 1
        "DECIMAL(39,2)",  # precision above 38
        "DECIMAL(10,20)",  # scale > precision
        "DECIMAL(-1,0)",  # negative precision
    ],
)
def test_validate_schema_rejects_out_of_bounds_decimal(raw_type):
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "c", "type": raw_type}], None, max_columns=10)
    assert _err(exc_info).code == "invalid_decimal"


# --------------------------------------------------------------------------
# validate_schema — column names, duplicates, reserved
# --------------------------------------------------------------------------


def test_validate_schema_rejects_invalid_column_name():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "Score", "type": "INTEGER"}], None, max_columns=10)
    assert _err(exc_info).code == "invalid_column_name"


def test_validate_schema_rejects_reserved_column_name():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "_submitted_by", "type": "VARCHAR"}], None, max_columns=10)
    assert _err(exc_info).code == "reserved_column"


def test_validate_schema_rejects_duplicate_column():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema(
            [{"name": "q1", "type": "VARCHAR"}, {"name": "q1", "type": "INTEGER"}],
            None,
            max_columns=10,
        )
    assert _err(exc_info).code == "duplicate_column"


def test_validate_schema_rejects_no_columns():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([], None, max_columns=10)
    assert _err(exc_info).code == "no_columns"


def test_validate_schema_rejects_too_many_columns():
    columns = [{"name": f"c{i}", "type": "VARCHAR"} for i in range(3)]
    with pytest.raises(SchemaError) as exc_info:
        validate_schema(columns, None, max_columns=2)
    assert _err(exc_info).code == "too_many_columns"


def test_validate_schema_rejects_primary_key_not_in_columns():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "q1", "type": "VARCHAR"}], ["missing"], max_columns=10)
    assert _err(exc_info).code == "primary_key_not_in_columns"


def test_validate_schema_rejects_a_duplicate_primary_key_column():
    with pytest.raises(SchemaError) as exc_info:
        validate_schema([{"name": "email", "type": "VARCHAR"}], ["email", "email"], max_columns=10)
    err = _err(exc_info)
    assert err.code == "duplicate_primary_key"
    assert err.detail == {"key": "email"}


def test_idempotency_key_validation_and_tag():
    from src.data_apps.tables import idempotency_part_tag, validate_idempotency_key

    assert validate_idempotency_key(None) is None
    assert validate_idempotency_key("form:2026-09-10T10:00:00Z_abc.DEF-1@x") == "form:2026-09-10T10:00:00Z_abc.DEF-1@x"
    for bad in ("", "x" * 129, "has space", "slash/y", 42, "ř"):
        with pytest.raises(SchemaError) as exc_info:
            validate_idempotency_key(bad)
        assert _err(exc_info).code == "invalid_idempotency_key"
    tag = idempotency_part_tag("submission-1")
    assert tag == idempotency_part_tag("submission-1"), "deterministic per key"
    assert tag != idempotency_part_tag("submission-2")
    assert len(tag) == 17 and tag[0] == "k" and all(c in "0123456789abcdef" for c in tag[1:])
    assert "submission-1" not in tag, "never the raw key"


def test_validate_schema_accepts_valid_primary_key():
    columns, pk = validate_schema(
        [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}],
        ["q1"],
        max_columns=10,
    )
    assert columns == [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]
    assert pk == ["q1"]


def test_validate_schema_no_primary_key_returns_none():
    _, pk = validate_schema([{"name": "q1", "type": "VARCHAR"}], None, max_columns=10)
    assert pk is None


# --------------------------------------------------------------------------
# diff_schema
# --------------------------------------------------------------------------


def test_diff_schema_identical_returns_empty():
    existing = [{"name": "q1", "type": "VARCHAR"}]
    assert diff_schema(existing, list(existing)) == []


def test_diff_schema_additive_returns_added_columns():
    existing = [{"name": "q1", "type": "VARCHAR"}]
    requested = [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]
    added = diff_schema(existing, requested)
    assert added == [{"name": "score", "type": "INTEGER"}]


def test_diff_schema_type_change_raises_conflict():
    existing = [{"name": "q1", "type": "VARCHAR"}]
    requested = [{"name": "q1", "type": "INTEGER"}]
    with pytest.raises(SchemaConflict) as exc_info:
        diff_schema(existing, requested)
    assert exc_info.value.conflicts == [{"name": "q1", "existing_type": "VARCHAR", "requested_type": "INTEGER"}]
    assert exc_info.value.removals == []


def test_diff_schema_removal_raises_conflict():
    existing = [{"name": "q1", "type": "VARCHAR"}, {"name": "q2", "type": "VARCHAR"}]
    requested = [{"name": "q1", "type": "VARCHAR"}]
    with pytest.raises(SchemaConflict) as exc_info:
        diff_schema(existing, requested)
    assert exc_info.value.conflicts == []
    assert exc_info.value.removals == ["q2"]


# --------------------------------------------------------------------------
# view_name_for / source_name_for
# --------------------------------------------------------------------------


def test_view_name_for_basic():
    assert view_name_for("survey", "answers") == "app_survey_answers"


def test_view_name_for_replaces_dashes():
    assert view_name_for("my-app", "answers") == "app_my_app_answers"


def test_view_name_for_injective_across_slugs():
    # Two distinct slugs never collapse onto the same view for the same table.
    assert view_name_for("parent--branch", "answers") != view_name_for("parent-branch", "answers")


def test_view_name_for_too_long_reports_budget():
    slug = "a" * 60
    with pytest.raises(SchemaError) as exc_info:
        view_name_for(slug, "answers")
    err = _err(exc_info)
    assert err.code == "table_id_too_long"
    assert err.detail["max"] == 64
    over = len(f"app_{slug}_answers") - 64
    assert err.detail["over_by"] == over


def test_view_name_for_at_budget_exactly_ok():
    # app_ (4) + slug + _ (1) + table == 64 exactly must pass.
    table = "answers"
    slug_len = 64 - 4 - 1 - len(table)
    slug = "a" * slug_len
    view = view_name_for(slug, table)
    assert len(view) == 64


def test_source_name_for_basic():
    assert source_name_for("app_1234567890ab") == "data_app_app_1234567890ab"


def test_source_name_for_rejects_unsafe_app_id():
    with pytest.raises(SchemaError) as exc_info:
        source_name_for("app_1234'; DROP TABLE x;--")
    assert _err(exc_info).code == "invalid_app_id"


# --------------------------------------------------------------------------
# parse_tables_file
# --------------------------------------------------------------------------


def test_parse_tables_file_ok():
    raw = json.dumps(
        {
            "tables": {
                "answers": {
                    "columns": [{"name": "q1", "type": "VARCHAR"}],
                    "primary_key": ["q1"],
                    "description": "Survey answers",
                }
            }
        }
    )
    tables = parse_tables_file(raw)
    assert set(tables) == {"answers"}
    assert tables["answers"]["columns"] == [{"name": "q1", "type": "VARCHAR"}]


def test_parse_tables_file_rejects_oversize():
    raw = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
    with pytest.raises(SchemaError) as exc_info:
        parse_tables_file(raw, max_bytes=4)
    assert _err(exc_info).code == "tables_file_too_large"


def test_parse_tables_file_rejects_invalid_json():
    with pytest.raises(SchemaError) as exc_info:
        parse_tables_file("{not json")
    assert _err(exc_info).code == "tables_file_invalid_json"


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps([]),
        json.dumps({}),
        json.dumps({"tables": []}),
        json.dumps({"tables": {"answers": "not-a-dict"}}),
        json.dumps({"tables": {"answers": ["not", "a", "dict"]}}),
    ],
)
def test_parse_tables_file_rejects_bad_shape(raw):
    with pytest.raises(SchemaError) as exc_info:
        parse_tables_file(raw)
    assert _err(exc_info).code == "tables_file_invalid_shape"


def test_parse_tables_file_does_not_validate_each_declaration():
    # An individually-invalid declaration (bad column type) is NOT rejected
    # here — the caller validates per table via `validate_schema`.
    raw = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "NOT_A_TYPE"}]}}})
    tables = parse_tables_file(raw)
    assert tables["answers"]["columns"] == [{"name": "q1", "type": "NOT_A_TYPE"}]


# --------------------------------------------------------------------------
# validate_rows
# --------------------------------------------------------------------------

DECLARED = [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]


def test_validate_rows_ok_returns_tuples_in_declared_order():
    rows = [{"score": 5, "q1": "yes"}, {"q1": "no"}]
    out = validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    assert out == [("yes", 5), ("no", None)]


def test_validate_rows_rejects_empty_list():
    with pytest.raises(SchemaError) as exc_info:
        validate_rows([], DECLARED, max_rows=10, max_bytes=10_000)
    assert _err(exc_info).code == "no_rows"


def test_validate_rows_rejects_too_many_rows():
    rows = [{"q1": "x"} for _ in range(3)]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=2, max_bytes=10_000)
    assert _err(exc_info).code == "too_many_rows"


def test_validate_rows_rejects_request_too_large():
    rows = [{"q1": "x" * 1000}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10)
    assert _err(exc_info).code == "request_too_large"


def test_validate_rows_rejects_unknown_column():
    rows = [{"nope": "x"}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    err = _err(exc_info)
    assert err.code == "unknown_column"
    assert err.detail == {"row_index": 0, "column": "nope"}


def test_validate_rows_rejects_reserved_column_key():
    rows = [{"_submitted_by": "someone"}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    err = _err(exc_info)
    assert err.code == "reserved_column"
    assert err.detail == {"row_index": 0, "column": "_submitted_by"}


def test_validate_rows_rejects_non_scalar_value():
    rows = [{"q1": {"nested": "object"}}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    err = _err(exc_info)
    assert err.code == "non_scalar_value"
    assert err.detail == {"row_index": 0, "column": "q1"}


def test_validate_rows_rejects_list_value():
    rows = [{"q1": ["a", "b"]}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    assert _err(exc_info).code == "non_scalar_value"


def test_validate_rows_allows_null_value():
    rows = [{"q1": None}]
    out = validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    assert out == [(None, None)]


def test_validate_rows_never_echoes_value_in_detail():
    rows = [{"q1": {"secret": "do-not-leak"}}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=10_000)
    detail_str = json.dumps(exc_info.value.detail)
    assert "do-not-leak" not in detail_str


def test_payload_size_is_measured_in_utf8_bytes_of_the_compact_json():
    from src.data_apps.tables import payload_size_bytes

    ascii_rows = [{"q1": "x" * 100}]
    czech_rows = [{"q1": "ř" * 100}]
    assert payload_size_bytes(ascii_rows) == len('[{"q1":"' + "x" * 100 + '"}]')
    # Bytes, not characters: `ř` is 2 UTF-8 bytes — and not the 6-character
    # `\\u0159` escape `json.dumps` would emit with its default `ensure_ascii`.
    assert payload_size_bytes(czech_rows) == payload_size_bytes(ascii_rows) + 100
    # Compact separators: the estimate is not padded by `", "` / `": "`.
    assert payload_size_bytes([{"a": 1, "b": 2}]) == len('[{"a":1,"b":2}]')


def test_validate_rows_reports_the_byte_size_it_measured():
    rows = [{"q1": "ř" * 10}]
    with pytest.raises(SchemaError) as exc_info:
        validate_rows(rows, DECLARED, max_rows=10, max_bytes=20)
    err = _err(exc_info)
    assert err.code == "request_too_large"
    assert err.detail["size_bytes"] == len(('[{"q1":"' + "ř" * 10 + '"}]').encode())


# ---------------------------------------------------------------------------
# parse_data_package_ids size bounds (Devin Review on #2599)
# ---------------------------------------------------------------------------


def test_parse_data_package_ids_rejects_oversized_list():
    from src.data_apps.tables import MAX_DATA_PACKAGE_IDS, parse_data_package_ids

    raw = json.dumps({"data_packages": [f"pkg_{i}" for i in range(MAX_DATA_PACKAGE_IDS + 1)]})
    with pytest.raises(SchemaError) as exc_info:
        parse_data_package_ids(raw)
    err = _err(exc_info)
    assert err.code == "tables_file_invalid_shape"


def test_parse_data_package_ids_rejects_oversized_id():
    from src.data_apps.tables import MAX_DATA_PACKAGE_ID_LENGTH, parse_data_package_ids

    raw = json.dumps({"data_packages": ["x" * (MAX_DATA_PACKAGE_ID_LENGTH + 1)]})
    with pytest.raises(SchemaError) as exc_info:
        parse_data_package_ids(raw)
    err = _err(exc_info)
    assert err.code == "tables_file_invalid_shape"


def test_parse_data_package_ids_accepts_within_bounds():
    from src.data_apps.tables import MAX_DATA_PACKAGE_IDS, parse_data_package_ids

    ids = [f"pkg_{i}" for i in range(MAX_DATA_PACKAGE_IDS)]
    raw = json.dumps({"data_packages": ids})
    assert parse_data_package_ids(raw) == ids
