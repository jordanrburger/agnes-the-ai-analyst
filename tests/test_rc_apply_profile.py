from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGRESSION_PROFILE = REPO_ROOT / "tests" / "remote" / "profiles" / "regression.yaml"
BASE_URL = "https://instance.example.com"
TOKEN = "agnes_pat_DoNotPrintThisValue0123456789abcdef"
ENV = {"AGNES_RC_URL": BASE_URL, "AGNES_RC_TOKEN": TOKEN}
SECTION_EFFECTS = {"chat": "restart", "auth": "restart", "server": "restart"}


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ap = _load("rc_apply_profile_under_test", "scripts/rc/apply_profile.py")


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for key, value in patch.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _patch(base: dict, patch: dict) -> dict:
    out = dict(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            merged = _patch(out.get(key) if isinstance(out.get(key), dict) else {}, value)
            if merged:
                out[key] = merged
            else:
                out.pop(key, None)
        else:
            out[key] = value
    return out


def _null_paths(tree: Any, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    if tree is None and prefix:
        return [prefix]
    if not isinstance(tree, dict):
        return []
    return [path for key, child in tree.items() for path in _null_paths(child, (*prefix, key))]


def _flag(name: str, effective: Any, **extra: Any) -> dict[str, Any]:
    row = {"name": name, "effective": effective, "source": "default", "editable": True, "effect": "live"}
    row.update(extra)
    return row


class FakeInstance:
    def __init__(
        self,
        *,
        flags: list[dict[str, Any]] | None = None,
        static: dict[str, Any] | None = None,
        overlay: dict[str, Any] | None = None,
        groups: tuple[str, ...] = ("Admin", "Everyone"),
        switch_paths: dict[str, tuple[str, ...]] | None = None,
        post_status: int = 200,
        post_detail: str = "",
        section_effects: dict[str, str] | None = None,
        reports_masked: bool = True,
        unremovable: tuple[tuple[str, ...], ...] = (),
    ) -> None:
        self.flags = flags or []
        self.static = static or {}
        self.overlay = overlay or {}
        self.groups = groups
        self.switch_paths = switch_paths or {}
        self.post_status = post_status
        self.post_detail = post_detail
        self.section_effects = SECTION_EFFECTS if section_effects is None else section_effects
        self.reports_masked = reports_masked
        self.unremovable = unremovable
        self.posts: list[dict[str, Any]] = []
        self.auth_headers: set[str] = set()

    def _effective_flags(self) -> list[dict[str, Any]]:
        merged = _merge(self.static, self.overlay)
        rows = []
        for row in self.flags:
            row = dict(row)
            path = self.switch_paths.get(row["name"])
            if path and row.get("source") != "env" and row.get("editable") is True:
                present, value = ap._leaf(merged, path)
                if present and value is not None:
                    key = "value_label" if row.get("value_label") is not None else "effective"
                    row[key] = value
                    row["source"] = "config"
            rows.append(row)
        return rows

    def _section_effect(self, section: str, patch: dict[str, Any]) -> str:
        effects = [self.section_effects.get(section, "live")]
        for row in self.flags:
            path = self.switch_paths.get(row["name"])
            if path and path[0] == section and ap._leaf({section: patch}, path)[0]:
                effects.append(row.get("effect", "live"))
        return max(effects, key=["live", "restart", "deploy"].index)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth_headers.add(request.headers.get("authorization", ""))
        path = request.url.path
        if request.method == "GET" and path == ap.SERVER_CONFIG_PATH:
            return httpx.Response(
                200,
                json={
                    "sections": _merge(self.static, self.overlay),
                    "feature_flags": self._effective_flags(),
                    "editable_sections": [
                        "ai",
                        "chat",
                        "features",
                        "library",
                        "mcp",
                        "instance",
                        "theme",
                        "artifacts",
                        "auth",
                        "server",
                    ],
                    "danger_sections": ["auth", "server"],
                    "danger_fields": {"instance": ["custom_scripts"]},
                    "secret_key_patterns": ["secret", "token", "password", "api_key", "private", "credential", "dsn"],
                },
            )
        if request.method == "GET" and path == ap.OVERLAY_PATH:
            body = {"sections": copy.deepcopy(self.overlay), "omitted_keys": []}
            if self.reports_masked:
                body["null_leaves"] = [
                    {
                        "path": list(leaf),
                        "removable": leaf not in self.unremovable,
                        "masks_static": ap._leaf(self.static, leaf)[1] is not None,
                    }
                    for leaf in sorted(_null_paths(self.overlay))
                ]
            return httpx.Response(200, json=body)
        if request.method == "GET" and path == ap.GROUPS_PATH:
            return httpx.Response(200, json=[{"id": n.lower(), "name": n} for n in self.groups])
        if request.method == "POST" and path == ap.SERVER_CONFIG_PATH:
            body = json.loads(request.content)
            self.posts.append(body)
            if self.post_status != 200:
                return httpx.Response(self.post_status, json={"detail": self.post_detail})
            self.overlay = _patch(self.overlay, body["sections"])
            effects = {section: self._section_effect(section, patch) for section, patch in body["sections"].items()}
            restart_required = any(effect != "live" for effect in effects.values())
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "restart_required": restart_required,
                    "sections_effect": effects,
                    "restart_targets": ["api"] if restart_required else [],
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def _profile(tmp_path: Path, body: dict[str, Any]) -> Path:
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump({"name": "test", **body}))
    return path


def _run(instance: FakeInstance | None, profile: Path, *extra: str, env: dict[str, str] | None = None):
    out = io.StringIO()
    transport = instance.transport if instance else httpx.MockTransport(lambda r: pytest.fail("no request expected"))
    code = ap.main(
        ["--profile", str(profile), *extra], environ=ENV if env is None else env, transport=transport, out=out
    )
    return code, out.getvalue()


NEWS = {"news": {"path": "features.news_enabled", "value": False}}
NEWS_PATH = {"news": ("features", "news_enabled")}


def _news_instance(**kwargs: Any) -> FakeInstance:
    return FakeInstance(flags=[_flag("news", False)], switch_paths=NEWS_PATH, **kwargs)


def test_plan_lists_the_differences_and_writes_nothing(tmp_path):
    instance = _news_instance()
    profile = _profile(tmp_path, {"switches": NEWS, "settings": {"chat.concurrency_per_user": 3}})
    code, out = _run(instance, profile)
    assert code == ap.EXIT_OK
    assert instance.posts == []
    assert "~ switch news (features.news_enabled): effective false, source default, overlay unset -> false" in out
    assert "~ setting chat.concurrency_per_user: effective unset, overlay unset -> 3" in out
    assert "Plan: 2 change" in out
    assert "--apply" in out


def test_apply_writes_only_the_differences_then_verifies(tmp_path):
    instance = _news_instance(overlay={"chat": {"concurrency_per_user": 3}})
    profile = _profile(tmp_path, {"switches": NEWS, "settings": {"chat.concurrency_per_user": 3, "ai.model": "m1"}})
    code, out = _run(instance, profile, "--apply")
    assert code == ap.EXIT_OK, out
    assert instance.posts == [{"sections": {"features": {"news_enabled": False}, "ai": {"model": "m1"}}}]
    assert instance.overlay == {
        "chat": {"concurrency_per_user": 3},
        "features": {"news_enabled": False},
        "ai": {"model": "m1"},
    }
    assert "After apply" not in out


def test_apply_is_idempotent(tmp_path):
    instance = _news_instance()
    profile = _profile(tmp_path, {"switches": NEWS, "settings": {"ai.model": "m1"}})
    first, _ = _run(instance, profile, "--apply")
    second, out = _run(instance, profile, "--apply")
    assert (first, second) == (ap.EXIT_OK, ap.EXIT_OK)
    assert len(instance.posts) == 1
    assert "Nothing to write." in out
    assert "Plan: 0 change, 2 in sync" in out


def test_a_null_in_the_profile_is_refused_before_any_request(tmp_path):
    profile = _profile(tmp_path, {"settings": {"features.news_enabled": None}})
    code, out = _run(None, profile, "--apply")
    assert code == ap.EXIT_USAGE
    assert "null is refused" in out
    assert "C7-005" in out


def test_a_null_switch_value_is_refused(tmp_path):
    profile = _profile(tmp_path, {"switches": {"news": {"path": "features.news_enabled", "value": None}}})
    code, out = _run(None, profile)
    assert code == ap.EXIT_USAGE
    assert "null is refused" in out


def test_a_null_overlay_leaf_is_overwritten_with_the_value_never_with_null(tmp_path):
    instance = _news_instance(overlay={"features": {"news_enabled": None}})
    code, _ = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_OK
    assert instance.posts == [{"sections": {"features": {"news_enabled": False}}}]


def test_write_payload_refuses_a_change_without_a_value():
    item = ap.Item(kind="setting", label="features.news_enabled", action=ap.CHANGE, path=("features", "news_enabled"))
    with pytest.raises(ap.ProfileError, match="no value to write"):
        ap.write_payload([item])


@pytest.mark.parametrize("missing", ["AGNES_RC_URL", "AGNES_RC_TOKEN"])
def test_missing_environment_fails_fast_without_a_request(tmp_path, missing):
    env = {k: v for k, v in ENV.items() if k != missing}
    code, out = _run(None, _profile(tmp_path, {"switches": NEWS}), env=env)
    assert code == ap.EXIT_USAGE
    assert f"missing required environment variable(s): {missing}" in out


def test_a_plain_http_url_is_refused(tmp_path):
    env = {**ENV, "AGNES_RC_URL": "http://instance.example.com"}
    code, out = _run(None, _profile(tmp_path, {"switches": NEWS}), env=env)
    assert code == ap.EXIT_USAGE
    assert "https://" in out


def test_the_token_cannot_be_passed_as_an_argument(tmp_path):
    with pytest.raises(SystemExit):
        ap.parse_args(["--profile", str(_profile(tmp_path, {})), "--token", TOKEN])


def test_the_token_is_sent_as_a_bearer_header_and_never_printed(tmp_path):
    instance = _news_instance(post_status=422, post_detail=f"bad value; Authorization: Bearer {TOKEN}")
    code, out = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.auth_headers == {f"Bearer {TOKEN}"}
    assert TOKEN not in out
    assert "answered 422" in out
    assert TOKEN not in repr(ap.load_target(ENV))


def test_a_locked_switch_that_differs_is_blocked_and_not_written(tmp_path):
    instance = FakeInstance(
        flags=[_flag("artifacts", True, editable=False, lock_reason="deploy-time only"), _flag("news", True)],
        switch_paths=NEWS_PATH,
    )
    profile = _profile(tmp_path, {"switches": {"artifacts": {"path": "artifacts.enabled", "value": False}, **NEWS}})
    code, out = _run(instance, profile, "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == [{"sections": {"features": {"news_enabled": False}}}]
    assert "locked on this instance: deploy-time only" in out


def test_an_env_pinned_switch_is_never_written(tmp_path):
    instance = FakeInstance(flags=[_flag("chat_provider", True, source="env", value_label="kai-agent", env_var="X")])
    profile = _profile(tmp_path, {"switches": {"chat_provider": {"path": "chat.provider", "value": "kai-agent"}}})
    code, out = _run(instance, profile, "--apply")
    assert code == ap.EXIT_OK, out
    assert instance.posts == []


def test_an_env_pinned_switch_that_differs_is_blocked(tmp_path):
    instance = FakeInstance(flags=[_flag("chat_provider", True, source="env", value_label="other", env_var="X")])
    profile = _profile(tmp_path, {"switches": {"chat_provider": {"path": "chat.provider", "value": "kai-agent"}}})
    code, out = _run(instance, profile, "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "pinned by the X environment variable" in out


def test_a_switch_unknown_to_an_older_release_is_skipped(tmp_path):
    instance = FakeInstance(flags=[])
    code, out = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_OK
    assert instance.posts == []
    assert "- switch news (features.news_enabled) [this instance has no such switch" in out


def test_a_secret_shaped_string_is_refused_before_any_write(tmp_path):
    instance = FakeInstance()
    code, out = _run(instance, _profile(tmp_path, {"settings": {"ai.api_key": "abc"}}), "--apply")
    assert code == ap.EXIT_USAGE
    assert instance.posts == []
    assert "secret-shaped" in out


def test_a_boolean_under_a_secret_shaped_name_is_allowed(tmp_path):
    instance = FakeInstance(flags=[_flag("mcp_query_param_token", False)])
    profile = _profile(
        tmp_path, {"switches": {"mcp_query_param_token": {"path": "mcp.allow_query_param_token", "value": False}}}
    )
    code, _ = _run(instance, profile, "--apply")
    assert code == ap.EXIT_OK
    assert instance.posts == [{"sections": {"mcp": {"allow_query_param_token": False}}}]


@pytest.mark.parametrize("key", ["auth.providers_order", "instance.custom_scripts"])
def test_danger_edits_are_refused(tmp_path, key):
    instance = FakeInstance()
    code, out = _run(instance, _profile(tmp_path, {"settings": {key: "x"}}), "--apply")
    assert code == ap.EXIT_USAGE
    assert instance.posts == []
    assert "danger" in out


def test_env_references_are_refused(tmp_path):
    code, out = _run(None, _profile(tmp_path, {"settings": {"ai.model": "${MODEL}"}}))
    assert code == ap.EXIT_USAGE
    assert "references are refused" in out


def test_a_missing_required_group_is_reported_not_created(tmp_path):
    instance = FakeInstance(groups=("Admin",))
    code, out = _run(instance, _profile(tmp_path, {"required_groups": ["Admin", "Everyone"]}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "! group Everyone [missing" in out


CHAT_SWITCH = {"chat": {"path": "chat.enabled", "value": True}}
CHAT_PATH = {"chat": ("chat", "enabled")}


def _chat_instance(**kwargs: Any) -> FakeInstance:
    return FakeInstance(flags=[_flag("chat", False, effect="restart")], switch_paths=CHAT_PATH, **kwargs)


@pytest.mark.parametrize(
    "body",
    [{"switches": CHAT_SWITCH}, {"settings": {"chat.concurrency_per_user": 3}}],
    ids=["chat-switch", "chat-setting"],
)
def test_a_write_that_needs_a_restart_exits_with_restart_pending(tmp_path, body):
    instance = _chat_instance()
    code, out = _run(instance, _profile(tmp_path, body), "--apply")
    assert code == ap.EXIT_RESTART, out
    assert len(instance.posts) == 1
    assert "restart_required=True restart_targets=['api']" in out
    assert "Restart pending" in out
    assert "After apply" not in out


def test_the_fake_reports_a_written_restart_switch_as_effective_like_the_server(tmp_path):
    instance = _chat_instance()
    _run(instance, _profile(tmp_path, {"switches": CHAT_SWITCH}), "--apply")
    second, out = _run(instance, _profile(tmp_path, {"switches": CHAT_SWITCH}), "--apply", "--verbose")
    assert second == ap.EXIT_OK
    assert "= switch chat (chat.enabled): effective true, source config, overlay true" in out
    assert len(instance.posts) == 1


def test_a_restart_switch_counts_as_pending_even_when_the_server_reports_live(tmp_path):
    instance = _chat_instance()
    original = instance.handler

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "POST":
            return httpx.Response(200, json={"status": "ok", "restart_required": False, "sections_effect": {}})
        return response

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {"switches": CHAT_SWITCH})), "--apply"],
        environ=ENV,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    assert code == ap.EXIT_RESTART, out.getvalue()


def test_a_response_without_restart_required_counts_as_pending(tmp_path):
    instance = _news_instance()
    original = instance.handler

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "POST":
            return httpx.Response(200, json={"status": "ok"})
        return response

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {"switches": NEWS})), "--apply"],
        environ=ENV,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    assert code == ap.EXIT_RESTART, out.getvalue()


