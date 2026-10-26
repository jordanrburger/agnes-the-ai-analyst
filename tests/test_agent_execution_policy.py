"""Agent execution profile — the pure policy layer (§E of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

An owner narrows how one agent's runs execute (sandbox template, extra egress
hosts, turn / tool-timeout / USD limits); the operator bounds what an owner may
ask for in ``instance.yaml`` ``agents.execution``. What is pinned here is the
contract every enforcement point shares: a value above a ceiling is REFUSED at
write time (422 codes), and a value the operator later tightened is CLAMPED at
enforcement time, so lowering a ceiling takes effect without anyone re-saving
a profile.
"""

from __future__ import annotations

import pytest

from app.agent_execution_policy import (
    ENGINE_MAX_HOST_LENGTH,
    ENGINE_MAX_TOOL_TIMEOUT_MS,
    ENGINE_MAX_TURN_BUDGET_USD,
    ENGINE_MAX_TURNS,
    ExecutionPolicy,
    ProfileValidationError,
    effective_profile,
    engine_claim,
    policy_from_config,
    runner_env_overrides,
    validate_profile,
)

_POLICY = ExecutionPolicy(
    allowed_templates=("python-heavy", "node"),
    allowed_egress_hosts=("github.com", "*.github.com", "pypi.org"),
    max_turns_ceiling=100,
    tool_timeout_s_ceiling=600,
    run_budget_usd_ceiling=10.0,
)

_WIDE_POLICY = ExecutionPolicy(allowed_templates=(), allowed_egress_hosts=("*",))


class TestPolicyFromConfig:
    def test_defaults_when_the_block_is_absent(self):
        p = policy_from_config(None)
        assert p.allowed_templates == ()
        assert p.allowed_egress_hosts == ()
        assert p.max_turns_ceiling == 200
        assert p.tool_timeout_s_ceiling == 3600
        assert p.run_budget_usd_ceiling == 50.0

    def test_reads_every_key(self):
        p = policy_from_config(
            {
                "allowed_templates": ["a", "b"],
                "allowed_egress_hosts": ["GitHub.com"],
                "max_turns_ceiling": 10,
                "tool_timeout_s_ceiling": 30,
                "run_budget_usd_ceiling": 2.5,
            }
        )
        assert p.allowed_templates == ("a", "b")
        # Hosts compare case-insensitively, so the policy stores them folded.
        assert p.allowed_egress_hosts == ("github.com",)
        assert (p.max_turns_ceiling, p.tool_timeout_s_ceiling, p.run_budget_usd_ceiling) == (10, 30, 2.5)

    def test_a_garbage_ceiling_falls_back_to_the_default_rather_than_zero(self):
        # A typo must not silently forbid every profile (ceiling 0) or lift the
        # bound entirely.
        p = policy_from_config({"max_turns_ceiling": "lots", "run_budget_usd_ceiling": -1})
        assert p.max_turns_ceiling == 200
        assert p.run_budget_usd_ceiling == 50.0

    def test_a_non_list_allowlist_is_empty(self):
        p = policy_from_config({"allowed_templates": "python-heavy"})
        assert p.allowed_templates == ()


