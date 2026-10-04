from __future__ import annotations

import json

import pytest

from src.data_apps import runtime_settings as rs
from src.data_apps import secret_blob


class TestVarNames:
    @pytest.mark.parametrize("name", ["API_KEY", "_x", "a1", "X" * 64])
    def test_accepts_env_var_names(self, name):
        assert rs.check_var_name(name, "secret") is None

    @pytest.mark.parametrize("name", ["", "1ABC", "A-B", "a b", "A.B", "X" * 65, "@meta", "A=B"])
    def test_rejects_malformed(self, name):
        assert rs.check_var_name(name, "secret") == "invalid_secret_name"

    @pytest.mark.parametrize(
        "name",
        [
            "AGNES_TOKEN",
            "AGNES_VIEWER_SECRET",
            "AGNES_URL",
            "AGNES_APP_SLUG",
            "AGNES_DATA_IDENTITY",
            "AGNES_X",
            "agnes_x",
        ],
    )
    def test_rejects_platform_namespace(self, name):
        assert rs.check_var_name(name, "env") == "reserved_env_name"


class TestMemLimit:
    @pytest.mark.parametrize("raw,expected", [("512m", "512m"), ("2G", "2g"), ("1g", "1g")])
    def test_normalises(self, raw, expected):
        assert rs.normalise_mem_limit(raw) == expected

    @pytest.mark.parametrize("raw", ["64m", "1000g", "abc", "1.5g", "-1g", "0g", "1t"])
    def test_rejects(self, raw):
        with pytest.raises(rs.SettingsError) as exc:
            rs.normalise_mem_limit(raw)
        assert exc.value.code == "invalid_mem_limit"

    def test_empty_resets_to_default(self):
        assert rs.normalise_mem_limit("") == ""


class TestCpus:
    def test_normalises(self):
        assert rs.normalise_cpus(1.5) == "1.5"
        assert rs.normalise_cpus(2) == "2.0"

    @pytest.mark.parametrize("raw", [0, -1, 0.01, 65])
    def test_rejects(self, raw):
        with pytest.raises(rs.SettingsError) as exc:
            rs.normalise_cpus(raw)
        assert exc.value.code == "invalid_cpus"


class TestEnvMerge:
    def test_set_and_unset(self):
        merged = rs.merge_env('{"A": "1", "B": "2"}', {"B": "3", "C": "4"}, ["A"])
        assert merged == {"B": "3", "C": "4"}

    def test_rejects_reserved(self):
        with pytest.raises(rs.SettingsError) as exc:
            rs.merge_env("{}", {"AGNES_TOKEN": "x"}, [])
        assert exc.value.code == "reserved_env_name"

    def test_value_cap(self):
        with pytest.raises(rs.SettingsError) as exc:
            rs.merge_env("{}", {"A": "x" * (rs.MAX_ENV_VALUE_BYTES + 1)}, [])
        assert exc.value.code == "env_value_too_large"

    def test_key_cap(self):
        with pytest.raises(rs.SettingsError) as exc:
            rs.merge_env("{}", {f"K{i}": "v" for i in range(rs.MAX_ENV_VARS + 1)}, [])
        assert exc.value.code == "too_many_env_vars"

    def test_audit_digest_has_no_values(self):
        digest = rs.env_audit_summary({"A": "secretish"}, {"B": "1"}, ["C"])
        assert "secretish" not in json.dumps(digest)
        assert digest["keys_set"] == ["B"]
        assert digest["keys_unset"] == ["C"]
        assert len(digest["sha256"]) == 16

    def test_tolerates_corrupt_stored_env(self):
        assert rs.merge_env("not json", {"A": "1"}, []) == {"A": "1"}


class TestSecretBlob:
    def test_roundtrip_with_meta(self):
        plain = secret_blob.dump({"A": "1"}, {"A": "2026-10-04T00:00:00+00:00"})
        values, updated = secret_blob.load(plain)
        assert values == {"A": "1"}
        assert updated == {"A": "2026-10-04T00:00:00+00:00"}

    def test_legacy_blob_has_no_meta(self):
        values, updated = secret_blob.load(json.dumps({"A": "1"}))
        assert values == {"A": "1"}
        assert updated == {}

    def test_dump_without_meta_is_the_plain_dict(self):
        assert json.loads(secret_blob.dump({"A": "1"}, {})) == {"A": "1"}

    def test_a_secret_literally_named_meta_stays_a_value(self):
        values, updated = secret_blob.load(json.dumps({"@meta": "text"}))
        assert values == {"@meta": "text"}
        assert updated == {}

    def test_value_cap(self):
        with pytest.raises(rs.SettingsError) as exc:
            secret_blob.check_value("x" * (secret_blob.MAX_SECRET_VALUE_BYTES + 1))
        assert exc.value.code == "secret_value_too_large"

    def test_key_cap(self):
        values = {f"K{i}": "v" for i in range(secret_blob.MAX_SECRETS)}
        with pytest.raises(rs.SettingsError) as exc:
            secret_blob.check_capacity(values, "NEW")
        assert exc.value.code == "too_many_secrets"
        secret_blob.check_capacity(values, "K1")