def test_drift_after_a_restart_bound_write_still_exits_with_drift(tmp_path):
    instance = FakeInstance(flags=[_flag("chat", False, effect="restart")], switch_paths=CHAT_PATH, groups=("Admin",))
    profile = _profile(tmp_path, {"switches": CHAT_SWITCH, "required_groups": ["Everyone"]})
    code, out = _run(instance, profile, "--apply")
    assert code == ap.EXIT_DRIFT
    assert "Restart pending" in out


def test_a_live_write_exits_in_sync(tmp_path):
    instance = _news_instance()
    code, out = _run(instance, _profile(tmp_path, {"switches": NEWS, "settings": {"ai.model": "m1"}}), "--apply")
    assert code == ap.EXIT_OK, out
    assert "restart_required=False" in out
    assert "Restart pending" not in out


def test_a_setting_the_deployment_overrides_is_blocked(tmp_path):
    instance = FakeInstance(overlay={"ai": {"model": "m1"}})
    original = instance.handler

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "GET" and request.url.path == ap.SERVER_CONFIG_PATH:
            body = response.json()
            body["sections"]["ai"]["model"] = "pinned"
            return httpx.Response(200, json=body)
        return response

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {"settings": {"ai.model": "m1"}})), "--apply"],
        environ=ENV,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "deployment overrides it" in out.getvalue()


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"extra": 1}, "unknown top-level key"),
        ({"settings": {"chat": 1}}, "must be section.key"),
        ({"settings": {"chat.enabled": True}, "switches": {"chat": {"path": "chat.enabled", "value": True}}}, "twice"),
        ({"settings": {"chat.llm": "x", "chat.llm.provider": "vertex"}}, "parent of another path"),
        ({"switches": {"chat": {"path": "chat.enabled"}}}, "exactly the keys"),
        ({"settings": {"chat.models": ["a"]}}, "boolean, number or string"),
    ],
)
def test_malformed_profiles_are_refused(tmp_path, body, message):
    code, out = _run(None, _profile(tmp_path, body))
    assert code == ap.EXIT_USAGE
    assert message in out


