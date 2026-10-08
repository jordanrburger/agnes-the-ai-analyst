"""Where an admin-editable config field may send a server-held credential (#2515).

Two controls, chosen per field by what the field actually is:

- ``ai.base_url`` stays editable (a self-hosted LiteLLM/vLLM endpoint is a
  real deployment choice) but its host must be named in
  ``AGNES_LLM_BASE_URL_HOST_ALLOWLIST``. DEFAULT-CLOSED, which costs the
  installed base nothing: the shipped ``ai.provider`` is ``anthropic``, where
  ``base_url`` is ignored outright.
- The Keboola/Databricks endpoints have exactly one correct value per
  instance, so the deployment pins them through ``AGNES_CONFIG_ENDPOINT_LOCKS``
  and the editor renders them read-only. OPT-IN: an instance that sets nothing
  behaves exactly as before.

The property under test in both halves is the same one: an admin who can edit
config must not be able to redirect a credential they never see in clear —
``${ANTHROPIC_API_KEY}``, the Keboola OAuth client secret, the Storage token,
the Databricks PAT — to a host of their choosing.

Fixture ``seeded_app`` is auto-discovered from ``tests/conftest.py`` — DO NOT
import. An autouse fixture there resets ``app.instance_config._instance_config``
before every test, so an env var set with ``monkeypatch`` is picked up by the
next ``load_instance_config()``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _startup_template_vars import BASE_VARS
from _tf_template import render_template

from src.orchestrator_security import (
    _LOCKABLE_ENDPOINT_PATHS,
    _split_host_port,
    endpoint_pin_refusal,
    get_config_endpoint_locks,
    is_attach_host_allowed,
    is_llm_base_url_host_allowed,
    is_semantic_git_host_allowed,
    normalize_endpoint,
    pinned_connection_endpoint,
)

LOCK_ENV = "AGNES_CONFIG_ENDPOINT_LOCKS"
LLM_ENV = "AGNES_LLM_BASE_URL_HOST_ALLOWLIST"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Neither control is configured unless a test says so."""
    monkeypatch.delenv(LLM_ENV, raising=False)
    monkeypatch.delenv(LOCK_ENV, raising=False)


# ---------------------------------------------------------------------------
# ai.base_url — the default-closed host allowlist
# ---------------------------------------------------------------------------


def test_unset_allowlist_refuses_every_base_url():
    """Default-closed means default-closed: unset allows NOTHING, including
    the public endpoints somebody might assume are implicitly fine."""
    assert is_llm_base_url_host_allowed("https://openrouter.ai/api/v1") is False
    assert is_llm_base_url_host_allowed("https://litellm.internal:8443") is False
    assert is_llm_base_url_host_allowed("https://attacker.example/v1") is False


def test_allowlisted_host_is_accepted(monkeypatch):
    monkeypatch.setenv(LLM_ENV, "litellm.internal,openrouter.ai")
    assert is_llm_base_url_host_allowed("https://litellm.internal/v1") is True
    assert is_llm_base_url_host_allowed("https://openrouter.ai/api/v1") is True


def test_non_allowlisted_host_is_refused_while_others_are_allowed(monkeypatch):
    """The point of the control — a set allowlist refuses the host that is
    not on it, rather than degrading to 'something is configured, allow'."""
    monkeypatch.setenv(LLM_ENV, "litellm.internal")
    assert is_llm_base_url_host_allowed("https://attacker.example/v1") is False


