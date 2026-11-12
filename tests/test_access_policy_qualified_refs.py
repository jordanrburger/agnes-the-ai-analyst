import pytest

from src.access_policy_validate import PolicyValidationError, validate_policy_sql

CASES_REFUSED = [
    "SELECT * FROM other_catalog.main.orders",
    "SELECT * FROM other_schema.orders",
    "SELECT * FROM jira.main.mapping_t",
]
CASES_ALLOWED = [
    "SELECT * FROM orders WHERE region = $user_email",
    "SELECT * FROM main.orders WHERE region = $user_email",
]


@pytest.fixture
def validate_body():
    def _validate(sql, *, table_name, mapping_table_names):
        return validate_policy_sql(
            sql,
            table_id=table_name,
            table_name=table_name,
            mapping_table_names=set(mapping_table_names),
            for_remote=False,
        )

    return _validate


@pytest.mark.parametrize("body", CASES_REFUSED)
def test_qualified_refused(validate_body, body):
    with pytest.raises(PolicyValidationError) as info:
        validate_body(body, table_name="orders", mapping_table_names={"mapping_t"})
    assert info.value.reason == "policy_qualified_table_reference"


@pytest.mark.parametrize("body", CASES_ALLOWED)
def test_unqualified_or_main_allowed(validate_body, body):
    assert validate_body(body, table_name="orders", mapping_table_names={"mapping_t"}) is None
