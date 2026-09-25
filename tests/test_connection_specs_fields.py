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

import pathlib
import re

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
def test_the_sample_is_exactly_the_declared_required_set(source_type):
    """The drift the per-key test below cannot see (Copilot on #2438's PR).

    That test removes each DECLARED required key and asserts the validator
    refuses. If a validator gains a NEW required key, the natural repair is
    to add it to ``COMPLETE_CONFIGS`` so the sample keeps validating — and
    every assertion there still passes while ``spec.required`` silently omits
    it, which is exactly the stale ``--help`` shape these declarations exist
    to prevent. Since the sample is minimal by construction, requiring the two
    sets to be EQUAL closes that direction.
    """
    assert set(COMPLETE_CONFIGS[source_type]) == set(connection_spec(source_type).required)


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


@pytest.mark.parametrize("source_type", connection_source_types())
def test_a_type_with_no_slot_of_its_own_says_where_the_credential_lives(source_type):
    """``uses_connection_secret=False`` means ``PUT .../{id}/secret`` writes
    dead storage for this type, so its ``secret_help`` must point somewhere
    other than that command — otherwise the "here is what to run next" line
    sends the operator straight back into the false success the flag exists
    to prevent."""
    spec = connection_spec(source_type)
    if spec.uses_connection_secret:
        return
    assert "agnes admin connection secret" not in spec.secret_help


def test_bigquery_is_the_type_authenticated_instance_wide():
    """A pin, not a tautology: nothing under `connectors/bigquery/` reads a
    connection's vault slot (it resolves ADC, then the
    BIGQUERY_SERVICE_ACCOUNT_JSON datasource secret), which is what makes a
    write there dead storage. If that ever changes, flip the flag — and this
    is where the reader finds out it is a claim about the connector."""
    assert connection_spec("bigquery").uses_connection_secret is False
    for other in set(connection_source_types()) - {"bigquery"}:
        assert connection_spec(other).uses_connection_secret is True, (
            f"{other} now declares no connection credential of its own — if that is right, "
            "add it to this test; if not, the flag is wrong"
        )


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


class TestConfigCarriesNoCredentials:
    """`config` is stored on the row as-is and is readable by every admin
    surface that lists connections — and `agnes admin connection add
    --config` also puts it on argv, the exact exposure `--token` was removed
    to close. A credential belongs in a vault slot (Copilot on #2438's PR).

    Enforced in `validate_connection_config`, which is what BOTH the admin
    API and the CLI's local pre-validation call, so the two cannot drift.
    """

    @pytest.mark.parametrize(
        "field",
        ["password", "token", "private_key", "passphrase", "client_secret", "api_key", "secret"],
    )
    def test_a_credential_value_is_refused(self, field):
        cfg = {**COMPLETE_CONFIGS["snowflake"], field: "s3cret"}
        with pytest.raises(ValueError, match="must not contain credential values"):
            validate_connection_config("snowflake", cfg)

    def test_the_offending_field_is_named(self):
        cfg = {**COMPLETE_CONFIGS["snowflake"], "private_key": "x"}
        with pytest.raises(ValueError, match="private_key"):
            validate_connection_config("snowflake", cfg)

    def test_the_check_is_case_insensitive(self):
        cfg = {**COMPLETE_CONFIGS["snowflake"], "PASSWORD": "x"}
        with pytest.raises(ValueError, match="must not contain credential values"):
            validate_connection_config("snowflake", cfg)

    @pytest.mark.parametrize(
        "field",
        ["token_env", "private_key_env", "private_key_passphrase_env", "cert_private_key_env"],
    )
    def test_a_secret_REF_name_is_still_accepted(self, field):
        """The supported way to point at a credential: a NAME, not a value.
        Separately gated by the admin API's allowlist, so refusing it here
        would break the mechanism rather than protect it."""
        cfg = validate_connection_config("snowflake", {**COMPLETE_CONFIGS["snowflake"], field: "SNOWFLAKE_PASSWORD"})
        assert cfg[field] == "SNOWFLAKE_PASSWORD"

    @pytest.mark.parametrize("source_type", connection_source_types())
    def test_it_applies_to_every_source_type(self, source_type):
        """The rule is about where secrets live, not about any one shape, so
        a new connector inherits it without opting in."""
        cfg = {**COMPLETE_CONFIGS[source_type], "password": "s3cret"}
        with pytest.raises(ValueError, match="must not contain credential values"):
            validate_connection_config(source_type, cfg)

    def test_a_clean_config_is_unaffected(self):
        for source_type in connection_source_types():
            validate_connection_config(source_type, dict(COMPLETE_CONFIGS[source_type]))


class TestResolverUsesDefaultOnlyMatchesTheCode:
    """`resolver_uses_default_only` is a claim about a connector, so derive
    it from the connector rather than restating it here.

    The first cut defaulted the flag to True and opted `keboola` out, which
    made it an assumption about every type instead of a fact about three —
    SharePoint resolves an explicit row and got warned about anyway (Devin
    Review on the PR). A hand-maintained list would have encoded that
    mistake just as happily, which is why this greps.
    """

    #: A type resolves "the default" iff something calls
    #: `resolve_source_connection("<type>")` — that helper IS
    #: `repo.get_default(source_type)`.
    _CALL = re.compile(r'resolve_source_connection\(\s*["\']([a-z_]+)["\']')

    def _types_resolved_by_default(self) -> set[str]:
        root = pathlib.Path(__file__).resolve().parents[1]
        found: set[str] = set()
        for pkg in ("connectors", "src", "app", "services", "cli"):
            for path in (root / pkg).rglob("*.py"):
                # The helper's own definition and docstring name every type.
                if path == root / "src" / "connection_resolver.py":
                    continue
                found.update(self._CALL.findall(path.read_text(encoding="utf-8")))
        return found

    def test_the_flag_matches_what_the_connectors_do(self):
        resolved_by_default = self._types_resolved_by_default()
        # Sanity: the grep found something, so a silent zero match cannot
        # make this test vacuously green.
        assert resolved_by_default, "no resolve_source_connection call sites found — the pattern is stale"

        for source_type in connection_source_types():
            declared = connection_spec(source_type).resolver_uses_default_only
            actual = source_type in resolved_by_default
            assert declared == actual, (
                f"{source_type} declares resolver_uses_default_only={declared} but "
                f"{'does' if actual else 'does not'} resolve via resolve_source_connection(). "
                "A wrong True tells an operator their working connection is unreachable."
            )