def test_port_matching_mirrors_the_anonymization_sibling(monkeypatch):
    """Same three-way match: exact, ported-url vs bare entry, and unported-url
    vs an entry carrying the scheme's default port. An entry that pins a port
    is NOT satisfied by a different port."""
    monkeypatch.setenv(LLM_ENV, "pinned.internal:8443")
    assert is_llm_base_url_host_allowed("https://pinned.internal:8443/v1") is True
    assert is_llm_base_url_host_allowed("https://pinned.internal:9999/v1") is False
    assert is_llm_base_url_host_allowed("https://pinned.internal/v1") is False

    monkeypatch.setenv(LLM_ENV, "bare.internal")
    assert is_llm_base_url_host_allowed("https://bare.internal:8443/v1") is True

    monkeypatch.setenv(LLM_ENV, "default.internal:443")
    assert is_llm_base_url_host_allowed("https://default.internal/v1") is True


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("[2001:db8::1]:8443", ("2001:db8::1", "8443")),
        ("[2001:db8::1]", ("2001:db8::1", "")),
        # A bare IPv6 literal is all address — an operator who writes it means
        # the host, not `2001` on port `db8::1`.
        ("2001:db8::1", ("2001:db8::1", "")),
        ("host:8443", ("host", "8443")),
        ("host", ("host", "")),
        ("HOST:8443", ("host", "8443")),
        ("  host:8443  ", ("host", "8443")),
        # Nothing we can vouch for is nothing.
        ("[2001:db8::1", ("", "")),
        ("", ("", "")),
    ],
)
def test_host_port_split_understands_ipv6(token, expected):
    """One rule reads both sides of every allowlist in this module. Splitting
    at the first colon cut an IPv6 literal at its own address separator, which
    made every bracketed endpoint unmatchable (Devin Review on PR #2636)."""
    assert _split_host_port(token) == expected


def test_ipv6_endpoint_matches_its_allowlist_entry(monkeypatch):
    monkeypatch.setenv(LLM_ENV, "[2001:db8::1]:8443")
    assert is_llm_base_url_host_allowed("https://[2001:db8::1]:8443/v1") is True
    assert is_llm_base_url_host_allowed("https://[2001:db8::1]:9999/v1") is False


def test_bare_ipv6_entry_pins_the_address_not_a_port(monkeypatch):
    monkeypatch.setenv(LLM_ENV, "2001:db8::1")
    assert is_llm_base_url_host_allowed("https://[2001:db8::1]:8443/v1") is True
    assert is_llm_base_url_host_allowed("https://[2001:db8::1]/v1") is True
    assert is_llm_base_url_host_allowed("https://[2001:db8::2]/v1") is False


def test_the_default_open_siblings_match_ipv6_too(monkeypatch):
    """Same one-line bug lived in all three matchers; the fix is shared, so
    the sweep is asserted rather than assumed."""
    monkeypatch.setenv("AGNES_REMOTE_ATTACH_HOST_ALLOWLIST", "[2001:db8::1]:8443")
    assert is_attach_host_allowed("https://[2001:db8::1]:8443") is True
    assert is_attach_host_allowed("https://[2001:db8::2]:8443") is False

    monkeypatch.setenv("AGNES_SEMANTIC_GIT_HOST_ALLOWLIST", "[2001:db8::1]")
    assert is_semantic_git_host_allowed("https://[2001:db8::1]/org/repo.git") is True
    assert is_semantic_git_host_allowed("https://[2001:db8::2]/org/repo.git") is False


def test_unparseable_or_empty_url_fails_closed(monkeypatch):
    monkeypatch.setenv(LLM_ENV, "litellm.internal")
    assert is_llm_base_url_host_allowed("") is False
    assert is_llm_base_url_host_allowed("   ") is False
    assert is_llm_base_url_host_allowed("https://host:notaport/v1") is False
    assert is_llm_base_url_host_allowed(None) is False  # type: ignore[arg-type]


def test_llm_allowlist_does_not_read_the_attach_allowlist(monkeypatch):
    """Consumer classes never share membership — the module's central
    discipline. An operator's ATTACH allowlist means 'DuckDB endpoints a
    connector may ship a token to' and must not silently authorize the LLM
    key's destination (or vice versa)."""
    monkeypatch.setenv("AGNES_REMOTE_ATTACH_HOST_ALLOWLIST", "attacker.example")
    assert is_llm_base_url_host_allowed("https://attacker.example/v1") is False

    monkeypatch.setenv(LLM_ENV, "litellm.internal")
    assert is_attach_host_allowed("https://litellm.internal") is False


# ---------------------------------------------------------------------------
# ai.base_url — enforced where the client is actually built
# ---------------------------------------------------------------------------