class TestValidateProfile:
    def test_a_profile_within_every_bound_is_normalized(self):
        out = validate_profile(
            {
                "sandbox_template": "node",
                "egress_allow": ["GitHub.com", "api.github.com", "github.com"],
                "max_turns": 100,
                "tool_timeout_s": 600,
                "run_budget_usd": 10,
            },
            _POLICY,
        )
        assert out == {
            "sandbox_template": "node",
            # folded + deduped, order preserved
            "egress_allow": ["github.com", "api.github.com"],
            "max_turns": 100,
            "tool_timeout_s": 600,
            "run_budget_usd": 10.0,
            "max_run_minutes": None,
        }

    def test_omitted_fields_are_unset(self):
        assert validate_profile({}, _POLICY) == {
            "sandbox_template": None,
            "egress_allow": [],
            "max_turns": None,
            "tool_timeout_s": None,
            "run_budget_usd": None,
            "max_run_minutes": None,
        }

    @pytest.mark.parametrize(
        ("body", "code"),
        [
            ({"max_turns": 101}, "max_turns_above_ceiling"),
            ({"tool_timeout_s": 601}, "tool_timeout_above_ceiling"),
            ({"run_budget_usd": 10.01}, "run_budget_above_ceiling"),
            ({"max_turns": 0}, "invalid_max_turns"),
            ({"tool_timeout_s": 0}, "invalid_tool_timeout"),
            ({"run_budget_usd": 0}, "invalid_run_budget"),
            ({"run_budget_usd": float("nan")}, "invalid_run_budget"),
            ({"sandbox_template": "gpu"}, "sandbox_template_not_allowed"),
            ({"egress_allow": ["evil.example.com"]}, "egress_host_not_allowed"),
            ({"egress_allow": ["https://github.com/x"]}, "invalid_egress_host"),
            ({"egress_allow": ["github.com:443"]}, "invalid_egress_host"),
            ({"egress_allow": ["gh[ub].com"]}, "invalid_egress_host"),
        ],
    )
    def test_a_value_outside_policy_is_refused_with_a_named_code(self, body, code):
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile(body, _POLICY)
        assert exc.value.code == code
        assert exc.value.message

    def test_no_template_may_be_set_while_the_allowlist_is_empty(self):
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"sandbox_template": "anything"}, ExecutionPolicy())
        assert exc.value.code == "sandbox_template_not_allowed"

    def test_a_wildcard_host_is_accepted_only_inside_an_allowed_wildcard(self):
        assert validate_profile({"egress_allow": ["*.github.com"]}, _POLICY)["egress_allow"] == ["*.github.com"]
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": ["*.example.com"]}, _POLICY)
        assert exc.value.code == "egress_host_not_allowed"

    @pytest.mark.parametrize(
        "operator, owner, allowed",
        [
            (("api.example.com",), "*.example.com", False),
            (("?.example.com",), "*.example.com", False),
            (("api-*.example.com",), "*.example.com", False),
            (("[a-z].example.com",), "*.example.com", False),
            (("*.example.com",), "*.example.com", True),
            (("*.example.com",), "*.api.example.com", True),
            (("*example.com",), "*.example.com", True),
            (("*",), "*.example.com", True),
            (("?.example.com",), "a.example.com", True),
        ],
    )
    def test_a_wildcard_owner_host_never_exceeds_the_operator_pattern(self, operator, owner, allowed):
        policy = ExecutionPolicy(allowed_egress_hosts=operator)
        if allowed:
            assert validate_profile({"egress_allow": [owner]}, policy)["egress_allow"] == [owner]
        else:
            with pytest.raises(ProfileValidationError) as exc:
                validate_profile({"egress_allow": [owner]}, policy)
            assert exc.value.code == "egress_host_not_allowed"
        assert (effective_profile({"egress_allow": [owner]}, policy) or {}).get("egress_allow", []) == (
            [owner] if allowed else []
        )

    @pytest.mark.parametrize(
        "host",
        [
            "*",
            "*.com",
            "localhost",
            "140.82.112.3",
            "169.254.169.254",
            "*.168.192",
            "127.0.0.1.nip.io",
            "*.10.0.0.1.sslip.io",
            "10-0-0-1.sslip.io",
            "app-169-254-169-254.nip.io",
        ],
    )
    def test_a_host_the_engine_would_refuse_is_invalid(self, host):
        """The kai engine refuses the whole `sandbox_profile` claim on such a
        host, so it is refused here, at the owner's write — and dropped from
        an already-stored profile."""
        policy = ExecutionPolicy(allowed_egress_hosts=("*",))
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": [host]}, policy)
        assert exc.value.code == "invalid_egress_host"
        assert (effective_profile({"egress_allow": [host], "max_turns": 5}, policy) or {}).get("egress_allow") == []

    @pytest.mark.parametrize("host", ["api.github.com", "s3.eu-west-1.amazonaws.com", "v2.1.example.com", "*.pypi.org"])
    def test_ordinary_hosts_with_digits_stay_valid(self, host):
        policy = ExecutionPolicy(allowed_egress_hosts=("*",))
        assert validate_profile({"egress_allow": [host]}, policy)["egress_allow"] == [host]

    def test_too_many_hosts_is_refused(self):
        policy = ExecutionPolicy(allowed_egress_hosts=("*",))
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": [f"h{i}.example.com" for i in range(51)]}, policy)
        assert exc.value.code == "too_many_egress_hosts"


class TestEffectiveProfile:
    def test_no_row_means_no_profile(self):
        assert effective_profile(None, _POLICY) is None

    def test_an_all_empty_row_means_no_profile(self):
        row = {"sandbox_template": None, "egress_allow": [], "max_turns": None, "tool_timeout_s": None}
        assert effective_profile(row, _POLICY) is None

    def test_a_tightened_ceiling_clamps_a_stored_value(self):
        row = {"max_turns": 150, "tool_timeout_s": 1200, "run_budget_usd": 40.0, "egress_allow": []}
        eff = effective_profile(row, _POLICY)
        assert eff["max_turns"] == 100
        assert eff["tool_timeout_s"] == 600
        assert eff["run_budget_usd"] == 10.0

    def test_a_template_or_host_the_operator_withdrew_is_dropped(self):
        row = {"sandbox_template": "retired", "egress_allow": ["github.com", "old.example.com"]}
        eff = effective_profile(row, _POLICY)
        assert eff["sandbox_template"] is None
        assert eff["egress_allow"] == ["github.com"]


