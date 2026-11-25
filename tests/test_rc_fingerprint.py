from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "https://instance.example.com"
ENV = {"AGNES_RC_URL": BASE_URL, "AGNES_RC_TOKEN": "agnes_pat_DoNotPrintThisValue0123456789abcdef"}

spec = importlib.util.spec_from_file_location("rc_fingerprint_under_test", REPO_ROOT / "scripts/rc/fingerprint.py")
assert spec and spec.loader
fp = importlib.util.module_from_spec(spec)
sys.modules["rc_fingerprint_under_test"] = fp
spec.loader.exec_module(fp)


PROFILE = """
name: t
switches:
  news:
    path: features.news_enabled
    value: false
  future:
    path: features.future_thing
    value: true
settings:
  chat.llm.provider: vertex
"""

SYNCED = {"features": {"news_enabled": False, "future_thing": True}, "chat": {"llm": {"provider": "vertex"}}}


def _transport(
    overlay: dict,
    *,
    build_tag: str = "v1",
    flags: tuple[str, ...] = ("news",),
    merged: dict | None = None,
    settings: list[dict] | None = None,
    omitted: tuple[str, ...] = (),
    retired: tuple[str, ...] = (),
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/version":
            return httpx.Response(200, json={"version": build_tag, "build_tag": build_tag})
        if path == "/api/admin/server-config":
            return httpx.Response(
                200,
                json={
                    "sections": overlay if merged is None else merged,
                    "feature_flags": [
                        {
                            "name": name,
                            "effective": name == "future",
                            "source": "config",
                            "editable": True,
                            "effect": "live",
                        }
                        for name in flags
                    ],
                    "editable_sections": ["features", "chat"],
                    "secret_key_patterns": ["secret", "token"],
                },
            )
        if path == "/api/admin/server-config/overlay":
            return httpx.Response(
                200, json={"sections": overlay, "omitted_keys": list(omitted), "retired_keys": list(retired)}
            )
        if path == "/api/admin/groups":
            return httpx.Response(200, json=[])
        if path == "/api/admin/server-config/settings":
            return httpx.Response(200, json={"areas": [], "settings": settings or [], "cards": []})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _capture(tmp_path: Path, name: str, overlay: dict, **kwargs) -> Path:
    profile = tmp_path / "profile.yaml"
    profile.write_text(PROFILE)
    out = tmp_path / f"{name}.json"
    code = fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=_transport(overlay, **kwargs))
    assert code == fp.EXIT_EQUAL
    return out


def test_fingerprint_records_version_profile_state_and_a_secret_free_hash(tmp_path):
    overlay = {**SYNCED, "chat": {"llm": {"provider": "vertex"}, "api_token": "agnes_pat_hidden0123456789abcdef"}}
    out = _capture(tmp_path, "a", overlay, flags=("news", "future"))
    data = json.loads(out.read_text())
    assert data["build_tag"] == "v1"
    assert data["profile"] == {"in_sync": True, "unknown_on_release": []}
    assert data["engine"] == "vertex"
    assert "chat.api_token" not in data["leaves"]
    assert "hidden" not in out.read_text()


def test_compare_equal_and_differing(tmp_path, capsys):
    a = _capture(tmp_path, "a", SYNCED, flags=("news", "future"))
    same = _capture(tmp_path, "b", SYNCED, build_tag="v2", flags=("news", "future"))
    drifted = _capture(tmp_path, "c", {**SYNCED, "chat": {"llm": {"provider": "other"}}}, flags=("news", "future"))
    assert fp.main(["compare", str(a), str(same)]) == fp.EXIT_EQUAL
    assert fp.main(["compare", str(a), str(drifted)]) == fp.EXIT_DIFFERENT
    assert "differs: config.chat.llm.provider" in capsys.readouterr().out


def test_compare_sees_static_settings_and_numeric_token_budgets(tmp_path):
    def capture(name: str, budget: int, static: str) -> Path:
        merged = {**SYNCED, "chat": {"llm": {"provider": "vertex"}, "max_session_tokens": budget, "other": static}}
        profile = tmp_path / "profile.yaml"
        profile.write_text(PROFILE)
        out = tmp_path / f"{name}.json"
        transport = _transport(SYNCED, flags=("news", "future"), merged=merged)
        assert fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=transport) == 0
        return out

    base = capture("a", 1000, "x")
    assert fp.main(["compare", str(base), str(capture("b", 1000, "x"))]) == fp.EXIT_EQUAL
    assert fp.main(["compare", str(base), str(capture("c", 2000, "x"))]) == fp.EXIT_DIFFERENT
    assert fp.main(["compare", str(base), str(capture("d", 1000, "y"))]) == fp.EXIT_DIFFERENT


