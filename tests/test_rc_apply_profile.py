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
    ) -> None:
        self.flags = flags or []
        self.static = static or {}
        self.overlay = overlay or {}
        self.groups = groups
        self.switch_paths = switch_paths or {}
        self.post_status = post_status
        self.post_detail = post_detail
        self.section_effects = SECTION_EFFECTS if section_effects is None else section_effects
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


def test_a_null_in_the_profile_is_refused_before_any_request(tmp_path):
    profile = _profile(tmp_path, {"settings": {"features.news_enabled": None}})
    code, out = _run(None, profile, "--apply")
    assert code == ap.EXIT_USAGE
    assert "null is refused" in out
    assert "C7-005" in out


def test_a_null_overlay_leaf_is_overwritten_with_the_value_never_with_null(tmp_path):
    instance = _news_instance(overlay={"features": {"news_enabled": None}})
    code, _ = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_OK
    assert instance.posts == [{"sections": {"features": {"news_enabled": False}}}]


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


def test_a_secret_shaped_string_is_refused_before_any_write(tmp_path):
    instance = FakeInstance()
    code, out = _run(instance, _profile(tmp_path, {"settings": {"ai.api_key": "abc"}}), "--apply")
    assert code == ap.EXIT_USAGE
    assert instance.posts == []
    assert "secret-shaped" in out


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


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"extra": 1}, "unknown top-level key"),
        ({"fingerprint_sections": False}, "distinct section names"),
        ({"fingerprint_sections": [" data_apps "]}, "distinct section names"),
        ({"fingerprint_sections": ["data_apps", "data_apps"]}, "distinct section names"),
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


def test_every_null_leaf_the_profile_does_not_declare_is_reported_and_left_in_place(tmp_path):
    instance = _news_instance(
        overlay={"instance": {"brand": None, "subtitle": None}, "theme": {"primary": None}, "features": {}}
    )
    plan, out = _run(instance, _profile(tmp_path, {"switches": NEWS}))
    assert plan == ap.EXIT_DRIFT
    for path in ("instance.brand", "instance.subtitle", "theme.primary"):
        assert f"! null-leaf {path}: overlay null [left in place:" in out
    assert "Plan: 1 change, 0 in sync, 0 skip, 3 blocked" in out
    assert "Plan only: 1 change(s) would be written." in out
    code, _ = _run(instance, _profile(tmp_path, {"switches": NEWS}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == [{"sections": {"features": {"news_enabled": False}}}]
    assert instance.overlay["instance"] == {"brand": None, "subtitle": None}
    assert instance.overlay["theme"] == {"primary": None}


def test_a_profile_value_below_a_null_parent_is_blocked_not_written(tmp_path):
    instance = FakeInstance(overlay={"chat": {"llm": None}})
    code, out = _run(instance, _profile(tmp_path, {"settings": {"chat.llm.provider": "vertex"}}), "--apply")
    assert code == ap.EXIT_DRIFT
    assert instance.posts == []
    assert "chat.llm is a null overlay leaf; writing below it would let every instance.yaml value it hides" in out
    assert "! null-leaf chat.llm: overlay null [left in place:" in out


def test_the_regression_profile_asserts_only_product_defaults_for_swept_flags():
    from app.instance_config import PRESET_COUPLED_FLAGS, preset_flag_default
    from app.switches import SWITCHES
    from tests.remote.test_admin_config import EXCLUDED_FROM_SWEEP, SWEEP

    registry = {switch.name: switch for switch in SWITCHES}
    profile = {entry.name: entry for entry in ap.load_profile(REGRESSION_PROFILE).switches}
    for name in sorted(set(SWEEP) | set(EXCLUDED_FROM_SWEEP)):
        if name not in profile:
            continue
        default = preset_flag_default(name) if name in PRESET_COUPLED_FLAGS else registry[name].default
        assert profile[name].value == default, f"{name}: the profile must assert the product default {default!r}"


def _plan_json(instance: FakeInstance, profile: Path, *extra: str):
    code, out = _run(instance, profile, "--json", *extra)
    return code, json.loads(out)


def test_json_plan_of_an_in_sync_instance(tmp_path):
    instance = _news_instance(overlay={"features": {"news_enabled": False}})
    code, plan = _plan_json(instance, _profile(tmp_path, {"switches": NEWS}))
    assert code == ap.EXIT_OK
    assert [row["label"] for row in plan["in_sync"]] == ["news (features.news_enabled)"]
    assert plan["changes"] == plan["blocked"] == plan["skipped"] == plan["unknown_on_release"] == []


def test_json_plan_of_a_drifted_instance_and_check_after_apply(tmp_path):
    profile = _profile(tmp_path, {"switches": NEWS})
    code, plan = _plan_json(_news_instance(), profile)
    assert code == ap.EXIT_OK
    assert [row["path"] for row in plan["changes"]] == ["features.news_enabled"]
    assert plan["changes"][0]["desired"] is False
    code, plan = _plan_json(_news_instance(), profile, "--check")
    assert code == ap.EXIT_DRIFT
    code, plan = _plan_json(_news_instance(), profile, "--apply", "--check")
    assert code == ap.EXIT_OK
    assert plan["changes"] == []
    assert len(plan["in_sync"]) == 1


def test_json_plan_redacts_a_credential_like_desired_value():
    item = ap.Item("setting", "x", ap.CHANGE, ("a", "b"), desired=f"Authorization: Bearer {TOKEN}")
    assert TOKEN not in json.dumps(ap.plan_document([item]))


def test_json_plan_names_switches_the_release_does_not_declare(tmp_path):
    body = {"switches": {**NEWS, "future": {"path": "features.future_thing", "value": True}}}
    instance = _news_instance(overlay={"features": {"news_enabled": False}})
    code, plan = _plan_json(instance, _profile(tmp_path, body))
    assert code == ap.EXIT_OK
    assert [row["path"] for row in plan["unknown_on_release"]] == ["features.future_thing"]
    assert plan["skipped"] == []


def test_check_fails_when_changes_remain_after_apply(tmp_path):
    instance = _news_instance()
    original = instance.handler

    def stale(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"status": "ok", "restart_required": False, "sections_effect": {}})
        return original(request)

    out = io.StringIO()
    code = ap.main(
        ["--profile", str(_profile(tmp_path, {"switches": NEWS})), "--apply", "--check", "--json"],
        environ=ENV,
        transport=httpx.MockTransport(stale),
        out=out,
    )
    assert code == ap.EXIT_DRIFT
    assert len(json.loads(out.getvalue())["changes"]) == 1