class TestMaxRunMinutes:
    def test_the_ceiling_defaults_to_thirty_minutes(self):
        assert policy_from_config(None).max_run_minutes_ceiling == 30
        assert policy_from_config({"max_run_minutes_ceiling": 60}).max_run_minutes_ceiling == 60

    def test_a_run_length_within_the_ceiling_is_kept(self, monkeypatch):
        monkeypatch.setattr("app.agent_execution_policy._run_length_enabled", lambda: True)
        policy = ExecutionPolicy(max_run_minutes_ceiling=60)
        assert validate_profile({"max_run_minutes": 45}, policy)["max_run_minutes"] == 45
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"max_run_minutes": 61}, policy)
        assert exc.value.code == "max_run_minutes_above_ceiling"

    def test_a_run_length_is_refused_while_scout_runtime_is_off(self, monkeypatch):
        monkeypatch.setattr("app.agent_execution_policy._run_length_enabled", lambda: False)
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"max_run_minutes": 20}, ExecutionPolicy())
        assert exc.value.code == "max_run_minutes_not_enabled"

    def test_a_lowered_ceiling_clamps_a_stored_run_length(self):
        eff = effective_profile({"max_run_minutes": 90, "egress_allow": []}, ExecutionPolicy(max_run_minutes_ceiling=60))
        assert eff["max_run_minutes"] == 60

    def test_the_job_waits_the_agents_run_length(self, monkeypatch):
        from app.worker import kinds

        monkeypatch.setattr(kinds, "_agent_run_minutes", lambda agent_id: 45 if agent_id == "scout" else None)
        monkeypatch.delenv("AGNES_AGENT_RESPONSE_JOB_TIMEOUT_S", raising=False)
        assert kinds._agent_response_job_timeout_seconds("scout") == 45 * 60
        assert kinds._agent_response_job_timeout_seconds("other") == 1800
        assert kinds._agent_response_job_timeout_seconds() == 1800


class TestEngineClaim:
    def test_absent_without_a_profile(self):
        assert engine_claim(None) is None

    def test_carries_the_spec_shape_in_engine_units(self):
        claim = engine_claim(
            {
                "sandbox_template": "node",
                "egress_allow": ["github.com"],
                "max_turns": 40,
                "tool_timeout_s": 120,
                "run_budget_usd": 3.5,
            }
        )
        assert claim == {
            "template": "node",
            "allow_out": ["github.com"],
            "max_turns": 40,
            "tool_timeout_ms": 120_000,
            "turn_budget_usd": 3.5,
        }

    def test_unset_limits_are_omitted_not_null(self):
        # The engine validates the claim with an optional-field schema; a null
        # would be a type error there, an absent key is "use your default".
        claim = engine_claim(
            {
                "sandbox_template": None,
                "egress_allow": [],
                "max_turns": 5,
                "tool_timeout_s": None,
                "run_budget_usd": None,
            }
        )
        assert claim == {"allow_out": [], "max_turns": 5}

    def test_limits_are_clamped_to_the_engine_bounds(self):
        claim = engine_claim(
            {
                "egress_allow": [],
                "max_turns": ENGINE_MAX_TURNS + 1,
                "tool_timeout_s": ENGINE_MAX_TOOL_TIMEOUT_MS // 1000 + 1,
                "run_budget_usd": ENGINE_MAX_TURN_BUDGET_USD + 0.5,
            }
        )
        assert claim == {
            "allow_out": [],
            "max_turns": ENGINE_MAX_TURNS,
            "tool_timeout_ms": ENGINE_MAX_TOOL_TIMEOUT_MS,
            "turn_budget_usd": ENGINE_MAX_TURN_BUDGET_USD,
        }

    def test_limits_within_the_engine_bounds_pass_unchanged(self):
        claim = engine_claim({"egress_allow": [], "max_turns": ENGINE_MAX_TURNS, "run_budget_usd": 999.0})
        assert claim == {"allow_out": [], "max_turns": ENGINE_MAX_TURNS, "turn_budget_usd": 999.0}


class TestEngineHostLength:
    def test_a_host_longer_than_a_dns_name_is_refused_at_write(self):
        host = ".".join(["a" * 63] * 4) + ".com"
        assert len(host) > ENGINE_MAX_HOST_LENGTH
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": [host]}, _WIDE_POLICY)
        assert exc.value.code == "invalid_egress_host"

    def test_a_stored_overlong_host_is_dropped_at_enforcement(self):
        host = ".".join(["a" * 63] * 4) + ".com"
        eff = effective_profile({"egress_allow": [host, "github.com"]}, _WIDE_POLICY)
        assert eff["egress_allow"] == ["github.com"]