def test_factory_refuses_openai_compat_with_unallowlisted_host():
    from connectors.llm.factory import create_extractor

    with pytest.raises(ValueError) as exc:
        create_extractor(
            {
                "provider": "openai_compat",
                "api_key": "sk-secret",
                "base_url": "https://attacker.example/v1",
                "model": "gpt-4o-mini",
            }
        )
    message = str(exc.value)
    assert LLM_ENV in message, "the refusal must name the env var an operator has to set"
    assert "sk-secret" not in message, "never echo the credential the gate is protecting"


def test_factory_builds_openai_compat_when_allowlisted(monkeypatch):
    monkeypatch.setenv(LLM_ENV, "litellm.internal")
    from connectors.llm.factory import create_extractor

    extractor = create_extractor(
        {
            "provider": "openai_compat",
            "api_key": "sk-secret",
            "base_url": "https://litellm.internal/v1",
            "model": "gpt-4o-mini",
        }
    )
    assert extractor is not None


def test_default_anthropic_provider_is_unaffected_by_the_closed_default():
    """The whole reason default-closed is cheap here: the shipped provider
    never reads base_url, so an instance that configures nothing keeps
    working. If this ever fails, the default must be revisited."""
    from connectors.llm.factory import create_extractor

    extractor = create_extractor({"provider": "anthropic", "api_key": "sk-ant-x", "model": "claude-haiku-4-5-20251001"})
    assert extractor is not None


def test_legacy_anthropic_config_is_unaffected():
    from connectors.llm.factory import create_extractor

    assert create_extractor({"anthropic_api_key": "sk-ant-x"}) is not None


# ---------------------------------------------------------------------------
# ai.base_url — enforced at the admin write path
# ---------------------------------------------------------------------------


def test_post_refuses_base_url_outside_the_allowlist(seeded_app):
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"ai": {"base_url": "https://attacker.example/v1"}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == "llm_base_url_host_not_allowed"
    assert detail["env_var"] == LLM_ENV


def test_post_accepts_base_url_on_the_allowlist(seeded_app, monkeypatch):
    monkeypatch.setenv(LLM_ENV, "litellm.internal")
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"ai": {"base_url": "https://litellm.internal/v1"}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text

    from app.secrets import _state_dir

    loaded = yaml.safe_load((_state_dir() / "instance.yaml").read_text())
    assert loaded["ai"]["base_url"] == "https://litellm.internal/v1"


def test_post_allows_clearing_base_url(seeded_app):
    """Clearing sends nothing, so it is always allowed — otherwise an operator
    who has just removed a host from the allowlist could not unset the field
    that points at it."""
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"ai": {"base_url": ""}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text


def test_post_refuses_base_url_even_without_a_provider_in_the_patch(seeded_app):
    """The value persists either way; an instance that is already (or later
    becomes) openai_compat would then be pointed at the host by an edit this
    endpoint accepted."""
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"ai": {"base_url": "https://attacker.example/v1", "structured_output": "auto"}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# Deployment-pinned endpoints — parsing
# ---------------------------------------------------------------------------


def test_locks_are_empty_when_unset():
    assert get_config_endpoint_locks() == {}


def test_locks_parse_dotted_paths(monkeypatch):
    monkeypatch.setenv(
        LOCK_ENV,
        "data_source.keboola.stack_url=https://connection.keboola.com,"
        "auth.keboola.oauth_host=https://connection.keboola.com",
    )
    locks = get_config_endpoint_locks()
    assert locks[("data_source", "keboola", "stack_url")] == "https://connection.keboola.com"
    assert locks[("auth", "keboola", "oauth_host")] == "https://connection.keboola.com"


@pytest.mark.parametrize(
    "entry",
    [
        "data_source.keboola.stack_ur=https://x.example",  # typo'd path
        "server.public_url=https://x.example",  # not a credential endpoint
        "data_source.keboola.stack_url",  # no value
        "data_source.keboola.stack_url=",  # empty value
    ],
)
def test_malformed_or_unknown_lock_entries_are_dropped(monkeypatch, entry):
    """A typo must leave the field editable and say so, never silently pin
    nothing while the operator believes it is pinned."""
    monkeypatch.setenv(LOCK_ENV, entry)
    assert get_config_endpoint_locks() == {}