def test_compare_ignores_keys_unknown_on_either_release(tmp_path):
    candidate = _capture(tmp_path, "cand", SYNCED, flags=("news", "future"))
    older = {"features": {"news_enabled": False}, "chat": {"llm": {"provider": "vertex"}}}
    baseline = _capture(tmp_path, "base", older, build_tag="v0")
    assert json.loads(baseline.read_text())["profile"]["unknown_on_release"] == ["features.future_thing"]
    assert fp.main(["compare", str(candidate), str(baseline)]) == fp.EXIT_EQUAL


def test_compare_skips_the_instance_slug_and_keys_the_candidate_retired(tmp_path, capsys):
    def capture(name: str, slug: str, chat: dict, retired: tuple[str, ...] = ()) -> Path:
        overlay = {**SYNCED, "chat": {"llm": {"provider": "vertex"}, **chat}, "instance": {"slug": slug}}
        profile = tmp_path / "profile.yaml"
        profile.write_text(PROFILE + "fingerprint_sections:\n  - instance\n")
        out = tmp_path / f"{name}.json"
        transport = _transport(overlay, flags=("news", "future"), retired=retired)
        assert fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=transport) == 0
        return out

    candidate = capture("cand", "rc-qa", {}, retired=("chat.bootstrap_marketplace",))
    baseline = capture("base", "qa-baseline", {"bootstrap_marketplace": True})
    assert fp.main(["compare", str(candidate), str(baseline)]) == fp.EXIT_EQUAL
    drifted = capture("drift", "qa-baseline", {"bootstrap_marketplace": True, "max_session_tokens": 5})
    assert fp.main(["compare", str(candidate), str(drifted)]) == fp.EXIT_DIFFERENT
    assert capsys.readouterr().out.strip() == "differs: config.chat.max_session_tokens"
    retired_on_baseline = capture("old", "qa-baseline", {}, retired=("chat.bootstrap_marketplace",))
    assert fp.main(["compare", str(baseline), str(retired_on_baseline)]) == fp.EXIT_DIFFERENT
    for name, slug in (("legacy_a", "a1"), ("legacy_b", "b2")):
        legacy = json.loads(candidate.read_text())
        legacy["leaves"]["instance.slug"] = slug
        legacy["settings"]["instance.slug"] = {"value": slug, "configured": True}
        (tmp_path / f"{name}.json").write_text(json.dumps(legacy))
    assert fp.main(["compare", str(tmp_path / "legacy_a.json"), str(tmp_path / "legacy_b.json")]) == fp.EXIT_EQUAL


def test_compare_sees_a_pinned_switch_that_differs_and_skips_defaults_and_unknown_ones(tmp_path, capsys):
    def write(name: str, switches: dict) -> Path:
        out = tmp_path / f"{name}.json"
        out.write_text(
            json.dumps({"build_tag": name, "profile": {"in_sync": True}, "leaves": {}, "switches": switches})
        )
        return out

    locked_on = {"value": True, "pinned": True}
    baseline = write(
        "baseline",
        {"data_apps": locked_on, "news": {"value": True, "pinned": False}, "mode": {"value": "auto", "pinned": True}},
    )
    newer = write(
        "newer",
        {
            "data_apps": locked_on,
            "news": {"value": False, "pinned": False},
            "mode": {"value": "auto", "pinned": True},
            "only_new": locked_on,
        },
    )
    unlocked = write("unlocked", {"data_apps": {"value": False, "pinned": False}})
    reselected = write("reselected", {"mode": {"value": "select", "pinned": False}})
    assert fp.main(["compare", str(baseline), str(newer)]) == fp.EXIT_EQUAL
    assert fp.main(["compare", str(baseline), str(unlocked)]) == fp.EXIT_DIFFERENT
    assert fp.main(["compare", str(baseline), str(reselected)]) == fp.EXIT_DIFFERENT
    out = capsys.readouterr().out
    assert "differs: switch.data_apps" in out and "differs: switch.mode" in out


def test_compare_covers_a_fingerprint_section_the_profile_does_not_write(tmp_path, capsys):
    def capture(name: str, cache_seconds: int) -> Path:
        merged = {**SYNCED, "data_apps": {"query_cache_seconds": cache_seconds}}
        profile = tmp_path / "profile.yaml"
        profile.write_text(PROFILE + "fingerprint_sections:\n  - data_apps\n")
        out = tmp_path / f"{name}.json"
        transport = _transport(SYNCED, flags=("news", "future"), merged=merged)
        assert fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=transport) == 0
        return out

    assert fp.main(["compare", str(capture("a", 60)), str(capture("b", 0))]) == fp.EXIT_DIFFERENT
    assert "differs: config.data_apps.query_cache_seconds" in capsys.readouterr().out


