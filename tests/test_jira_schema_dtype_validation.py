"""Unit tests for issue #1395 — unrecognized dtypes in a Jira schema dict.

``get_pyarrow_schema`` mapped any unrecognized dtype string to ``pa.string()``
via its ``else`` branch, and ``apply_schema``'s conversion loop had no
``else`` at all, so an unknown dtype silently skipped type conversion. A
typo'd dtype in any of the schema dicts therefore produced a wrong-typed
parquet column with no error anywhere in the pipeline — see the issue for the
full reproduction table.

Both functions now reject an unrecognized dtype with a ``ValueError`` naming
the offending column, the bad value, and the accepted set — at schema-mapping
time, before any row data is touched, so a typo in one schema dict fails the
one table that carries it rather than corrupting a column silently.
"""

import pandas as pd
import pytest

from connectors.jira.transform import (
    ATTACHMENTS_SCHEMA,
    CHANGELOG_SCHEMA,
    COMMENTS_SCHEMA,
    ISSUELINKS_SCHEMA,
    ISSUES_SCHEMA,
    ORGANIZATIONS_SCHEMA,
    REMOTE_LINKS_SCHEMA,
    apply_schema,
    get_pyarrow_schema,
)

ALL_SCHEMA_DICTS = {
    "ISSUES_SCHEMA": ISSUES_SCHEMA,
    "ORGANIZATIONS_SCHEMA": ORGANIZATIONS_SCHEMA,
    "COMMENTS_SCHEMA": COMMENTS_SCHEMA,
    "ATTACHMENTS_SCHEMA": ATTACHMENTS_SCHEMA,
    "CHANGELOG_SCHEMA": CHANGELOG_SCHEMA,
    "ISSUELINKS_SCHEMA": ISSUELINKS_SCHEMA,
    "REMOTE_LINKS_SCHEMA": REMOTE_LINKS_SCHEMA,
}


class TestUnrecognizedDtypeRejected:
    """The typo flavors from the issue's reproduction table."""

    @pytest.mark.parametrize(
        "dtype",
        [
            "boolean",  # typo for "bool"
            "datetime",  # typo for "datetime64[ns, UTC]"
            "int64",  # typo for "Int64"
            "does-not-exist",
        ],
    )
    def test_get_pyarrow_schema_raises(self, dtype):
        with pytest.raises(ValueError, match="unrecognized dtype"):
            get_pyarrow_schema({"my_col": dtype})

    @pytest.mark.parametrize(
        "dtype",
        [
            "boolean",
            "datetime",
            "int64",
            "does-not-exist",
        ],
    )
    def test_apply_schema_raises(self, dtype):
        df = pd.DataFrame({"my_col": ["1", "2"]})
        with pytest.raises(ValueError, match="unrecognized dtype"):
            apply_schema(df, {"my_col": dtype})

    def test_message_names_column_dtype_and_accepted_set(self):
        with pytest.raises(ValueError) as exc_info:
            get_pyarrow_schema({"weird_col": "boooool"})
        message = str(exc_info.value)
        assert "weird_col" in message
        assert "boooool" in message
        for accepted in ("string", "Int64", "bool", "datetime64"):
            assert accepted in message


class TestRecognizedDtypesUnchanged:
    """Every dtype the connector actually uses must keep mapping exactly as
    before — the stricter check must not reject anything legitimate."""

    def test_apply_schema_int64_conversion_unchanged(self):
        df = pd.DataFrame({"c": ["1", "x", None]})
        table = apply_schema(df, {"c": "Int64"})
        assert table.column("c").to_pylist() == [1, None, None]

    @pytest.mark.parametrize("name,schema_dict", ALL_SCHEMA_DICTS.items())
    def test_every_static_schema_dict_dtype_is_accepted(self, name, schema_dict):
        """Every dtype in every shipped schema dict must pass the stricter
        check — guards against the fix rejecting something legitimate."""
        assert get_pyarrow_schema(schema_dict).names == list(schema_dict)