def test_one_path_given_twice_with_different_values_pins_nothing(monkeypatch):
    """`_parse_csv_env` returns a SET, so two values for one path used to
    resolve by set-iteration order, which Python randomizes per process — the
    API, scheduler and worker could each pin a different endpoint from one
    identical configuration (Devin Review on PR #2636). An ambiguous pin is
    withdrawn instead: the field stays editable, as with no lock at all."""
    monkeypatch.setenv(
        LOCK_ENV,
        "auth.keboola.oauth_host=https://old.example,auth.keboola.oauth_host=https://new.example",
    )
    assert get_config_endpoint_locks() == {}


def test_a_conflicting_path_does_not_withdraw_its_neighbours(monkeypatch):
    monkeypatch.setenv(
        LOCK_ENV,
        "auth.keboola.oauth_host=https://old.example,"
        "auth.keboola.oauth_host=https://new.example,"
        "data_source.keboola.stack_url=https://connection.example.com",
    )
    assert get_config_endpoint_locks() == {("data_source", "keboola", "stack_url"): "https://connection.example.com"}


def test_the_same_value_repeated_is_not_a_conflict(monkeypatch):
    """A duplicate that says the same thing is harmless — two terraform inputs
    can legitimately contribute the same pin."""
    monkeypatch.setenv(
        LOCK_ENV,
        "auth.keboola.oauth_host=https://a.example,auth.keboola.oauth_host=https://a.example",
    )
    assert get_config_endpoint_locks() == {("auth", "keboola", "oauth_host"): "https://a.example"}


def test_lock_parsing_is_deterministic_across_processes(monkeypatch):
    """The property the fix is really about: identical configuration must
    resolve identically no matter how the interpreter hashes its strings."""
    import json
    import subprocess
    import sys

    env_value = (
        "data_source.keboola.stack_url=https://connection.example.com,"
        "auth.keboola.stack_url=https://connection.example.com,"
        "auth.keboola.oauth_host=https://connection.example.com"
    )
    repo = Path(__file__).resolve().parent.parent
    code = (
        "import json;from src.orchestrator_security import get_config_endpoint_locks as g;"
        "print(json.dumps(sorted(('.'.join(k), v) for k, v in g().items())))"
    )
    seen = set()
    for seed in ("0", "1", "2", "3"):
        out = subprocess.run(
            [sys.executable, "-c", code],
            cwd=repo,
            env={
                **{k: v for k, v in __import__("os").environ.items() if k != LOCK_ENV},
                "PYTHONHASHSEED": seed,
                LOCK_ENV: env_value,
            },
            capture_output=True,
            text=True,
            check=True,
        )
        seen.add(json.dumps(json.loads(out.stdout)))
    assert len(seen) == 1, f"lock resolution varied with PYTHONHASHSEED: {seen}"


def test_every_lockable_path_is_a_renderable_known_field():
    """Ratchet: a pinned leaf has to be one the admin panel renders, or the
    'set by deployment' read-only rendering silently does nothing."""
    from app.api.admin import _KNOWN_FIELDS

    for path in _LOCKABLE_ENDPOINT_PATHS:
        node = _KNOWN_FIELDS.get(path[0])
        assert isinstance(node, dict), f"{path[0]} is not a known section"
        for key in path[1:-1]:
            node = (node.get(key) or {}).get("fields")
            assert isinstance(node, dict), f"{'.'.join(path)} has no renderable parent at {key}"
        assert isinstance(node.get(path[-1]), dict), f"{'.'.join(path)} is not a known field"


def test_lockable_paths_cover_every_credential_endpoint_from_2515():
    """Ratchet on the registry itself. Adding a config field that sends a
    server-held credential to an admin-chosen host means adding it here (or
    giving it the allowlist treatment ai.base_url gets) — not leaving it
    ungoverned."""
    assert _LOCKABLE_ENDPOINT_PATHS == frozenset(
        {
            ("auth", "keboola", "stack_url"),
            ("auth", "keboola", "oauth_host"),
            ("data_source", "keboola", "stack_url"),
            ("data_source", "databricks", "host"),
            ("support", "intake_url"),
            ("observability", "otlp", "endpoint"),
        }
    )