def test_compare_sees_a_configured_setting_the_section_projection_leaves_out(tmp_path, capsys):
    def row(key: str, value, source: str = "changed", **extra) -> dict:
        return {"key": key, "section": key.split(".")[0], "kind": "integer", "value": value, "source": source, **extra}

    def capture(name: str, refresh: dict, *rows: dict) -> Path:
        profile = tmp_path / "profile.yaml"
        profile.write_text(PROFILE + "fingerprint_sections:\n  - data_apps\n")
        out = tmp_path / f"{name}.json"
        merged = {**SYNCED, "data_apps": {"query_cache_seconds": 60}}
        settings = [refresh, row("data_apps.signing_key", None, kind="secret", secret_set=True), *rows]
        transport = _transport(
            SYNCED, flags=("news", "future"), merged=merged, settings=settings, omitted=("data_apps.scripts[0].html",)
        )
        assert fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=transport) == 0
        return out

    refresh = "data_apps.credential_refresh_days"
    base = capture(
        "a",
        row(refresh, 30),
        row("data_apps.home", True, "default"),
        row("data_apps.query_cache_seconds", 60),
        row("data_apps.object_store.bucket", "rc-qa-apps"),
        row("data_apps.callback", "https://user:one@hooks.example.com/x"),
        row("data_apps.project_id", "one"),
        row("data_apps.targets", {"x": [{"project_id": "one", "size": 1}]}),
        row("data_apps.scripts", [{"html": "one"}]),
    )
    captured = json.loads(base.read_text())["settings"]
    for hidden in (
        "data_apps.signing_key",
        "data_apps.project_id",
        "data_apps.object_store.bucket",
        "data_apps.callback",
        "data_apps.scripts",
    ):
        assert hidden not in captured
    same = capture(
        "b",
        row(refresh, 30),
        row("data_apps.home", False, "default"),
        row("data_apps.query_cache_seconds", 60),
        row("data_apps.object_store.bucket", "qa-baseline-apps"),
        row("data_apps.callback", "https://user:two@hooks.example.com/x"),
        row("data_apps.only_new", 1),
        row("data_apps.project_id", "two"),
        row("data_apps.targets", {"x": [{"project_id": "two", "size": 1}]}),
        row("data_apps.scripts", [{"html": "two"}]),
    )
    assert fp.main(["compare", str(base), str(same)]) == fp.EXIT_EQUAL
    resized = capture("e", row(refresh, 30), row("data_apps.targets", {"x": [{"project_id": "one", "size": 2}]}))
    assert fp.main(["compare", str(base), str(resized)]) == fp.EXIT_DIFFERENT
    overridden = capture("f", row(refresh, 30), row("data_apps.query_cache_seconds", 0, "env"))
    assert fp.main(["compare", str(base), str(overridden)]) == fp.EXIT_DIFFERENT
    assert fp.main(["compare", str(base), str(capture("c", row(refresh, 7)))]) == fp.EXIT_DIFFERENT
    assert fp.main(["compare", str(base), str(capture("d", row(refresh, 14, "default")))]) == fp.EXIT_DIFFERENT
    assert "differs: setting.data_apps.credential_refresh_days" in capsys.readouterr().out


def test_compare_skips_per_instance_endpoints_and_keeps_behavioural_base_urls(tmp_path, capsys):
    def capture(name: str, gateway: str, kai: str, anonymizer: str) -> Path:
        merged = {
            **SYNCED,
            "chat": {"llm": {"provider": "vertex"}, "kai_agent_url": kai},
            "ai": {"base_url": gateway},
            "extraction": {"anonymization": {"llm": {"base_url": anonymizer}}},
        }
        providers = {"own": {"base_url": gateway, "model": "m"}}
        settings = [
            {"key": "ai.providers", "section": "ai", "kind": "map", "value": providers, "source": "changed"},
        ]
        profile = tmp_path / "profile.yaml"
        profile.write_text(PROFILE + "fingerprint_sections:\n  - ai\n  - extraction\n")
        out = tmp_path / f"{name}.json"
        transport = _transport(SYNCED, flags=("news", "future"), merged=merged, settings=settings)
        assert fp.main(["--out", str(out), "--profile", str(profile)], environ=ENV, transport=transport) == 0
        return out

    base = capture("a", "https://gw-a", "http://kai-a", "")
    leaves = json.loads(base.read_text())["leaves"]
    assert "ai.base_url" not in leaves and "chat.kai_agent_url" not in leaves
    assert fp.main(["compare", str(base), str(capture("b", "https://gw-b", "http://kai-b", ""))]) == fp.EXIT_EQUAL
    assert fp.main(["compare", str(base), str(capture("c", "https://gw-a", "http://kai-a", "http://ner"))]) == 1
    assert "differs: config.extraction.anonymization.llm.base_url" in capsys.readouterr().out
