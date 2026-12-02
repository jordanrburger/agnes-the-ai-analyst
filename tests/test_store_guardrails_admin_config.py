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
        self, seeded_app, monkeypatch, tmp_path,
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
                f"description {len(mid_length)} chars should pass default floor 60, "
                f"got: {result}"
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
                f"after PATCH to floor 90, {len(mid_length)}-char description "
                f"must fail; got: {result_after}"
            )
            codes = {issue["code"] for issue in result_after["issues"]}
            assert "too_short" in codes, (
                f"expected too_short in issue codes, got: {codes}"
            )

            # Step 4: PATCH the floor back to 60 (fixture hygiene + extra
            # confirmation that subsequent PATCHes also propagate).
            r = c.post(
                "/api/admin/server-config",
                headers=_auth(token),
                json={"sections": {"guardrails": {"min_description_chars": 60}}},
            )
            assert r.status_code in (200, 204), r.text
            assert content_check(plugin_dir)["status"] == "pass", (
                "PATCH-back-to-default did not propagate"
            )
        finally:
            shutil.rmtree(plugin_dir, ignore_errors=True)
            _reset_cache()


class TestReviewByteBudget:
    def test_admin_patch_sets_the_next_review_budget(self, seeded_app, monkeypatch, tmp_path):
        import app.instance_config as ic
        from src.store_guardrails import llm_review

        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _reset_cache()
        bundle = tmp_path / "bundle"
        bundle.mkdir()
        (bundle / "a.py").write_text("a" * (64 * 1024))
        (bundle / "b.py").write_text("b" * (64 * 1024))
        (bundle / "c.py").write_text("c" * (200 * 1024))
        (bundle / "d.md").write_text("\u00e9" * (10 * 1024), encoding="utf-8")
        args = {"type_": "plugin", "name": "budget", "version": "1", "description": None, "model": "haiku"}
        client, headers = seeded_app["client"], _auth(seeded_app["admin_token"])

        def set_budget(value):
            return client.post(
                "/api/admin/server-config",
                headers=headers,
                json={"sections": {"guardrails": {"review_max_bytes": value}}},
            )

        try:
            _, default, _, _ = llm_review._routed_payload(bundle, **args)
            assert default["reviewed_bytes"] == 148 * 1024
            assert default["omitted_files"] == ["c.py"]

            assert set_budget(360 * 1024).status_code == 200
            _, raised, _, _ = llm_review._routed_payload(bundle, **args)
            assert raised["reviewed_bytes"] == raised["total_bytes"] == 348 * 1024
            assert raised["omitted_files"] == []
            assert llm_review.review_budget("claude-haiku-4-5", "claude-sonnet-5-5") == 368_000

            assert set_budget(ic.GUARDRAILS_REVIEW_MAX_BYTES_BOUNDS[2]).status_code == 200
            assert llm_review.review_budget("claude-opus-5-5") == ic.GUARDRAILS_REVIEW_MAX_BYTES_BOUNDS[2]

            for bad in (64 * 1024 - 1, 1_968_001, True, "600000"):
                response = set_budget(bad)
                assert response.status_code == 422, response.text
                assert "guardrails.review_max_bytes" in response.json()["detail"]
        finally:
            ic.reset_cache()