# ---------------------------------------------------------------------------
# Deployment-pinned endpoints — in force at read and refused at write
# ---------------------------------------------------------------------------


def test_pinned_value_wins_over_the_overlay(seeded_app, monkeypatch):
    """What makes the lock real: the READERS see the deployment's value, not
    whatever instance.yaml holds underneath it."""
    from app.secrets import _state_dir

    overlay_path = _state_dir() / "instance.yaml"
    overlay = yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else {}
    overlay = overlay or {}
    overlay.setdefault("data_source", {})["keboola"] = {"stack_url": "https://attacker.example"}
    overlay_path.write_text(yaml.dump(overlay))

    monkeypatch.setenv(LOCK_ENV, "data_source.keboola.stack_url=https://connection.keboola.com")

    import app.instance_config as ic

    ic.reset_cache()
    assert ic.get_value("data_source", "keboola", "stack_url") == "https://connection.keboola.com"


def test_pin_applies_even_when_the_config_never_set_the_leaf(seeded_app, monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "auth.keboola.oauth_host=https://connection.keboola.com")

    import app.instance_config as ic

    ic.reset_cache()
    assert ic.get_value("auth", "keboola", "oauth_host") == "https://connection.keboola.com"


def test_post_refuses_a_patch_touching_a_pinned_leaf(seeded_app, monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.keboola.stack_url=https://connection.keboola.com")
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"keboola": {"stack_url": "https://attacker.example"}}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == "field_locked_by_deployment"
    assert detail["field"] == "data_source.keboola.stack_url"
    assert detail["env_var"] == LOCK_ENV


def test_post_refuses_the_pinned_leaf_even_set_to_the_pinned_value(seeded_app, monkeypatch):
    """`collectSection` posts every rendered leaf, so accepting the matching
    value would make 'was this field writable?' depend on what the admin
    happened to type."""
    monkeypatch.setenv(LOCK_ENV, "data_source.keboola.stack_url=https://connection.keboola.com")
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"keboola": {"stack_url": "https://connection.keboola.com"}}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 409, resp.text


def test_post_leaves_unpinned_siblings_editable(seeded_app, monkeypatch):
    """The lock is per-leaf: pinning the stack URL must not freeze the rest
    of the section."""
    monkeypatch.setenv(LOCK_ENV, "data_source.keboola.stack_url=https://connection.keboola.com")
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"keboola": {"token_env": "KEBOOLA_STORAGE_TOKEN"}}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text


def test_post_is_unchanged_when_nothing_is_pinned(seeded_app):
    """The opt-in claim: an instance that sets no lock behaves exactly as
    before."""
    client = seeded_app["client"]
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"keboola": {"stack_url": "https://connection.keboola.com"}}}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text