def test_the_regression_profile_matches_the_switch_registry():
    from app.switches import SWITCHES

    registry = {switch.name: switch for switch in SWITCHES}
    profile = ap.load_profile(REGRESSION_PROFILE)
    for entry in profile.switches:
        switch = registry.get(entry.name)
        assert switch is not None, f"{entry.name} is not a switch in app/switches.py"
        assert entry.path == tuple(switch.config_keys), f"{entry.name}: path differs from app/switches.py"
        assert isinstance(entry.value, bool) is (switch.kind == "bool"), f"{entry.name}: value kind differs"


def test_the_regression_profile_holds_no_secret_or_danger_edit():
    from app.api.admin import _DANGER_FIELDS, _DANGER_SECTIONS, _EDITABLE_SECTIONS
    from app.config_env_refs import SECRET_KEY_PATTERNS

    profile = ap.load_profile(REGRESSION_PROFILE)
    snapshot = ap.Snapshot(
        flags={},
        merged={},
        overlay={},
        omitted=frozenset(),
        editable_sections=frozenset(_EDITABLE_SECTIONS),
        danger_sections=frozenset(_DANGER_SECTIONS),
        danger_fields={section: frozenset(fields) for section, fields in _DANGER_FIELDS.items()},
        secret_patterns=tuple(SECRET_KEY_PATTERNS),
        groups=frozenset(),
    )
    assert ap.refusals(profile, snapshot) == []
    assert all(entry.path[0] in _EDITABLE_SECTIONS for entry in profile.settings)


