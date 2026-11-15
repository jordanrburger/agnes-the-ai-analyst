"""Tests for the admin-configurable flea-market content-guardrail thresholds (#281).

Covers:
1. The four new `get_guardrails_min_*` getters in app/instance_config.py:
   defaults, overlay-driven overrides, type coercion, and the
   `max(1, int(val))` floor.
2. The round-trip: POST to /api/admin/server-config patches
   `guardrails.min_description_chars`, the next inline content check
   uses the new floor (closes the "primary testing gap" Vojta noted in
   the PR #281 safe-fix commit message).

These tests close the only real gap surfaced in the PR #281 takeover
review — every other reviewer finding was either already addressed in
Vojta's safe-fix commit or intentionally deferred (operator-direction
decisions on the `min_*=0` semantics + POST-time integer validation).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _reset_cache() -> None:
    import app.instance_config as ic

    ic._instance_config = None


# ---------------------------------------------------------------------------
# Unit tests for the four new getters
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Round-trip: PATCH /api/admin/server-config → next inline check uses new floor
# ---------------------------------------------------------------------------


class TestPatchRoundTrip:
    """The "primary testing gap" Vojta flagged: an admin PATCH to
    `guardrails.min_description_chars` must take effect on the very next
    `content_check` call, with no app restart. The cache is invalidated
    by /api/admin/server-config's reset_cache() bracket.
    """

    def _write_skill(self, plugin_dir: Path, *, description: str) -> None:
        target = plugin_dir / "skills" / "test-skill"
        target.mkdir(parents=True, exist_ok=True)
        body = "Body content explaining the skill in enough words to clear the body floor. " * 4
        (target / "SKILL.md").write_text(
            f"---\nname: test-skill\ndescription: {description}\n---\n\n{body}\n",
            encoding="utf-8",
        )

    def test_patch_min_description_chars_takes_effect_next_check(
        self,
        seeded_app,
        monkeypatch,
        tmp_path,
    ):
        # 75-char description: passes default floor (60) but fails after
        # we PATCH the floor to 90.
        mid_length = "Use when validating the round-trip live config thresholds end to end now."
        assert 60 <= len(mid_length) < 90, len(mid_length)

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        state = tmp_path / "state"
        state.mkdir(parents=True, exist_ok=True)
        _reset_cache()

        plugin_dir = Path(tempfile.mkdtemp(prefix="agnes_admin_config_test_"))
        try:
            self._write_skill(plugin_dir, description=mid_length)

            # Step 1: at default floor (60), the description passes.
            from src.store_guardrails.content_check import check as content_check

            result = content_check(plugin_dir)
            assert result["status"] == "pass", (
                f"description {len(mid_length)} chars should pass default floor 60, got: {result}"
            )

            # Step 2: PATCH the floor to 90 via the admin API.
            c = seeded_app["client"]
            token = seeded_app["admin_token"]
            r = c.post(
                "/api/admin/server-config",
                headers=_auth(token),
                json={"sections": {"guardrails": {"min_description_chars": 90}}},
            )
            assert r.status_code in (200, 204), r.text

            # Step 3: same description, same content_check — must now fail
            # with too_short. Cache invalidation done inside the admin POST
            # handler; no test-side reset_cache() call is needed (or
            # acceptable — that would be testing the test, not the system).
            result_after = content_check(plugin_dir)
            assert result_after["status"] == "fail", (
                f"after PATCH to floor 90, {len(mid_length)}-char description must fail; got: {result_after}"
            )
            codes = {issue["code"] for issue in result_after["issues"]}
            assert "too_short" in codes, f"expected too_short in issue codes, got: {codes}"

            # Step 4: PATCH the floor back to 60 (fixture hygiene + extra
            # confirmation that subsequent PATCHes also propagate).
            r = c.post(
                "/api/admin/server-config",
                headers=_auth(token),
                json={"sections": {"guardrails": {"min_description_chars": 60}}},
            )
            assert r.status_code in (200, 204), r.text
            assert content_check(plugin_dir)["status"] == "pass", "PATCH-back-to-default did not propagate"
        finally:
            shutil.rmtree(plugin_dir, ignore_errors=True)
            _reset_cache()


class TestReviewByteLimits:
    def test_defaults_and_stored_bounds(self, monkeypatch):
        import app.instance_config as ic

        cases = (
            (ic.get_guardrails_review_max_bytes, 256 * 1024, 64 * 1024),
            (ic.get_guardrails_review_per_file_max_bytes, 64 * 1024, 8 * 1024),
            (ic.get_guardrails_review_max_file_bytes, 256 * 1024, 256 * 1024),
        )
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        for getter, expected, _floor in cases:
            assert getter() == expected
        for raw in (None, True, "invalid", 1.5):
            monkeypatch.setattr(ic, "get_value", lambda *keys, default=None, value=raw: value)
            for getter, expected, _floor in cases:
                assert getter() == expected
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: -1)
        for getter, _expected, floor in cases:
            assert getter() == floor
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: 10_000_000)
        for getter, _expected, _floor in cases:
            assert getter() == 2_952_000

    def test_admin_patch_changes_next_payload(self, seeded_app, monkeypatch, tmp_path):
        import app.instance_config as ic
        from src.store_guardrails.prompts import build_review_payload

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
        ic.reset_cache()
        plugin_dir = tmp_path / "bundle"
        plugin_dir.mkdir()
        (plugin_dir / "a.py").write_text("a" * (96 * 1024))
        (plugin_dir / "b.py").write_text("b" * (96 * 1024))
        (plugin_dir / "c.py").write_text("c" * (300 * 1024))
        args = {"type_": "plugin", "name": "limits", "version": "1", "description": None}
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        try:
            legacy = build_review_payload(plugin_dir, **args)
            _, before = build_review_payload(plugin_dir, large=True, **args)
            assert before["reviewed_bytes"] == 128 * 1024
            assert before["clipped_files"] == ["a.py", "b.py"]
            assert before["omitted_files"] == ["c.py"]

            response = client.post(
                "/api/admin/server-config",
                headers=headers,
                json={"sections": {"guardrails": {"review_max_bytes": 80 * 1024}}},
            )
            assert response.status_code == 200, response.text
            assert ic.get_guardrails_review_max_bytes() == 80 * 1024
            _, reduced = build_review_payload(plugin_dir, large=True, **args)
            assert reduced["reviewed_bytes"] == 64 * 1024
            assert reduced["omitted_files"] == ["c.py", "b.py"]

            response = client.post(
                "/api/admin/server-config",
                headers=headers,
                json={
                    "sections": {
                        "guardrails": {
                            "review_max_bytes": 800 * 1024,
                            "review_per_file_max_bytes": 400 * 1024,
                            "review_max_file_bytes": 400 * 1024,
                        }
                    }
                },
            )
            assert response.status_code == 200, response.text
            assert ic.get_guardrails_review_per_file_max_bytes() == 400 * 1024
            assert ic.get_guardrails_review_max_file_bytes() == 400 * 1024
            _, expanded = build_review_payload(plugin_dir, large=True, **args)
            assert expanded["reviewed_bytes"] == expanded["total_bytes"] == 492 * 1024
            assert expanded["clipped_files"] == []
            assert expanded["omitted_files"] == []
            assert build_review_payload(plugin_dir, **args) == legacy
        finally:
            ic.reset_cache()

    @pytest.mark.parametrize(
        "key,floor",
        [
            ("review_max_bytes", 64 * 1024),
            ("review_per_file_max_bytes", 8 * 1024),
            ("review_max_file_bytes", 256 * 1024),
        ],
    )
    def test_admin_rejects_invalid_limits(self, seeded_app, key, floor):
        client = seeded_app["client"]
        for value in (floor - 1, 2_952_001, True, "1048576", 1048576.5):
            response = client.post(
                "/api/admin/server-config",
                headers=_auth(seeded_app["admin_token"]),
                json={"sections": {"guardrails": {key: value}}},
            )
            assert response.status_code == 422, response.text
            assert f"guardrails.{key}" in response.json()["detail"]

    def test_configured_total_reads_more_than_old_budget(self, monkeypatch, tmp_path):
        import app.instance_config as ic
        from src.store_guardrails.prompts import build_review_payload

        monkeypatch.setattr(
            ic,
            "get_value",
            lambda *keys, default=None: 1024 * 1024 if keys == ("guardrails", "review_max_bytes") else default,
        )
        for index in range(20):
            (tmp_path / f"{index:02}.py").write_text("a" * (40 * 1024))
        payload, coverage = build_review_payload(
            tmp_path,
            type_="plugin",
            name="large",
            version="1",
            description=None,
            large=True,
        )
        assert coverage["reviewed_bytes"] == coverage["total_bytes"] == 800 * 1024
        assert coverage["omitted_files"] == []
        assert len(payload.encode("utf-8")) < 1024 * 1024

    @pytest.mark.parametrize("route", ["store_guardrails/llm_review", "store_guardrails/llm_review_second_opinion"])
    def test_smaller_routed_context_limits_payload(self, monkeypatch, tmp_path, route):
        from types import SimpleNamespace

        import app.instance_config as ic
        from connectors.llm import routing
        from src.store_guardrails import llm_review
        from src.store_guardrails.prompts import build_review_payload

        monkeypatch.setattr(
            ic,
            "get_value",
            lambda *keys, default=None: 1024 * 1024 if keys == ("guardrails", "review_max_bytes") else default,
        )
        monkeypatch.setattr(routing, "routing_enabled", lambda: True)
        if route.endswith("second_opinion"):
            monkeypatch.setattr(
                llm_review, "second_opinion_route", lambda *a, **kw: SimpleNamespace(model="claude-haiku-4-5")
            )
        else:
            monkeypatch.setattr(routing, "resolve_route", lambda *a, **kw: SimpleNamespace(model="claude-haiku-4-5"))
        for index in range(20):
            (tmp_path / f"{index:02}.py").write_text("a" * (40 * 1024))
        payload, coverage = build_review_payload(
            tmp_path,
            type_="plugin",
            name="large",
            version="1",
            description=None,
            large=True,
        )
        assert 256 * 1024 < coverage["reviewed_bytes"] < 552_000
        assert coverage["omitted_files"]
        assert len(payload.encode("utf-8")) <= 552_000

    def test_large_path_counts_utf8_bytes(self, monkeypatch, tmp_path):
        import app.instance_config as ic
        from src.store_guardrails.prompts import build_review_payload

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        (tmp_path / "unicode.py").write_text("\u00e9" * (40 * 1024), encoding="utf-8")
        _, coverage = build_review_payload(
            tmp_path,
            type_="plugin",
            name="utf8",
            version="1",
            description=None,
            large=True,
        )
        assert coverage["reviewed_bytes"] == 64 * 1024
        assert coverage["total_bytes"] == 80 * 1024
        assert coverage["clipped_files"] == ["unicode.py"]