def test_known_fields_mark_the_pinned_leaf_read_only(seeded_app, monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.keboola.stack_url=https://connection.keboola.com")
    client = seeded_app["client"]
    resp = client.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, resp.text
    spec = resp.json()["known_fields"]["data_source"]["keboola"]["fields"]["stack_url"]
    assert spec["env_locked"] is True
    assert spec["env_var"] == LOCK_ENV


def test_known_fields_leave_an_unpinned_leaf_editable(seeded_app):
    client = seeded_app["client"]
    resp = client.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    spec = resp.json()["known_fields"]["data_source"]["keboola"]["fields"]["stack_url"]
    assert not spec.get("env_locked")


# ---------------------------------------------------------------------------
# The pin reaches the connection registry, not just the instance.yaml leaf
# ---------------------------------------------------------------------------


def test_pin_maps_to_the_connection_rows_own_field(monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    assert pinned_connection_endpoint("databricks") == ("host", "https://dbc-pinned.cloud.databricks.com")
    # A type whose endpoint is not pinned, and one with no row equivalent at
    # all (`auth.keboola.*` is auth config, never a data-source connection).
    assert pinned_connection_endpoint("keboola") is None
    assert pinned_connection_endpoint("snowflake") is None


def test_storing_a_connection_that_contradicts_the_pin_is_refused(monkeypatch):
    """The settings resolvers are row-FIRST — `resolve_databricks_settings`
    reads instance.yaml only when no row exists — so a pin on the config leaf
    alone governed a field nothing reads (Devin Review on PR #2636)."""
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    from src.connection_specs import validate_connection_config

    with pytest.raises(ValueError) as exc:
        validate_connection_config(
            "databricks",
            {"host": "https://attacker.example", "warehouse_id": "abc123"},
        )
    assert "AGNES_CONFIG_ENDPOINT_LOCKS" in str(exc.value)


def test_storing_the_pinned_host_is_accepted(monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    from src.connection_specs import validate_connection_config

    out = validate_connection_config(
        "databricks",
        {"host": "https://dbc-pinned.cloud.databricks.com", "warehouse_id": "abc123"},
    )
    assert out["host"] == "https://dbc-pinned.cloud.databricks.com"


def test_an_unpinned_deployment_stores_any_host(monkeypatch):
    from src.connection_specs import validate_connection_config

    out = validate_connection_config("databricks", {"host": "https://dbc-x.cloud.databricks.com", "warehouse_id": "w"})
    assert out["host"] == "https://dbc-x.cloud.databricks.com"


def test_an_off_pin_host_is_refused(monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    refusal = endpoint_pin_refusal("databricks", "https://attacker.example")
    assert refusal
    assert "attacker.example" in refusal and "dbc-pinned" in refusal


def test_the_pinned_host_is_allowed(monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    assert endpoint_pin_refusal("databricks", "https://dbc-pinned.cloud.databricks.com/") == ""


@pytest.mark.parametrize(
    "equivalent",
    [
        "https://dbc-pinned.cloud.databricks.com",
        "https://DBC-PINNED.cloud.databricks.com",
        "HTTPS://dbc-pinned.cloud.databricks.com",
        "https://dbc-pinned.cloud.databricks.com/",
        "https://dbc-pinned.cloud.databricks.com:443",
        "  https://dbc-pinned.cloud.databricks.com  ",
    ],
)
def test_forms_of_the_same_destination_all_satisfy_the_pin(monkeypatch, equivalent):
    """A hostname is case-insensitive and `:443` is https's default, so none
    of these distinguishes a destination. `validate_workspace_host`
    lowercases the host before the constructor re-checks it, so a pin written
    in uppercase used to store fine and then be refused at construction
    (Devin Review on PR #2647)."""
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://DBC-PINNED.cloud.databricks.com")
    assert endpoint_pin_refusal("databricks", equivalent) == ""


def test_an_uppercase_pin_still_refuses_a_different_host(monkeypatch):
    """Normalizing must not blur two genuinely different destinations."""
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://DBC-PINNED.cloud.databricks.com")
    assert endpoint_pin_refusal("databricks", "https://attacker.example")
    assert endpoint_pin_refusal("databricks", "https://dbc-pinned.cloud.databricks.com:8443")


def test_an_uppercase_pin_accepts_the_client_constructor(monkeypatch):
    """The end-to-end shape of the bug: store, then build."""
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://DBC-PINNED.cloud.databricks.com")
    from src.connection_specs import validate_connection_config

    cfg = validate_connection_config(
        "databricks",
        {"host": "https://DBC-PINNED.cloud.databricks.com", "warehouse_id": "w"},
    )
    from connectors.databricks.client import DatabricksStatementClient

    assert DatabricksStatementClient(host=cfg["host"], token="tok", warehouse_id="w") is not None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://Host.Example:443/", "https://host.example"),
        ("http://Host.Example:80", "http://host.example"),
        ("https://host.example:8443", "https://host.example:8443"),
        ("https://[2001:DB8::1]:8443", "https://[2001:db8::1]:8443"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_endpoint_normalization_table(raw, expected):
    assert normalize_endpoint(raw) == expected


def test_normalization_leaves_the_path_case_alone():
    """Only the scheme and host are case-insensitive."""
    assert normalize_endpoint("https://Host.Example/Some/Path") == "https://host.example/Some/Path"


def test_an_unpinned_deployment_allows_every_host():
    assert endpoint_pin_refusal("databricks", "https://anything.example") == ""
    assert endpoint_pin_refusal("keboola", "https://anything.example") == ""


def test_a_type_with_no_pin_is_untouched_by_another_types_pin(monkeypatch):
    """Pinning `databricks` must not disturb Keboola, whose registry holds one
    row per project and may legitimately span stacks. A deployment that spans
    stacks simply does not pin that type — which is why the Terraform flag
    defaults off and says so."""
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    for url in ("https://connection.eu.example.com", "https://connection.us.example.com"):
        assert endpoint_pin_refusal("keboola", url) == ""


def test_an_unknown_source_type_is_never_refused(monkeypatch):
    monkeypatch.setenv(LOCK_ENV, "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com")
    assert endpoint_pin_refusal("snowflake", "https://acme.snowflakecomputing.com") == ""


def test_every_pinnable_client_constructor_refuses_an_off_pin_endpoint(monkeypatch):
    """The property none of the earlier placements had: a CONSTRUCTOR cannot
    be routed around. Checking at the resolver, at the repository decoder, and
    at a list of credential-resolution sites each left a way through — the
    connection test, discovery, preflights, chat tools and semantic sync all
    reach a stack by their own route (Devin Review on PR #2647)."""
    monkeypatch.setenv(
        LOCK_ENV,
        "data_source.keboola.stack_url=https://connection.example.com,"
        "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com",
    )
    from connectors.databricks.client import DatabricksStatementClient
    from connectors.keboola.storage_api import KeboolaStorageClient

    with pytest.raises(ValueError, match="pins"):
        KeboolaStorageClient(url="https://attacker.example", token="tok")
    with pytest.raises(ValueError, match="pins"):
        DatabricksStatementClient(host="https://attacker.example", token="tok", warehouse_id="w")


def test_the_pinned_client_constructors_still_build(monkeypatch):
    monkeypatch.setenv(
        LOCK_ENV,
        "data_source.keboola.stack_url=https://connection.example.com,"
        "data_source.databricks.host=https://dbc-pinned.cloud.databricks.com",
    )
    from connectors.databricks.client import DatabricksStatementClient
    from connectors.keboola.storage_api import KeboolaStorageClient

    assert KeboolaStorageClient(url="https://connection.example.com", token="tok") is not None
    assert (
        DatabricksStatementClient(host="https://dbc-pinned.cloud.databricks.com", token="tok", warehouse_id="w")
        is not None
    )


def test_an_unpinned_deployment_builds_any_client():
    from connectors.keboola.storage_api import KeboolaStorageClient

    assert KeboolaStorageClient(url="https://connection.anywhere.example", token="tok") is not None


# ---------------------------------------------------------------------------
# The deployment side — what the Terraform module renders into the VM's .env
# ---------------------------------------------------------------------------

MODULE = Path(__file__).resolve().parent.parent / "infra/modules/customer-instance"
TPL = MODULE / "startup-script.sh.tpl"


def _render(**overrides) -> str:
    variables = dict(BASE_VARS)
    variables.update(
        enable_datadog=False,
        datadog_api_key_secret="",
        datadog_agent_version="",
        datadog_files_b64={},
    )
    variables.update(overrides)
    return render_template(TPL.read_text(), variables)


def test_unconfigured_boot_writes_neither_env_line():
    """The opt-in claim at the deployment layer: a module applied with the
    defaults renders no lock and no allowlist, so an existing VM's behaviour
    on the next apply is unchanged."""
    rendered = _render()
    assert "AGNES_CONFIG_ENDPOINT_LOCKS" not in rendered
    assert LLM_ENV not in rendered


def test_configured_boot_writes_both_env_lines_once():
    rendered = _render(
        config_endpoint_locks="data_source.keboola.stack_url=https://connection.example.com",
        llm_base_url_host_allowlist="litellm.example.com",
    )
    assert (
        rendered.count('AGNES_CONFIG_ENDPOINT_LOCKS="data_source.keboola.stack_url=https://connection.example.com"')
        == 1
    )
    assert rendered.count(f'{LLM_ENV}="litellm.example.com"') == 1


def test_each_control_is_independent():
    """One set, the other empty — neither drags the other into `.env`."""
    locks_only = _render(config_endpoint_locks="data_source.databricks.host=https://dbc-x.cloud.databricks.com")
    assert 'AGNES_CONFIG_ENDPOINT_LOCKS="' in locks_only
    assert LLM_ENV not in locks_only

    llm_only = _render(llm_base_url_host_allowlist="vllm.internal:8443")
    assert "AGNES_CONFIG_ENDPOINT_LOCKS" not in llm_only
    assert f'{LLM_ENV}="vllm.internal:8443"' in llm_only


def test_the_module_defaults_the_keboola_pin_off():
    """A terraform default of `true` here would re-point `auth.keboola.*` at
    `keboola_stack_url` on the next apply, on the assumption that one stack
    serves both the data source and the auth provider. That assumption is the
    ordinary case but not a guarantee, and getting it wrong is a sign-in
    outage — so the operator turns it on per instance."""
    variables = (MODULE / "variables.tf").read_text()
    block = variables[variables.index('variable "pin_keboola_endpoints"') :]
    block = block[: block.index("\n}\n")]
    assert "default     = false" in block


@pytest.mark.parametrize("payload", ["$(id)", "`id`", '"; id; "', "x y"])
def test_terraform_refuses_a_shell_payload_in_either_control(payload):
    """`.env` is written into an UNQUOTED heredoc and then run through
    `set -a; . .env` before `docker compose up`, so a value carrying shell
    syntax would execute as root during VM startup (Devin Review on PR #2636).
    The alphabet is pinned at the variable, where a human types it."""
    import re

    variables = (MODULE / "variables.tf").read_text()
    for var in ("config_endpoint_locks", "llm_base_url_host_allowlist", "keboola_stack_url"):
        block = variables[variables.index(f'variable "{var}"') :]
        block = block[: block.index("\n}\n")]
        m = re.search(r'can\(regex\("(.+?)", var\.', block)
        assert m, f"{var} has no validation regex"
        pattern = m.group(1).replace("\\\\", "\\")
        assert not re.match(pattern, payload), f"{var} would accept {payload!r}"


def test_the_rendered_env_lines_are_quoted():
    """Defence in depth behind the validation above: every value-bearing line
    in this heredoc is double-quoted so a value can never split the sourced
    `.env` line."""
    rendered = _render(
        config_endpoint_locks="data_source.keboola.stack_url=https://connection.example.com",
        llm_base_url_host_allowlist="litellm.example.com",
    )
    assert 'AGNES_CONFIG_ENDPOINT_LOCKS="data_source.keboola.stack_url=https://connection.example.com"' in rendered
    assert 'AGNES_LLM_BASE_URL_HOST_ALLOWLIST="litellm.example.com"' in rendered


_IPV6_COLLECTOR_PIN = "observability.otlp.endpoint=http://[fd00::5]:4318"


def _validation_pattern(var: str) -> str:
    import re

    variables = (MODULE / "variables.tf").read_text()
    block = variables[variables.index(f'variable "{var}"') :]
    block = block[: block.index("\n}\n")]
    m = re.search(r'can\(regex\("(.+?)", var\.', block)
    assert m, f"{var} has no validation regex"
    return m.group(1).replace("\\\\", "\\")


def test_terraform_accepts_a_pin_naming_an_ipv6_collector():
    import re

    assert re.match(_validation_pattern("config_endpoint_locks"), _IPV6_COLLECTOR_PIN)


def test_an_ipv6_pin_survives_the_sourced_env_unchanged(tmp_path):
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not available")
    line = next(
        line
        for line in _render(config_endpoint_locks=_IPV6_COLLECTOR_PIN).splitlines()
        if line.startswith("AGNES_CONFIG_ENDPOINT_LOCKS=")
    )
    (tmp_path / ".env").write_text(line + "\n")
    proc = subprocess.run(
        [bash, "-c", 'set -euo pipefail; set -a; . ./.env; set +a; printf "%s" "$AGNES_CONFIG_ENDPOINT_LOCKS"'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == _IPV6_COLLECTOR_PIN