def test_plan_reports_every_null_overlay_leaf_as_drift_and_writes_nothing(tmp_path):
    instance = FakeInstance(
        static={"instance": {"brand": "Static brand"}},
        overlay={"instance": {"brand": None, "subtitle": None}, "theme": {"primary": None}},
    )
    code, out = _run(instance, _profile(tmp_path, {}))
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "x null-leaf instance.subtitle: overlay null -> unset" in out
    assert "x null-leaf theme.primary: overlay null -> unset" in out
    assert (
        "! null-leaf instance.brand: overlay null "
        "[left in place: removing it would let the static instance.yaml value take effect]"
    ) in out
    assert "Plan: 0 change, 0 in sync, 0 skip, 1 blocked, 2 unset" in out
    assert "Plan only: 0 change(s) and 2 null leaf removal(s) would be written." in out


def test_apply_unsets_a_null_leaf_that_hides_nothing(tmp_path):
    instance = _news_instance(overlay={"theme": {"primary": None}, "features": {"news_enabled": False}})
    code, out = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_OK, out
    assert instance.posts == [{"sections": {"theme": {"primary": None}}}]
    assert instance.overlay == {"features": {"news_enabled": False}}
    second, again = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert second == ap.EXIT_OK
    assert len(instance.posts) == 1
    assert "Nothing to write." in again


