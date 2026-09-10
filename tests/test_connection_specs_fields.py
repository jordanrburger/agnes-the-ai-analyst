"""#2438: the descriptive half of ``ConnectionSpec`` (``required`` /
``optional`` / ``hints`` / ``secret_help``) must stay honest.

``agnes admin connection add --config '<json>'`` covers every source type
with one flag; what it gives back in exchange for per-type flags is
discoverability, and these declarations are what pays that back (they drive
``agnes admin connection specs`` and every local ``add`` rejection). A
declaration that drifts from the validator is worse than none — it would
document a shape the server refuses — so this file derives the check FROM the
validator instead of restating it:

- every registered type has a sample config here (a new connector cannot
  register a spec and skip declaring its fields),
- that sample validates,
- and dropping each declared ``required`` key makes ``validate`` raise.

The last one is the ratchet: add a required key to a validator without
declaring it, or declare one the validator does not actually require, and
this fails.
"""

from __future__ import annotations

import pytest

from src.connection_specs import connection_source_types, connection_spec, validate_connection_config

#: A minimal config that satisfies each type's validator. Keyed on source
#: type, and ``test_every_registered_type_has_a_sample`` refuses to let this
#: fall behind the registry.
COMPLETE_CONFIGS: dict[str, dict] = {
    "keboola": {"stack_url": "https://connection.example.com"},
    "bigquery": {"project": "my-project"},
    "databricks": {"host": "https://dbx.example.com", "warehouse_id": "wh1"},
    "snowflake": {
        "account": "xy12345",
        "user": "svc_agnes",
        "database": "ANALYTICS",
        "warehouse": "WH_S",
    },
    "sharepoint": {"tenant_id": "tenant-1", "client_id": "client-1"},
}


def test_every_registered_type_has_a_sample():
    assert set(COMPLETE_CONFIGS) == set(connection_source_types())


@pytest.mark.parametrize("source_type", connection_source_types())
def test_the_sample_config_validates(source_type):
    """i.e. the declared required set is SUFFICIENT — a caller who supplies
    exactly what `specs` lists gets a connection, not a 400."""
    validate_connection_config(source_type, dict(COMPLETE_CONFIGS[source_type]))


@pytest.mark.parametrize("source_type", connection_source_types())
def test_every_declared_required_key_is_actually_required(source_type):
    """…and NECESSARY: drop one and the validator must refuse."""
    spec = connection_spec(source_type)
    assert spec.required, f"{source_type} declares no required keys"
    for key in spec.required:
        partial = {k: v for k, v in COMPLETE_CONFIGS[source_type].items() if k != key}
        with pytest.raises(ValueError):
            validate_connection_config(source_type, partial)


@pytest.mark.parametrize("source_type", connection_source_types())
def test_declared_keys_do_not_overlap(source_type):
    spec = connection_spec(source_type)
    assert not (set(spec.required) & set(spec.optional))


@pytest.mark.parametrize("source_type", connection_source_types())
def test_hints_only_describe_declared_keys(source_type):
    """A hint for a key nobody can pass is a wrong instruction, not a
    harmless extra."""
    spec = connection_spec(source_type)
    assert set(spec.hints) <= set(spec.required) | set(spec.optional)


@pytest.mark.parametrize("source_type", connection_source_types())
def test_every_type_says_how_to_store_its_credential(source_type):
    """Creating a connection is half the job; a connection with no
    credential cannot reach anything."""
    assert connection_spec(source_type).secret_help.strip()


def test_optional_keys_are_accepted():
    """Declared optional keys must survive validation, not be stripped."""
    cfg = validate_connection_config(
        "snowflake",
        {**COMPLETE_CONFIGS["snowflake"], "role": "ANALYST", "auth_type": "key_pair"},
    )
    assert cfg["role"] == "ANALYST"
    assert cfg["auth_type"] == "key_pair"


def test_unknown_type_raises_the_same_message_as_validation():
    with pytest.raises(ValueError, match="unknown source_type"):
        connection_spec("oracle")