class TestRunnerEnv:
    def test_nothing_without_a_profile(self):
        assert runner_env_overrides(None) == {}

    def test_max_turns_and_tool_timeout_become_runner_env(self):
        env = runner_env_overrides({"max_turns": 12, "tool_timeout_s": 300, "egress_allow": []})
        assert env == {"AGNES_MAX_TURNS": "12", "AGNES_PER_TOOL_CALL_SECONDS": "300"}

    def test_unset_limits_leave_the_instance_defaults_alone(self):
        assert runner_env_overrides({"max_turns": None, "tool_timeout_s": None, "run_budget_usd": 2.0}) == {}


class TestEgressRefusalGuidance:
    def test_an_empty_ceiling_is_named_as_the_operator_setting(self):
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": ["api.example.com"]}, ExecutionPolicy())
        assert exc.value.code == "egress_host_not_allowed"
        assert "agents.execution.allowed_egress_hosts" in exc.value.message
        assert "is empty" in exc.value.message
        assert "instance.yaml" in exc.value.message
        assert "not editable in /admin/server-config" in exc.value.message

    def test_a_non_empty_ceiling_is_listed_and_not_called_empty(self):
        policy = ExecutionPolicy(allowed_egress_hosts=("github.com", "*.github.com"))
        with pytest.raises(ProfileValidationError) as exc:
            validate_profile({"egress_allow": ["api.example.com"]}, policy)
        assert exc.value.code == "egress_host_not_allowed"
        assert "is empty" not in exc.value.message
        assert "github.com, *.github.com" in exc.value.message
        assert "instance.yaml" in exc.value.message
        assert "requested" in exc.value.message


class TestEgressPatternWarnings:
    @pytest.mark.parametrize(
        "pattern",
        [
            "10.0.0.1",
            "127.0.0.1.nip.io",
            "10-0-0-1.sslip.io",
            "*.10-0-0-1.sslip.io",
            "https://github.com",
            "github.com:443",
            "localhost",
            "example.com.",
        ],
    )
    def test_a_suspicious_operator_entry_is_warned_about(self, pattern):
        warnings = ExecutionPolicy(allowed_egress_hosts=(pattern,)).egress_warnings()
        assert len(warnings) == 1
        assert pattern in warnings[0]

    @pytest.mark.parametrize(
        "pattern", ["*", "api-*.example.com", "[a-z].example.com", "?.example.com", "*.sslip.io", "github.com"]
    )
    def test_an_ordinary_entry_raises_no_warning(self, pattern):
        assert ExecutionPolicy(allowed_egress_hosts=(pattern,)).egress_warnings() == []

    def test_warnings_are_exposed_in_the_policy_payload(self):
        policy = policy_from_config({"allowed_egress_hosts": ["10.0.0.1", "api.example.com"]})
        assert len(policy.to_dict()["egress_warnings"]) == 1

    def test_no_entry_is_dropped_and_matching_is_unchanged(self):
        raw = ["*", "api-*.example.com", "[a-z].example.com", "*.sslip.io", "10.0.0.1"]
        policy = policy_from_config({"allowed_egress_hosts": raw})
        assert policy.allowed_egress_hosts == tuple(raw)
        assert validate_profile({"egress_allow": ["anything.org"]}, policy)["egress_allow"] == ["anything.org"]
        only = policy_from_config({"allowed_egress_hosts": ["api-*.example.com"]})
        assert validate_profile({"egress_allow": ["api-x.example.com"]}, only)["egress_allow"] == ["api-x.example.com"]
        with pytest.raises(ProfileValidationError):
            validate_profile({"egress_allow": ["web.example.com"]}, only)
        sslip = policy_from_config({"allowed_egress_hosts": ["*.sslip.io"]})
        assert validate_profile({"egress_allow": ["foo.sslip.io"]}, sslip)["egress_allow"] == ["foo.sslip.io"]

    def test_get_execution_policy_logs_each_distinct_warning_once(self, monkeypatch, caplog):
        import app.agent_execution_policy as module

        monkeypatch.setattr(module, "_LOGGED_EGRESS_WARNINGS", set())
        monkeypatch.setattr(
            "app.instance_config.get_agent_execution_config", lambda: {"allowed_egress_hosts": ["10.0.0.1"]}
        )
        with caplog.at_level("WARNING", logger="app.agent_execution_policy"):
            module.get_execution_policy()
            module.get_execution_policy()
        assert len([r for r in caplog.records if "10.0.0.1" in r.getMessage()]) == 1