def test_apply_leaves_a_null_leaf_that_masks_a_static_value(tmp_path):
    instance = FakeInstance(static={"instance": {"brand": "Static brand"}}, overlay={"instance": {"brand": None}})
    code, out = _run(instance, _profile(tmp_path, {}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert instance.overlay == {"instance": {"brand": None}}
    assert "left in place: removing it would let the static instance.yaml value take effect" in out


def test_a_null_leaf_is_left_when_the_instance_cannot_tell_what_it_hides(tmp_path):
    instance = FakeInstance(overlay={"theme": {"primary": None}}, reports_masked=False)
    code, out = _run(instance, _profile(tmp_path, {}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "does not report whether instance.yaml holds a value under it (no null_leaves)" in out


@pytest.mark.parametrize(
    ("overlay", "reason"),
    [
        ({"ai": {"vertex": {"project_id": None}}}, "per-instance infrastructure"),
        ({"chat": {"llm": {"vertex": {"project_id": None}}}}, "per-instance infrastructure"),
        ({"auth": {"allowed_domain": None}}, "danger-zone"),
        ({"ai": {"api_key": None}}, "secret-shaped"),
    ],
    ids=["ai-project-id", "chat-project-id", "danger", "secret"],
)
def test_a_null_leaf_the_profile_must_not_touch_is_never_unset(tmp_path, overlay, reason):
    instance = FakeInstance(overlay=overlay)
    code, out = _run(instance, _profile(tmp_path, {}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert reason in out


@pytest.mark.parametrize("key", ["ai.vertex.project_id", "chat.llm.vertex.project_id"])
def test_a_profile_never_writes_a_project_id(tmp_path, key):
    code, out = _run(None, _profile(tmp_path, {"settings": {key: "some-gcp-project"}}), "--apply")
    assert code == ap.EXIT_USAGE
    assert "a profile never writes it" in out


def test_a_model_region_is_written_beside_the_regions_already_set(tmp_path):
    regions = {"ai": {"vertex": {"region": "eu", "model_regions": {"claude-opus-4-1": "us-east5"}}}}
    instance = FakeInstance(overlay=regions)
    profile = _profile(tmp_path, {"settings": {"ai.vertex.model_regions.claude-haiku-4-5": "europe-west1"}})
    code, out = _run(instance, profile)
    assert code == ap.EXIT_OK
    assert '~ setting ai.vertex.model_regions.claude-haiku-4-5: effective unset, overlay unset -> "europe-west1"' in out
    code, _ = _run(instance, profile, "--apply")
    assert code == ap.EXIT_OK
    assert instance.posts == [{"sections": {"ai": {"vertex": {"model_regions": {"claude-haiku-4-5": "europe-west1"}}}}}]
    assert instance.overlay["ai"]["vertex"] == {
        "region": "eu",
        "model_regions": {"claude-opus-4-1": "us-east5", "claude-haiku-4-5": "europe-west1"},
    }


def test_the_regression_profile_pins_the_vision_model_region():
    profile = ap.load_profile(REGRESSION_PROFILE)
    settings = {entry.path: entry.value for entry in profile.settings}
    assert settings[("ai", "vertex", "model_regions", "claude-haiku-4-5")] == "europe-west1"
    assert not [entry for entry in profile.settings if entry.path[-1] == "project_id"]


def test_the_regression_profile_keeps_every_swept_flag_off():
    from tests.remote.test_admin_config import EXCLUDED_FROM_SWEEP, SWEEP

    profile = {entry.name: entry for entry in ap.load_profile(REGRESSION_PROFILE).switches}
    for name, swept in SWEEP.items():
        assert name in profile, f"{name} is swept by test_admin_config.py but not pinned by the profile"
        assert profile[name].path == swept.path
        assert profile[name].value is False, f"{name} must be off for the sweep to run"
    for name in ("session_analysis", "session_analysis_clustering", "wallet"):
        assert name in EXCLUDED_FROM_SWEEP
        assert profile[name].value is False


def test_a_profile_write_below_a_null_parent_that_masks_a_static_value_is_blocked(tmp_path):
    instance = FakeInstance(
        static={"chat": {"llm": {"vertex": {"project_id": "static-project"}}}}, overlay={"chat": {"llm": None}}
    )
    code, out = _run(instance, _profile(tmp_path, {"settings": {"chat.llm.provider": "vertex"}}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "chat.llm is a null overlay leaf" in out
    assert "! null-leaf chat.llm" in out


def test_a_profile_write_below_a_null_parent_that_hides_nothing_replaces_it(tmp_path):
    instance = FakeInstance(overlay={"chat": {"llm": None}})
    code, out = _run(instance, _profile(tmp_path, {"settings": {"chat.llm.provider": "vertex"}}), "--apply")
    assert code == ap.EXIT_RESTART, out
    assert instance.posts == [{"sections": {"chat": {"llm": {"provider": "vertex"}}}}]
    assert "null-leaf" not in out


def test_a_null_leaf_the_export_leaves_out_is_still_reported_and_unset(tmp_path):
    instance = FakeInstance(overlay={"artifacts": {"chat": {"selection_images": None}}})
    original = instance.handler

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "GET" and request.url.path == ap.OVERLAY_PATH:
            body = response.json()
            body["sections"] = {}
            return httpx.Response(200, json=body)
        return response

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {})), "--apply"],
        environ=ENV,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    assert code == ap.EXIT_OK, out.getvalue()
    assert "x null-leaf artifacts.chat.selection_images" in out.getvalue()
    assert instance.posts == [{"sections": {"artifacts": {"chat": {"selection_images": None}}}}]


def test_a_null_parent_the_server_cannot_unset_is_reported_not_posted(tmp_path):
    instance = FakeInstance(overlay={"artifacts": {"chat": None}}, unremovable=(("artifacts", "chat"),))
    code, out = _run(instance, _profile(tmp_path, {}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "! null-leaf artifacts.chat: overlay null [left in place: the server refuses a null at this path" in out


def test_a_null_parent_the_server_cannot_unset_is_replaced_by_a_declared_value_below_it(tmp_path):
    instance = FakeInstance(overlay={"artifacts": {"chat": None}}, unremovable=(("artifacts", "chat"),))
    code, out = _run(instance, _profile(tmp_path, {"settings": {"artifacts.chat.enabled": False}}), "--apply")
    assert code == ap.EXIT_OK, out
    assert instance.posts == [{"sections": {"artifacts": {"chat": {"enabled": False}}}}]


def test_a_null_leaf_whose_key_contains_a_dot_is_unset_at_its_own_path(tmp_path):
    instance = FakeInstance(overlay={"connectors": {"connector-x": {"FOO.BAR": None}}})
    original = instance.handler

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "GET" and request.url.path == ap.SERVER_CONFIG_PATH:
            body = response.json()
            body["editable_sections"].append("connectors")
            return httpx.Response(200, json=body)
        return response

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {})), "--apply"],
        environ=ENV,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    assert code == ap.EXIT_OK, out.getvalue()
    assert instance.posts == [{"sections": {"connectors": {"connector-x": {"FOO.BAR": None}}}}]
    assert instance.overlay == {}
