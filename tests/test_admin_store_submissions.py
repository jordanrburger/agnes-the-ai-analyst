"""Admin endpoints for the flea-market guardrail submissions surface.

Covers:
  * Listing — non-admin gets 403, admin gets the table
  * Override — flips status + entity visibility, writes audit row
  * Retry — re-queues a review_error / blocked_llm submission
  * Delete — wipes both submission row and entity bundle
  * Override edge: inline-blocked submissions without an entity_id
    cannot be overridden (refused with 409)
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from app.utils import get_store_dir
from src.db import close_system_db, get_system_db
from src.repositories.users import UserRepository


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    close_system_db()
    app = shared_app
    yield TestClient(app)
    close_system_db()


def _create_user(client, email, password="UserPass1!"):
    ph = PasswordHasher()
    conn = get_system_db()
    user_id = email.split("@")[0]
    UserRepository(conn).create(
        id=user_id,
        email=email,
        name=user_id,
        password_hash=ph.hash(password),
    )
    conn.close()
    r = client.post("/auth/token", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return user_id, {"access_token": r.json()["access_token"]}


def _create_admin(client, email="admin@x.com"):
    from tests.helpers.auth import grant_admin

    user_id, cookies = _create_user(client, email, password="AdminPass1!")
    conn = get_system_db()
    grant_admin(conn, user_id)
    conn.close()
    return user_id, cookies


def _make_skill_zip(skill_name: str = "probe") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            f"{skill_name}/SKILL.md",
            f"---\nname: {skill_name}\ndescription: Use when staging a clean reference bundle for admin-review pipeline tests\n---\n\n"
            + ("Body that is intentionally long enough to clear quality thresholds. " * 6),
        )
    return buf.getvalue()


def _make_eval_skill_zip(skill_name: str = "bad") -> bytes:
    """A skill with a bash-eval script — guaranteed to fail static_security."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            f"{skill_name}/SKILL.md",
            f"---\nname: {skill_name}\ndescription: Use when staging a bundle that intentionally trips static-security review checks\n---\n\n"
            + ("Body. " * 50),
        )
        zf.writestr(f"{skill_name}/run.sh", "#!/bin/sh\neval $1\n")
    return buf.getvalue()


def _seed_quarantined_entity(
    user_id: str,
    user_email: str,
    skill_name: str = "quarantined",
    description: str = "Description seeded for tests — long enough to pass content checks.",
    *,
    status: str = "blocked_llm",
    static_findings=None,
    llm_summary: str = "test stub finding",
):
    """Seed a hidden flea entity + matching submission row + on-disk
    bundle, mimicking the post-LLM-review-blocked state.

    Inline failures (manifest, static-security, content) are now
    hard-rejected upstream and never create DB rows. Tests that
    previously triggered the v30 ``submission_blocked`` path by
    uploading a bad bundle must seed the quarantined state directly
    via this helper. The default status is ``blocked_llm`` — the only
    status path that still creates a hidden+pending entity.

    Returns ``(entity_id, submission_id)``.
    """
    import uuid as _uuid

    from src.repositories.store_entities import StoreEntitiesRepository
    from src.repositories.store_submissions import StoreSubmissionsRepository
    from src.store_naming import suffixed_name

    entity_id = _uuid.uuid4().hex
    username = user_email.split("@")[0]

    store_dir = get_store_dir()
    entity_dir = store_dir / entity_id
    plugin_root = entity_dir / "plugin"
    skill_subdir = plugin_root / "skills" / suffixed_name(skill_name, username)
    skill_subdir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_subdir / "SKILL.md"
    skill_md.write_text(
        f"---\nname: {suffixed_name(skill_name, username)}\n"
        f"description: {description}\n---\n\n" + ("Body content. " * 30),
    )
    run_sh = skill_subdir / "run.sh"
    run_sh.write_text("#!/bin/sh\neval $1\n")
    # v1 seed dir so the version download / restore endpoints find it.
    v1_plugin = entity_dir / "versions" / "v1" / "plugin"
    v1_plugin.parent.mkdir(parents=True, exist_ok=True)
    import shutil as _shutil

    _shutil.copytree(plugin_root, v1_plugin)

    # Mirror the InlineResult.to_response_dict() shape that the runner
    # would have produced. Static findings are surfaced verbatim in the
    # quarantine banner template (_quarantine_banner.html).
    findings = (
        static_findings
        if static_findings is not None
        else [
            {
                "file": "run.sh",
                "line": 2,
                "category": "code_exec",
                "severity": "high",
                "reason": "shell eval expanding a variable",
                "snippet": "eval $1",
            },
        ]
    )
    inline_checks = {
        "manifest": {"status": "pass", "issues": []},
        "static_security": {"status": "fail", "findings": findings},
        "content": {"status": "pass", "issues": []},
        "quality": {"status": "pass", "issues": []},
    }

    conn = get_system_db()
    StoreEntitiesRepository(conn).create(
        id=entity_id,
        owner_user_id=user_id,
        owner_username=username,
        type="skill",
        name=skill_name,
        description=description,
        category=None,
        version="1.0.0",
        file_size=512,
        visibility_status="hidden",
    )
    sub_id = StoreSubmissionsRepository(conn).create(
        submitter_id=user_id,
        submitter_email=user_email,
        type="skill",
        name=skill_name,
        version="1.0.0",
        status=status,
        entity_id=entity_id,
        inline_checks=inline_checks,
        llm_findings={"risk_level": "high", "summary": llm_summary, "findings": findings},
        file_size=512,
        bundle_sha256="0" * 64,
    )
    conn.close()
    return entity_id, sub_id


# ---------------------------------------------------------------------------
# /api/admin/store/submissions — listing
# ---------------------------------------------------------------------------


class TestAdminListing:
    def test_non_admin_forbidden(self, web_client):
        _, user_cookies = _create_user(web_client, "user@x.com")
        r = web_client.get("/api/admin/store/submissions", cookies=user_cookies)
        assert r.status_code == 403

    def test_security_upload_creates_no_submission_row(self, web_client):
        """Static-security findings are hard-rejected — no submission row,
        no entity row, no bundle on disk. Replaces the v30 contract
        where inline failures landed in admin's queue at
        ``blocked_inline``.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, user_cookies = _create_user(web_client, "u@x.com")
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_eval_skill_zip("bad"), "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        assert c.status_code == 422
        detail = c.json()["detail"]
        assert detail["code"] == "security_blocked"
        # Findings are exposed inline so the wizard banner can render them.
        assert detail["checks"]["static_security"]["status"] == "fail"
        assert detail["checks"]["static_security"]["findings"]
        # No DB rows, no quarantined entity for the submitter to inspect.
        assert "submission_id" not in detail
        assert "entity_id" not in detail

        conn = get_system_db()
        items, _total = StoreSubmissionsRepository(conn).list_for_admin(
            submitter_id=user_id,
        )
        assert items == []
        ent_items, _ = StoreEntitiesRepository(conn).list(owner_user_id=user_id)
        assert ent_items == []
        conn.close()

        # Admin queue is empty: no row was ever created.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/api/admin/store/submissions",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        items = r.json()["items"]
        assert not any(s["submitter_id"] == user_id for s in items), (
            "security_blocked upload must not surface in admin queue"
        )

    def test_security_upload_emits_audit_log_entry(self, web_client):
        """A static-security rejection writes one ``store.upload.security_blocked``
        audit_log row carrying the findings + sha256 + size. That row is
        the *only* trace of the attempt; admin can grep audit_log for
        repeated offenders.
        """
        from src.repositories.audit import AuditRepository

        user_id, user_cookies = _create_user(web_client, "spammer@x.com")
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_eval_skill_zip("audit"), "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        assert c.status_code == 422
        assert c.json()["detail"]["code"] == "security_blocked"

        conn = get_system_db()
        rows, _cursor = AuditRepository(conn).query(
            user_id=user_id,
            action="store.upload.security_blocked",
            limit=10,
        )
        conn.close()
        assert len(rows) == 1
        params = rows[0].get("params") or {}
        if isinstance(params, str):
            params = json.loads(params)
        assert params.get("finding_count", 0) >= 1
        assert params.get("bundle_sha256")
        assert params.get("submitter_email") == "spammer@x.com"

    def test_inline_validation_returns_validation_failed_code(self, web_client):
        """A bundle that survives pre-bake but fails ``content_check``
        (description too short) goes through ``_reject_inline_or_continue``
        and is rejected with the new two-tier response: 422,
        ``detail.code == 'validation_failed'``, populated
        ``detail.checks`` shape, NO submission row, NO entity row,
        and NO audit_log entry (validation-tier failures are
        operator-fixable, not forensically interesting).

        Distinct from ``test_validation_failure_creates_no_audit_trail``
        below which exercises the pre-bake ``zip_missing_skill_md`` path
        — that one fails before inline checks ever run.
        """
        from src.repositories.audit import AuditRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        # Valid skill layout — pre-bake parses frontmatter, layout
        # check passes. But description is < 60 chars → content_check
        # fires inside run_inline_checks → _reject_inline_or_continue
        # returns validation_failed.
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "tiny/SKILL.md",
                "---\nname: tiny\ndescription: too short\n---\n\n" + ("Body text. " * 50),
            )
        short_desc_zip = buf.getvalue()

        user_id, user_cookies = _create_user(web_client, "shortdesc@x.com")
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", short_desc_zip, "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert detail["code"] == "validation_failed", detail
        # Frontend wizard (humanizeError in store_upload.html) reads
        # detail.checks.{manifest,content,quality} — lock the shape.
        assert set(detail["checks"].keys()) == {"manifest", "content", "quality"}
        assert detail["checks"]["content"]["status"] != "pass"

        # Validation-tier failures must not produce DB rows or audit entries.
        conn = get_system_db()
        items, _total = StoreSubmissionsRepository(conn).list_for_admin(
            submitter_id=user_id,
        )
        assert items == []
        rows, _cursor = AuditRepository(conn).query(
            user_id=user_id,
            action_prefix="store.upload.",
            limit=10,
        )
        conn.close()
        assert rows == [], "validation-tier rejection must not write audit_log entries"

    def test_validation_failure_creates_no_audit_trail(self, web_client):
        """A bundle that fails manifest validation (missing SKILL.md) is
        a fixable user error — no submission row, no entity row, and
        NO audit_log entry. The submitter just sees the wizard banner.
        """
        from src.repositories.audit import AuditRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        # Skill ZIP without the required SKILL.md — manifest_check fails.
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("broken/notes.md", "no manifest here\n")
        bad_zip = buf.getvalue()

        user_id, user_cookies = _create_user(web_client, "validation@x.com")
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", bad_zip, "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        assert c.status_code == 422
        # zip_missing_skill_md fires at metadata-extract (pre-bake), so
        # the response is a plain ``detail: "zip_missing_skill_md"`` —
        # but the contract under test is "no DB rows, no audit trail",
        # which is what we assert below.
        conn = get_system_db()
        items, _total = StoreSubmissionsRepository(conn).list_for_admin(
            submitter_id=user_id,
        )
        assert items == []
        rows, _cursor = AuditRepository(conn).query(
            user_id=user_id,
            action_prefix="store.upload.",
            limit=10,
        )
        conn.close()
        assert rows == [], "validation-tier rejection must not write audit_log entries"


# ---------------------------------------------------------------------------
# Override
# ---------------------------------------------------------------------------


class TestAdminOverride:
    def test_override_blocked_llm_publishes_entity(self, web_client):
        """Manually stage a blocked_llm row + entity, then override — the
        entity must flip to visibility_status='approved' and the
        submission to 'overridden'."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "submitter@x.com")
        conn = get_system_db()
        ents = StoreEntitiesRepository(conn)
        ents.create(
            id="ent-blk",
            owner_user_id=user_id,
            owner_username="submitter",
            type="skill",
            name="blocked-thing",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="pending",
        )
        subs = StoreSubmissionsRepository(conn)
        sid = subs.create(
            submitter_id=user_id,
            submitter_email="submitter@x.com",
            type="skill",
            name="blocked-thing",
            version="1.0.0",
            status="blocked_llm",
            entity_id="ent-blk",
            llm_findings={"risk_level": "high", "summary": "exfil"},
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "false positive — internal-only constants"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get("ent-blk")
        assert ent["visibility_status"] == "approved"
        sub = StoreSubmissionsRepository(conn).get(sid)
        assert sub["status"] == "overridden"
        assert sub["override_reason"].startswith("false positive")
        conn.close()

    def test_override_v2_edit_promotes_to_current(self, web_client, monkeypatch):
        """When an admin overrides a v2+ edit/restore submission, the
        entity must be promoted to that version — same end state as
        an LLM auto-approval. Pre-fix the override only flipped
        visibility, leaving entity.version_no at the prior approved
        version + live bundle bytes unchanged. Installers kept getting
        the old version."""
        from pathlib import Path

        from app.utils import get_store_dir
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails.runner import run_llm_review

        user_id, user_cookies = _create_user(web_client, "v2over@x.com")

        # Phase 1: clean v1 upload (guardrails off by default in tests) →
        # entity approved at version_no=1.
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("v2over"), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying admin override on a v2+ edit "
                    "promotes the entity to the overridden version "
                    "across the deferred-promotion path."
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        # Phase 2: flip guardrails on (LLM mocked to BLOCK), PUT v2.
        def mock_block(*args, **kwargs):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock-model",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )
        from src.store_guardrails import review_marker

        monkeypatch.setattr(
            "app.api.store.run_llm_review",
            lambda submission_id, **kw: review_marker.clear(submission_id, kw.get("review_token")),
        )

        # Build a v2 zip inline (slightly different body so the hash diverges).
        import io as _io
        import zipfile as _zip

        buf = _io.BytesIO()
        with _zip.ZipFile(buf, "w") as zf:
            zf.writestr(
                "v2over/SKILL.md",
                "---\nname: v2over\ndescription: "
                "Use when verifying admin override v2 promote behaviour after edit\n---\n\n"
                + ("V2 BODY text that is intentionally different from v1. " * 8),
            )
        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", buf.getvalue(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200, r.text

        # Drive the BG review synchronously so v2 lands at blocked_llm.
        conn = get_system_db()
        v2_sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            v2_sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk-test",
            model_loader=lambda: "mock-model",
        )

        conn = get_system_db()
        ent_before = StoreEntitiesRepository(conn).get(eid)
        sub_before = StoreSubmissionsRepository(conn).get(v2_sub_id)
        conn.close()
        # Pre-condition: blocked at v2, entity stayed at v1.
        assert sub_before["status"] == "blocked_llm"
        assert ent_before["version_no"] == 1
        v1_hash = ent_before["version"]

        # Phase 3: admin overrides v2. Entity must promote to v2 and
        # the on-disk live bundle must reflect v2's bytes.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{v2_sub_id}/override",
            json={"reason": "false positive — verified clean offline"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        conn = get_system_db()
        ent_after = StoreEntitiesRepository(conn).get(eid)
        conn.close()
        assert ent_after["version_no"] == 2, (
            f"override must promote entity to v2; got version_no={ent_after['version_no']}"
        )
        assert ent_after["version"] != v1_hash, "entity.version (hash) must move to v2 — stayed at v1 hash"
        # Live plugin/ dir must hold v2's bytes (compare to v2 source dir).
        v2_plugin = Path(get_store_dir()) / eid / "versions" / "v2" / "plugin"
        live_plugin = Path(get_store_dir()) / eid / "plugin"
        v2_files = sorted(p.name for p in v2_plugin.rglob("*") if p.is_file())
        live_files = sorted(p.name for p in live_plugin.rglob("*") if p.is_file())
        assert v2_files == live_files, (
            f"live plugin/ must mirror v2 dir after override; v2_files={v2_files} live_files={live_files}"
        )

    def test_override_v1_initial_upload_no_promote(self, web_client):
        """Override on an initial v1 (no prior approved version) must
        still work: entity already at version_no=1, no promotion needed.
        Regression guard so the v2+ promote logic doesn't break v1
        overrides (the audit log used to be the only signal here)."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "v1over@x.com")
        conn = get_system_db()
        ents = StoreEntitiesRepository(conn)
        ents.create(
            id="ent-v1-over",
            owner_user_id=user_id,
            owner_username="v1over",
            type="skill",
            name="v1-blocked",
            description="x" * 40,
            category=None,
            version="aaaaaaaaaaaaaaaa",
            file_size=10,
            visibility_status="pending",
        )
        subs = StoreSubmissionsRepository(conn)
        sid = subs.create(
            submitter_id=user_id,
            submitter_email="v1over@x.com",
            type="skill",
            name="v1-blocked",
            version="aaaaaaaaaaaaaaaa",
            status="blocked_llm",
            entity_id="ent-v1-over",
            llm_findings={"risk_level": "high", "summary": "x"},
        )
        # Backfill the v1 history entry submission_id so the promote
        # loop has a target to find.
        ents.update_history_submission_id("ent-v1-over", 1, sid)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "false positive — internal-only constants"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get("ent-v1-over")
        sub = StoreSubmissionsRepository(conn).get(sid)
        conn.close()
        assert ent["visibility_status"] == "approved"
        assert ent["version_no"] == 1, "v1 override must NOT trigger phantom promotion"
        assert sub["status"] == "overridden"

    def test_override_short_reason_rejected(self, web_client):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="e1",
            owner_user_id=user_id,
            owner_username="u",
            type="skill",
            name="x",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="pending",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="blocked_llm",
            entity_id="e1",
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "ok"},  # 2 chars < min_length=4
            cookies=admin_cookies,
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


class TestAdminDelete:
    """TCRD-276 — the queue's delete must not remove what people rely on.

    The defect: a button reading ``Delete`` under a confirm reading "Delete
    submission and its bundle?" that dropped the entity, ``rmtree``d its
    directory and removed every user's install. Two things were wrong — the
    copy understated it, and the reach did not belong on a triage screen at
    all. The reach is now bounded by what people depend on
    (``src.store_versions.safe_to_remove_whole_item``): never published,
    nothing installed, no versions beyond this submission.

    Note the bound is NOT "is this the only version". A published skill that
    only ever had one version is still somebody's skill; keying on version
    count alone waved through the majority of published items, which is the
    original bug with a smaller blast radius.
    """

    @staticmethod
    def _seed(
        conn,
        *,
        eid,
        visibility="hidden",
        installs=0,
        versions=1,
        version_no=1,
        status="blocked_llm",
        name=None,
        owner="author",
    ):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository

        name = name or eid
        StoreEntitiesRepository(conn).create(
            id=eid,
            owner_user_id=owner,
            owner_username=owner,
            type="skill",
            name=name,
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status=visibility,
        )
        if version_no != 1:
            conn.execute("UPDATE store_entities SET version_no = ? WHERE id = ?", [version_no, eid])
        subs = StoreSubmissionsRepository(conn)
        sids = [
            subs.create(
                submitter_id=owner,
                submitter_email=f"{owner}@x.com",
                type="skill",
                name=name,
                version=f"{n + 1}.0.0",
                status=status if n == versions - 1 else "approved",
                entity_id=eid,
            )
            for n in range(versions)
        ]
        inst = UserStoreInstallsRepository(conn)
        for n in range(installs):
            inst.install(f"{eid}-holder{n}", eid)
        return sids

    # -- the case the button exists for ------------------------------------

    def test_deletes_a_rejected_upload_nobody_depends_on(self, web_client):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        (sid,) = self._seed(conn, eid="spam")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get("spam") is None
        # TCRD-276: the row is TOMBSTONED, not dropped. It used to be deleted
        # outright, destroying the sha256 / size / verdict an admin needs
        # after the fact and hiding the delete from the queue's "Deleted"
        # filter. Same contract as the entity hard-delete.
        row = StoreSubmissionsRepository(conn).get(sid)
        assert row is not None
        assert row["status"] == "deleted"
        assert row["entity_id"] == "spam", "tombstone keeps the pointer for the audit timeline"
        conn.close()

    def test_delete_purges_votes_and_lint_findings(self, web_client):
        """The route must run the SAME cleanup as the entity hard-delete.

        It used to open-code a partial copy: entity row + directory +
        installs, but no submission tombstone, no votes, no lint findings —
        leaving votes and findings unreachable behind a row that no longer
        existed.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_entity_votes import StoreEntityVotesRepository
        from src.repositories.store_lint import StoreLintRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _create_user(web_client, "author@x.com")
        voter_id, _ = _create_user(web_client, "voter@x.com")
        conn = get_system_db()
        (sid,) = self._seed(conn, eid="ent-orphan")
        votes = StoreEntityVotesRepository(conn)
        votes.vote("ent-orphan", voter_id, 1)
        lint = StoreLintRepository(conn)
        lint.replace_findings(
            "ent-orphan",
            lint.start_run("test"),
            [{"rule_id": "r1", "severity": "warn", "message": "m"}],
            "hash-abc",
        )
        assert votes.get_aggregate("ent-orphan")["up"] == 1
        assert lint.latest_findings("ent-orphan")
        conn.close()

        entity_dir = get_store_dir() / "ent-orphan"
        (entity_dir / "plugin").mkdir(parents=True)
        (entity_dir / "plugin" / "SKILL.md").write_text("body")

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get("ent-orphan") is None
        assert StoreSubmissionsRepository(conn).get(sid)["status"] == "deleted"
        assert StoreEntityVotesRepository(conn).get_aggregate("ent-orphan")["up"] == 0, (
            "votes orphaned — delete_all_for_entity did not run"
        )
        assert StoreLintRepository(conn).latest_findings("ent-orphan") == [], (
            "lint findings orphaned — delete_for_entity did not run"
        )
        conn.close()
        assert not entity_dir.exists()

    def test_delete_audit_records_the_blast_radius(self, web_client):
        """The audit row has to say how much went, not just that something did."""
        from src.repositories.audit import AuditRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        (sid,) = self._seed(conn, eid="ent-radius")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        rows = AuditRepository(conn).query_for_resources([f"store_submission:{sid}"], limit=20)
        conn.close()
        deleted = [x for x in rows if x["action"] == "store.submission.deleted"]
        assert len(deleted) == 1, rows
        params = deleted[0]["params"]
        if isinstance(params, str):
            params = json.loads(params)
        assert params["submissions_tombstoned"] == 1
        assert params["installs_removed"] == 0, "this branch only runs with no installs"
        assert params["entity_id"] == "ent-radius"

    def test_delete_without_entity_drops_only_the_queue_row(self, web_client):
        """A purged / legacy row has no entity, no bundle and no installs.

        There is nothing to purge, so the queue row itself is what goes — and
        the route must not blow up looking for an entity that isn't there.
        """
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "purged@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="purged@x.com",
            type="skill",
            name="legacy",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        assert StoreSubmissionsRepository(conn).get(sid) is None
        conn.close()

    # -- everything the queue must refuse ---------------------------------

    @pytest.mark.parametrize(
        "label,seed_kwargs",
        [
            # THE case a version-count-only bound waved through: most skills
            # only ever have one version, and publishing one does not make it
            # disposable from a triage screen.
            ("published, one version, many installs", dict(visibility="approved", installs=12)),
            ("published, one version, no installs yet", dict(visibility="approved")),
            # Archived deliberately keeps serving existing installs.
            ("archived with installs", dict(visibility="archived", installs=3)),
            # visibility_status does not tell the whole story: a hidden item
            # reaches a group through a resource_grant.
            ("hidden but installed", dict(visibility="hidden", installs=4)),
            ("multiple submissions", dict(versions=2)),
            # A version can exist with no submission row (guardrails off at
            # upload), so the row count alone reads this as a sole upload.
            ("promoted past v1", dict(version_no=3)),
        ],
    )
    def test_delete_refused_when_anyone_depends_on_the_item(self, web_client, label, seed_kwargs):
        """Refused at the API, not merely hidden in the template.

        A hidden button is the same class of mistake as the misleading label:
        it looks fixed while a stale page or a curl still walks through.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(conn, eid="ent-dep", **seed_kwargs)
        installs_before = UserStoreInstallsRepository(conn).installer_count("ent-dep")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sids[-1]}", cookies=admin_cookies)
        assert r.status_code == 409, f"{label}: {r.text}"
        detail = r.json()["detail"]
        assert detail["code"] == "item_has_dependents"
        assert "/marketplace/flea/ent-dep" in detail["hint"]

        # Nothing moved.
        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get("ent-dep") is not None, f"{label}: item removed"
        assert UserStoreInstallsRepository(conn).installer_count("ent-dep") == installs_before
        subs = StoreSubmissionsRepository(conn)
        for sid in sids:
            assert subs.get(sid)["status"] != "deleted", f"{label}: row tombstoned anyway"
        conn.close()

    def test_entity_hard_delete_still_removes_everything(self, web_client):
        """The item-level delete is where a removal with dependents happens.

        Same _purge_entity path, so this is what proves the cleanup is
        complete — installs included, no sibling row left pointing at an
        entity that no longer exists, and no dangling ``resource_grants``
        row still targeting the deleted entity (it grants a group access to
        a `store_entity` id that no longer resolves to anything, and would
        otherwise sit there forever — see ``resource_grants_repo().
        delete_by_resource``).
        """
        from src.db import SYSTEM_EVERYONE_GROUP
        from src.repositories import resource_grants_repo, user_groups_repo
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_entity_votes import StoreEntityVotesRepository
        from src.repositories.store_lint import StoreLintRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(
            conn,
            eid="ent-sib",
            visibility="approved",
            installs=5,
            versions=2,
            status="approved",
        )
        StoreEntityVotesRepository(conn).vote("ent-sib", "ent-sib-holder0", 1)
        lint = StoreLintRepository(conn)
        lint.replace_findings(
            "ent-sib",
            lint.start_run("test"),
            [{"rule_id": "r1", "severity": "warn", "message": "m"}],
            "h",
        )
        everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
        resource_grants_repo().create(everyone["id"], "store_entity", "ent-sib")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete("/api/store/entities/ent-sib?hard=true", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        assert resource_grants_repo().list_all(resource_type="store_entity") == [], (
            "hard delete left a resource_grants row targeting a deleted entity"
        )

        conn = get_system_db()
        subs = StoreSubmissionsRepository(conn)
        assert StoreEntitiesRepository(conn).get("ent-sib") is None
        for sid in sids:
            row = subs.get(sid)
            assert row is not None and row["status"] == "deleted", f"{sid} left pointing at a deleted entity"
        assert UserStoreInstallsRepository(conn).installer_count("ent-sib") == 0
        assert StoreEntityVotesRepository(conn).get_aggregate("ent-sib")["up"] == 0
        assert StoreLintRepository(conn).latest_findings("ent-sib") == []
        conn.close()

    # -- what the page says ------------------------------------------------

    def test_delete_ui_names_the_item_wide_reach(self, web_client):
        """The label and confirm must not go back to saying "submission"."""
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        (sid,) = self._seed(conn, eid="ent-copy", name="copy-probe")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        # "Delete item + all installs" was the first attempt at this label. It
        # overstated: this branch is only reachable when nobody has it
        # installed, and the confirm below says so — so it named a consequence
        # that cannot happen. A destructive label that overstates trains
        # admins to discount labels, which is the same distrust the original
        # "Delete" earned by understating.
        assert "Delete this upload and its item" in html
        assert "Delete item + all installs" not in html, "the label must not name installs this branch cannot have"
        assert "Delete submission and its bundle?" not in html, "the old copy understated a destructive action"
        assert "removes the skill itself" in html, "confirm must state the real reach"
        assert "for everyone?" in html

    @pytest.mark.parametrize(
        "seed_kwargs,expected_reason",
        [
            (dict(visibility="approved", installs=12), "it is published"),
            (dict(visibility="archived", installs=2), "it is archived"),
            (dict(visibility="hidden", installs=1), "1 person has it installed"),
            (dict(visibility="hidden", installs=4), "4 people have it installed"),
            (dict(versions=2), "versions beyond this submission"),
        ],
    )
    def test_delete_ui_links_out_and_says_why(self, web_client, seed_kwargs, expected_reason):
        """No destructive button, a way through to the item page, and a reason.

        The admin should not be left guessing why Delete is on one row and
        absent from another.
        """
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(conn, eid="ent-dep-ui", **seed_kwargs)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sids[-1]}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "Delete item + all installs" not in html, (
            "the queue must not offer a one-click removal of something people rely on"
        )
        assert "Delete submission record" not in html
        assert "/marketplace/flea/ent-dep-ui" in html, "no way through to the item page"
        assert expected_reason in html, "the page must say why delete is not here"

    def test_the_reason_names_every_condition_that_applies(self, web_client):
        """Published AND installed must name both, not just the first one.

        The sentence's whole job is naming who is affected, and picking the
        first true reason dropped the people from it — on a page that had the
        install count in hand already. An admin reading "it is published"
        alone cannot tell a skill nobody has from one twelve colleagues use.
        """
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(conn, eid="ent-both", visibility="approved", installs=12, versions=2)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sids[-1]}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        # Short, parallel clauses in a list: the long forms explain
        # themselves and their trailing "so anyone can install it" turns a
        # joined sentence into a run-on.
        assert "12 people have it installed, it is published and it has other versions" in html
        assert "so anyone can install it" not in html, (
            "the self-explaining long form belongs to a lone reason, not a list"
        )

    def test_a_lone_reason_keeps_its_explanation(self, web_client):
        """Alone, a reason has room to say why it matters."""
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(conn, eid="ent-lone-pub", visibility="approved", installs=0, versions=1)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sids[-1]}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "it is published, so anyone can install it" in r.text

    def test_a_lone_condition_is_not_joined(self, web_client):
        """One reason reads as one clause — no stray "and"."""
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sids = self._seed(conn, eid="ent-one", visibility="hidden", installs=3, versions=1)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sids[-1]}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "3 people have it installed" in r.text
        assert "3 people have it installed and" not in r.text

    def test_delete_ui_scopes_the_label_when_there_is_no_entity(self, web_client):
        """No entity → the reach really is one row, and the copy says so."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "copy-purged@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="copy-purged@x.com",
            type="skill",
            name="legacy-copy",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "Delete submission record" in r.text
        assert "Delete item + all installs" not in r.text


# ---------------------------------------------------------------------------
# TCRD-235 — submitter notification on terminal admin decisions
# ---------------------------------------------------------------------------


class TestSubmitterNotifications:
    def test_override_notifies_submitter(self, web_client, monkeypatch):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "submitter@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="ent-notify-1",
            owner_user_id=user_id,
            owner_username="submitter",
            type="skill",
            name="notify-me",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="pending",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="submitter@x.com",
            type="skill",
            name="notify-me",
            version="1.0.0",
            status="blocked_llm",
            entity_id="ent-notify-1",
            llm_findings={"risk_level": "high", "summary": "exfil"},
        )
        conn.close()

        calls = []
        monkeypatch.setattr(
            "app.notifications.publish_notification",
            lambda user, payload: calls.append((user, payload)),
        )

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "false positive — internal-only constants"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        assert len(calls) == 1
        user, payload = calls[0]
        assert user == user_id
        assert payload["kind"] == "store_submission"
        assert payload["decision"] == "overridden"
        assert payload["submission_id"] == sid
        assert payload["name"] == "notify-me"
        assert payload["note"] == "false positive — internal-only constants"
        assert payload["title"] == "An admin approved “notify-me”"
        assert payload["event_key"] == f"store_submission:{sid}:overridden"
        assert payload["target_type"] == "store_submission" and payload["target_id"] == sid
        assert payload["url"].startswith("/marketplace/flea/")
        assert "false positive" not in payload["title"]

    def test_delete_notifies_submitter(self, web_client, monkeypatch):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "u3@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="ent-notify-2",
            owner_user_id=user_id,
            owner_username="u3",
            type="skill",
            name="deleted-thing",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            # A rejected upload nobody depends on — the only shape the queue's
            # delete still accepts (TCRD-276). It used to seed an `approved`
            # entity, which is now a 409: deleting a published item is an
            # item-level decision, not a queue action.
            visibility_status="hidden",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="u3@x.com",
            type="skill",
            name="deleted-thing",
            version="1.0.0",
            status="blocked_llm",
            entity_id="ent-notify-2",
        )
        conn.close()

        calls = []
        monkeypatch.setattr(
            "app.notifications.publish_notification",
            lambda user, payload: calls.append((user, payload)),
        )

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(
            f"/api/admin/store/submissions/{sid}",
            cookies=admin_cookies,
        )
        assert r.status_code == 204, r.text

        assert len(calls) == 1
        user, payload = calls[0]
        assert user == user_id
        assert payload["decision"] == "deleted"
        assert payload["name"] == "deleted-thing"
        assert payload["title"] == "An admin removed “deleted-thing”"
        assert payload["url"] is None
        assert payload["event_key"] == f"store_submission:{sid}:deleted"

    def test_override_notification_failure_does_not_break_endpoint(self, web_client, monkeypatch):
        """A broken notification channel must never fail the admin action —
        the override still lands even though the notify call raised."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "u4@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="ent-notify-3",
            owner_user_id=user_id,
            owner_username="u4",
            type="skill",
            name="still-works",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="pending",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="u4@x.com",
            type="skill",
            name="still-works",
            version="1.0.0",
            status="blocked_llm",
            entity_id="ent-notify-3",
        )
        conn.close()

        def boom(user, payload):
            raise RuntimeError("coordination backend exploded")

        monkeypatch.setattr("app.notifications.publish_notification", boom)

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "false positive — verified clean offline"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get("ent-notify-3")
        assert ent["visibility_status"] == "approved"
        conn.close()

    def test_rescan_does_not_notify(self, web_client, monkeypatch, tmp_path):
        """rescan re-queues review — an intermediate state, not a terminal
        decision — so the submitter must not be notified."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "u5@x.com")
        eid = _stage_entity_with_bundle(tmp_path, user_id, "rescan-notify")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="u5@x.com",
            type="skill",
            name="rescan-notify",
            version="1.0.0",
            status="approved",
            entity_id=eid,
        )
        conn.close()

        calls = []
        monkeypatch.setattr(
            "app.notifications.publish_notification",
            lambda user, payload: calls.append((user, payload)),
        )

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        assert calls == []


# ---------------------------------------------------------------------------
# List filters + pagination
# ---------------------------------------------------------------------------


def _seed_submissions(submitters):
    """Stage rows directly through the repo. Returns list of submission ids
    in insertion order so tests can reference rows."""
    from src.repositories.store_submissions import StoreSubmissionsRepository

    conn = get_system_db()
    ids = []
    subs = StoreSubmissionsRepository(conn)
    for u_id, u_email, type_, name, version, status in submitters:
        ids.append(
            subs.create(
                submitter_id=u_id,
                submitter_email=u_email,
                type=type_,
                name=name,
                version=version,
                status=status,
                entity_id=f"ent-{u_id}-{name}",
            )
        )
    conn.close()
    return ids


class TestAdminListFilters:
    def test_filter_by_submitter(self, web_client):
        u1, _ = _create_user(web_client, "alice@x.com")
        u2, _ = _create_user(web_client, "bob@x.com")
        _seed_submissions(
            [
                (u1, "alice@x.com", "skill", "thing", "1.0", "approved"),
                (u1, "alice@x.com", "skill", "other", "1.0", "blocked_llm"),
                (u2, "bob@x.com", "skill", "third", "1.0", "approved"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get(f"/api/admin/store/submissions?submitter={u1}", cookies=admin_cookies)
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_filter_by_type(self, web_client):
        u, _ = _create_user(web_client, "u@x.com")
        _seed_submissions(
            [
                (u, "u@x.com", "skill", "a", "1.0", "approved"),
                (u, "u@x.com", "agent", "b", "1.0", "approved"),
                (u, "u@x.com", "plugin", "c", "1.0", "approved"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get("/api/admin/store/submissions?type=agent", cookies=admin_cookies)
        assert r.status_code == 200
        assert r.json()["total"] == 1
        assert r.json()["items"][0]["type"] == "agent"

    def test_invalid_type_400(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/api/admin/store/submissions?type=bogus", cookies=admin_cookies)
        assert r.status_code == 400

    def test_filter_by_name_substring(self, web_client):
        u, _ = _create_user(web_client, "u@x.com")
        _seed_submissions(
            [
                (u, "u@x.com", "skill", "summarizer-pro", "1.0", "approved"),
                (u, "u@x.com", "skill", "summarizer-alpha", "1.0", "approved"),
                (u, "u@x.com", "skill", "totally-other", "1.0", "approved"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get("/api/admin/store/submissions?name=summarizer", cookies=admin_cookies)
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_filter_by_version_substring(self, web_client):
        u, _ = _create_user(web_client, "u@x.com")
        _seed_submissions(
            [
                (u, "u@x.com", "skill", "a", "1.0.0", "approved"),
                (u, "u@x.com", "skill", "b", "1.0.1", "approved"),
                (u, "u@x.com", "skill", "c", "2.0.0", "approved"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get("/api/admin/store/submissions?version=1.0", cookies=admin_cookies)
        assert r.status_code == 200
        assert r.json()["total"] == 2

    def test_combined_filters(self, web_client):
        u1, _ = _create_user(web_client, "alice@x.com")
        u2, _ = _create_user(web_client, "bob@x.com")
        _seed_submissions(
            [
                (u1, "alice@x.com", "skill", "x", "1.0", "blocked_llm"),
                (u1, "alice@x.com", "agent", "y", "1.0", "blocked_llm"),
                (u2, "bob@x.com", "skill", "z", "1.0", "blocked_llm"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get(
            f"/api/admin/store/submissions?submitter={u1}&type=skill",
            cookies=admin_cookies,
        )
        assert r.json()["total"] == 1


class TestAdminListPagination:
    def test_skip_limit_and_total(self, web_client):
        u, _ = _create_user(web_client, "u@x.com")
        _seed_submissions([(u, "u@x.com", "skill", f"thing-{i}", "1.0", "approved") for i in range(7)])
        _, admin_cookies = _create_admin(web_client)

        r = web_client.get("/api/admin/store/submissions?limit=3&skip=0", cookies=admin_cookies)
        b = r.json()
        assert b["total"] == 7 and len(b["items"]) == 3

        r = web_client.get("/api/admin/store/submissions?limit=3&skip=3", cookies=admin_cookies)
        b = r.json()
        assert b["total"] == 7 and len(b["items"]) == 3

        r = web_client.get("/api/admin/store/submissions?limit=3&skip=6", cookies=admin_cookies)
        b = r.json()
        assert b["total"] == 7 and len(b["items"]) == 1

    def test_limit_clamped(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/api/admin/store/submissions?limit=999999", cookies=admin_cookies)
        # Endpoint clamps to 500. No assertion on content; smoke test.
        assert r.status_code == 200
        assert r.json()["limit"] == 500


# ---------------------------------------------------------------------------
# Detail page
# ---------------------------------------------------------------------------


class TestAdminDetailPage:
    def test_detail_renders_for_existing_submission(self, web_client):
        u, _ = _create_user(web_client, "u@x.com")
        ids = _seed_submissions(
            [
                (u, "u@x.com", "skill", "thing", "1.0", "approved"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{ids[0]}", cookies=admin_cookies)
        assert r.status_code == 200
        body = r.text
        assert ids[0] in body
        assert "Back to all submissions" in body

    @pytest.mark.parametrize("provider_ready", [False, True])
    def test_a_held_review_offers_retry_and_an_in_flight_one_does_not(self, web_client, monkeypatch, provider_ready):
        from app.coordination import reset_coordination_for_tests
        from src.store_guardrails import review_marker

        monkeypatch.setenv("AGNES_COORDINATION_BACKEND", "memory")
        reset_coordination_for_tests()
        monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
        monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: provider_ready)
        u, _ = _create_user(web_client, "held@x.com")
        _, sub_id = _seed_quarantined_entity(u, "held@x.com", skill_name="heldrow", status="pending_llm")
        _, admin_cookies = _create_admin(web_client)

        held = web_client.get(f"/admin/store/submissions/{sub_id}", cookies=admin_cookies)
        assert held.status_code == 200, held.text
        assert 'data-action="retry"' in held.text
        assert 'data-action="override"' in held.text
        assert "Waiting for admin action" in held.text

        assert review_marker.mark_scheduled(sub_id)
        running = web_client.get(f"/admin/store/submissions/{sub_id}", cookies=admin_cookies)
        assert running.status_code == 200, running.text
        assert 'data-action="retry"' not in running.text
        assert 'data-action="override"' not in running.text
        assert "Review in progress" in running.text
        reset_coordination_for_tests()

    def test_detail_404_on_missing(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions/does-not-exist", cookies=admin_cookies)
        assert r.status_code == 404

    def test_detail_non_admin_forbidden(self, web_client):
        u, user_cookies = _create_user(web_client, "u@x.com")
        ids = _seed_submissions(
            [
                (u, "u@x.com", "skill", "thing", "1.0", "approved"),
            ]
        )
        r = web_client.get(f"/admin/store/submissions/{ids[0]}", cookies=user_cookies)
        assert r.status_code in (302, 401, 403)


# ---------------------------------------------------------------------------
# Rescan
# ---------------------------------------------------------------------------


def _stage_entity_with_bundle(tmp_root, owner_id, name, body=None):
    """Create a real on-disk plugin tree under DATA_DIR/store/<entity_id>/plugin
    so the rescan endpoint sees a bundle to scan."""
    import uuid
    from pathlib import Path

    from src.repositories.store_entities import StoreEntitiesRepository

    entity_id = uuid.uuid4().hex
    plugin_dir = Path(tmp_root) / "store" / entity_id / "plugin" / "skills" / name
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "SKILL.md").write_text(
        body
        or (
            "---\nname: "
            + name
            + "\ndescription: Use when staging a reference clean bundle so the admin rescan flow can re-run inline checks against it\n---\n\n"
            + ("Long body to satisfy quality and content guardrail thresholds. " * 8)
        ),
        encoding="utf-8",
    )
    conn = get_system_db()
    StoreEntitiesRepository(conn).create(
        id=entity_id,
        owner_user_id=owner_id,
        owner_username=owner_id,
        type="skill",
        name=name,
        description="Use when staging an entity row so admin rescan can re-evaluate the on-disk bundle against the inline guardrail tier",
        category=None,
        version="1.0.0",
        file_size=10,
        visibility_status="approved",
    )
    conn.close()
    return entity_id


class TestAdminRescan:
    def test_rescan_clean_bundle_pending_llm(self, web_client, tmp_path):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        eid = _stage_entity_with_bundle(tmp_path, u, "rescan-clean")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="rescan-clean",
            version="1.0.0",
            status="approved",
            entity_id=eid,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        # No ANTHROPIC_API_KEY in test env → guardrails disabled → auto-approved.
        assert r.json()["status"] in {"pending_llm", "approved"}

        conn = get_system_db()
        sub = StoreSubmissionsRepository(conn).get(sid)
        assert "retry_count" not in sub  # v34: column dropped
        conn.close()

    def test_rescan_dirty_bundle_blocks_inline(self, web_client, tmp_path):
        """A bundle that introduces a static-security violation since the
        original review must rescan to blocked_inline."""
        from pathlib import Path

        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        eid = _stage_entity_with_bundle(tmp_path, u, "rescan-dirty")
        # Inject a bash-eval script — re-rescan must catch it.
        bad = Path(tmp_path) / "store" / eid / "plugin" / "skills" / "rescan-dirty" / "run.sh"
        bad.write_text("#!/bin/sh\neval $1\n", encoding="utf-8")

        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="rescan-dirty",
            version="1.0.0",
            status="approved",
            entity_id=eid,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "blocked_inline"

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get(eid)
        assert ent["visibility_status"] == "hidden"
        sub = StoreSubmissionsRepository(conn).get(sid)
        assert sub["status"] == "blocked_inline"
        # Static-security finding from the new bash-eval is captured.
        ic = sub["inline_checks"]
        assert ic["static_security"]["status"] == "fail"
        assert any(f["category"] == "code_exec" for f in ic["static_security"]["findings"])
        conn.close()

    def test_rescan_without_entity_409(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 409

    def test_rescan_missing_bundle_410(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="approved",
            entity_id="missing-eid",
        )
        conn.close()
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 410

    def test_rescan_non_admin_forbidden(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, user_cookies = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="approved",
        )
        conn.close()
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/rescan",
            cookies=user_cookies,
        )
        assert r.status_code == 403


class TestAdminRetryReviewsStagedBundle:
    """Codex adversarial finding [CRITICAL C1]: admin retry was passing
    live `plugin/` to the LLM. For a v2+ pending_llm / blocked_llm /
    review_error submission, live still holds the prior approved
    version. A retry would review the WRONG bytes and the runner's
    hash-match promotion would then advance the entity to staged
    bytes that were never reviewed. Fixed by resolving the staged
    `versions/v<N>/plugin/` from the submission's version_history
    entry."""

    def test_retry_v2_blocked_passes_staged_dir_not_live(
        self,
        web_client,
        monkeypatch,
    ):
        from pathlib import Path

        from app.utils import get_store_dir
        from src.repositories.store_submissions import StoreSubmissionsRepository

        # v1 clean upload (guardrails off by default in tests).
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-retry-test")
        user_id, user_cookies = _create_user(web_client, "retrystaged@x.com")
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("retrystaged"), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying retry reads staged version bundle bytes not live for v2 blocked submissions"
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        # v2 PUT with guardrails on, LLM mocked to BLOCK → blocked_llm.
        def mock_block(*a, **kw):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )
        import io as _io
        import zipfile as _zip

        buf = _io.BytesIO()
        with _zip.ZipFile(buf, "w") as zf:
            zf.writestr(
                "retrystaged/SKILL.md",
                "---\nname: retrystaged\ndescription: "
                "Use when verifying that admin retry hits the staged dir bundle bytes for v2 blocked submissions\n---\n\n"
                + (
                    "V2-only body text that is intentionally long enough to clear the inline content-quality threshold. "
                    * 4
                ),
            )
        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", buf.getvalue(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200, r.text
        from src.store_guardrails.runner import run_llm_review

        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk",
            model_loader=lambda: "mock",
        )

        # Capture what review_bundle is called with on retry.
        seen = {}

        def spy_review_bundle(plugin_dir, **kw):
            seen["plugin_dir"] = plugin_dir
            return {
                "risk_level": "safe",
                "summary": "ok",
                "findings": [],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
                "content_quality": {"verdict": "pass", "issues": []},
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            spy_review_bundle,
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-retry-loader")

        # Admin retry.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sub_id}/retry",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        v2_dir = Path(get_store_dir()) / eid / "versions" / "v2" / "plugin"
        live_dir = Path(get_store_dir()) / eid / "plugin"
        assert seen["plugin_dir"] == v2_dir, (
            f"retry must review STAGED bytes ({v2_dir}); instead reviewed {seen['plugin_dir']} (live={live_dir})"
        )

    def test_rescan_v2_blocked_passes_staged_dir_not_live(
        self,
        web_client,
        monkeypatch,
    ):
        """Same invariant for rescan."""
        from pathlib import Path

        from app.utils import get_store_dir
        from src.repositories.store_submissions import StoreSubmissionsRepository

        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-rescan-test")
        user_id, user_cookies = _create_user(web_client, "rescanstaged@x.com")
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("rescanstaged"), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying rescan reads staged version bundle bytes not live for v2 blocked submissions"
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201
        eid = r.json()["id"]

        def mock_block(*a, **kw):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )
        import io as _io
        import zipfile as _zip

        buf = _io.BytesIO()
        with _zip.ZipFile(buf, "w") as zf:
            zf.writestr(
                "rescanstaged/SKILL.md",
                "---\nname: rescanstaged\ndescription: "
                "Use when verifying that admin rescan hits the staged dir bundle bytes for v2 blocked submissions\n---\n\n"
                + (
                    "V2 unique payload body line that is intentionally long enough to clear the inline content-quality threshold. "
                    * 4
                ),
            )
        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", buf.getvalue(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200, r.text
        from src.store_guardrails.runner import run_llm_review

        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk",
            model_loader=lambda: "mock",
        )

        # Spy on the inline pipeline. admin.py imports
        # `run_inline_checks` function-locally — patch at the source
        # module so the lookup at call time sees the spy.
        seen_inline: list = []
        from src.store_guardrails import run_inline_checks as orig_run_inline

        def spy_inline(plugin_dir, **kw):
            seen_inline.append(plugin_dir)
            return orig_run_inline(plugin_dir, **kw)

        monkeypatch.setattr(
            "src.store_guardrails.run_inline_checks",
            spy_inline,
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-rescan")

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{sub_id}/rescan",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        v2_dir = Path(get_store_dir()) / eid / "versions" / "v2" / "plugin"
        assert v2_dir in seen_inline, f"rescan must run inline against STAGED bytes ({v2_dir}); got {seen_inline}"


class TestOverrideForwardOnly:
    """Codex adversarial finding [HIGH H1]: override's promote loop
    used `target != current`, which would happily DEMOTE the live
    bundle when admin overrode a stale v2 submission while v3 was
    already approved + live. Forward-only: refuse the promote step
    when target_n <= current.

    Override of the row still flips status + visibility (admin's
    intent on the row itself is preserved); the on-disk live bundle
    just isn't rolled back."""

    def test_override_stale_v2_does_not_demote_when_v3_current(
        self,
        web_client,
        monkeypatch,
    ):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        # v1 clean, v2 PUT (mocked block) → blocked_llm, entity stays v1.
        # Set a fake API key so the BG task `run_llm_review` (scheduled
        # by the API after each PUT) can pass `default_api_key_loader`
        # — it then calls the mocked `review_bundle`, not the network.
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-override-test")
        user_id, user_cookies = _create_user(web_client, "demote@x.com")
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("demote"), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying override never demotes a currently-live newer version of the same entity"
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201
        eid = r.json()["id"]

        def mock_block(*a, **kw):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )

        # PUT v2 → blocked_llm.
        import io as _io
        import zipfile as _zip

        def _v2_zip():
            buf = _io.BytesIO()
            with _zip.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "demote/SKILL.md",
                    "---\nname: demote\ndescription: Use when v2 blocked path is exercised by admin override forward-only tests for the demote-protection invariant\n---\n\n"
                    + (
                        "V2 BODY content line long enough to clear the inline content-quality threshold for skill bodies. "
                        * 4
                    ),
                )
            return buf.getvalue()

        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", _v2_zip(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200
        from pathlib import Path

        from app.utils import get_store_dir
        from src.store_guardrails.runner import run_llm_review

        conn = get_system_db()
        v2_sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            v2_sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk",
            model_loader=lambda: "mock",
        )

        # PUT v3 with mocked-APPROVE → v3 becomes current.
        def mock_approve(*a, **kw):
            return {
                "risk_level": "safe",
                "summary": "ok",
                "findings": [],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
                "content_quality": {"verdict": "pass", "issues": []},
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_approve,
        )

        def _v3_zip():
            buf = _io.BytesIO()
            with _zip.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "demote/SKILL.md",
                    "---\nname: demote\ndescription: Use when v3 approved path is exercised by admin override forward-only tests for the demote-protection invariant\n---\n\n"
                    + (
                        "V3 BODY content line long enough to clear the inline content-quality threshold for skill bodies. "
                        * 4
                    ),
                )
            return buf.getvalue()

        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v3.zip", _v3_zip(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200
        conn = get_system_db()
        v3_sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            v3_sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v3" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk",
            model_loader=lambda: "mock",
        )
        conn = get_system_db()
        ent_at_v3 = StoreEntitiesRepository(conn).get(eid)
        conn.close()
        assert ent_at_v3["version_no"] == 3, f"v3 must auto-promote to current; got {ent_at_v3['version_no']}"
        v3_hash = ent_at_v3["version"]

        # Admin overrides stale v2 (status was blocked_llm). MUST NOT
        # demote live from v3 back to v2 bytes.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{v2_sub_id}/override",
            json={"reason": "cleared in offline review — leaving stale row"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text

        conn = get_system_db()
        ent_after = StoreEntitiesRepository(conn).get(eid)
        v2_sub_after = StoreSubmissionsRepository(conn).get(v2_sub_id)
        conn.close()
        assert ent_after["version_no"] == 3, (
            f"override of stale v2 must NOT demote live; got version_no={ent_after['version_no']} (expected 3)"
        )
        assert ent_after["version"] == v3_hash, "entity.version hash must stay at v3 — got demoted"
        # Submission row still flips to overridden (admin intent on the
        # row itself is preserved; only the on-disk roll-back is gated).
        assert v2_sub_after["status"] == "overridden"

    def test_override_byte_identical_v2_blocked_promotes_correctly(
        self,
        web_client,
        monkeypatch,
    ):
        """Codex adversarial-review follow-up on PR #330: confirm
        override's submission_id lookup resolves v2 correctly when
        its hash collides with v1's. Pre-PR-330 the override loop
        did hash-match-first-wins → stuck on v1's n=1; forward-only
        `1 > 1` skipped promote."""
        import io as _io
        import zipfile as _zip
        from pathlib import Path

        from app.utils import get_store_dir
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails.runner import run_llm_review

        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-override-identical")
        user_id, user_cookies = _create_user(web_client, "override-id@x.com")

        identical_body = (
            "Identical body content long enough to clear the inline content-quality threshold for skill bodies. " * 4
        )

        def _identical_zip():
            buf = _io.BytesIO()
            with _zip.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "overrideid/SKILL.md",
                    "---\nname: overrideid\ndescription: "
                    "Use when verifying override resolves v2 by "
                    "submission_id even when v2 hash matches v1 hash\n---\n\n" + identical_body,
                )
            return buf.getvalue()

        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _identical_zip(), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying override resolves v2 by submission_id even when v2 hash matches v1 hash"
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )

        def mock_block(*a, **kw):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", _identical_zip(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200, r.text
        conn = get_system_db()
        v2_sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        run_llm_review(
            v2_sub_id,
            plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
            conn_factory=get_system_db,
            api_key_loader=lambda: "sk",
            model_loader=lambda: "mock",
        )

        conn = get_system_db()
        ent_before = StoreEntitiesRepository(conn).get(eid)
        conn.close()
        assert ent_before["version_no"] == 1
        v1_hash = ent_before["version"]

        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(
            f"/api/admin/store/submissions/{v2_sub_id}/override",
            json={"reason": "false positive — cleared in offline review"},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        conn = get_system_db()
        ent_after = StoreEntitiesRepository(conn).get(eid)
        conn.close()
        assert ent_after["version_no"] == 2, (
            f"override must promote to v2 even when v2 hash matches v1's; got version_no={ent_after['version_no']}"
        )
        # Hash unchanged (identical bundle), but version_no DID move.
        assert ent_after["version"] == v1_hash


# ---------------------------------------------------------------------------
# v30: Download bundle, Sort by size, Quota
# ---------------------------------------------------------------------------


class TestAdminBundleDownload:
    def test_download_returns_zip(self, web_client):
        """Live blocked-LLM bundle is downloadable as a fresh ZIP. Inline
        rejections no longer persist bundles, so this exercises the LLM
        path via the seed helper."""
        user_id, _ = _create_user(web_client, "u@x.com")
        _entity_id, sub_id = _seed_quarantined_entity(
            user_id,
            "u@x.com",
            skill_name="dl",
        )

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/api/admin/store/submissions/{sub_id}/bundle.zip",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/zip"
        assert "attachment" in r.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            assert any("SKILL.md" in n for n in zf.namelist())
            assert any("run.sh" in n for n in zf.namelist())

    def test_download_bundle_with_diacritics_and_cjk_in_submission_name(self, web_client):
        user_id, _ = _create_user(web_client, "u@x.com")
        _entity_id, sub_id = _seed_quarantined_entity(
            user_id,
            "u@x.com",
            skill_name="Zpráva čtvrtletí 報告書",
        )

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/api/admin/store/submissions/{sub_id}/bundle.zip",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        assert "attachment" in r.headers["content-disposition"]

    def test_download_410_after_purge(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/api/admin/store/submissions/{sub_id}/bundle.zip",
            cookies=admin_cookies,
        )
        assert r.status_code == 410

    def test_download_non_admin_forbidden(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, user_cookies = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="x",
            version="1.0.0",
            status="approved",
            entity_id="some-id",
        )
        conn.close()
        r = web_client.get(
            f"/api/admin/store/submissions/{sub_id}/bundle.zip",
            cookies=user_cookies,
        )
        assert r.status_code == 403

    def test_download_v2_blocked_returns_staged_bundle_not_live(
        self,
        web_client,
        monkeypatch,
    ):
        """Codex adversarial review [LOW]: pre-fix the download
        streamed live `plugin/` bytes regardless of which submission
        was being inspected. Under deferred promotion (v37+), live
        holds the prior approved version's bytes — so downloading a
        blocked v2 returned v1's safe bundle while the admin was
        deciding whether to override the *staged* v2's risky bytes.
        Fixed: resolve the staged `versions/v<N>/plugin/` per
        submission via `_version_no_for_submission`."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-dl-test")
        user_id, user_cookies = _create_user(web_client, "dl-stage@x.com")
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("dlstage"), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying admin forensic download "
                    "serves staged version bytes for v2 blocked "
                    "submissions instead of the live prior version"
                ),
            },
            cookies=user_cookies,
        )
        assert r.status_code == 201, r.text
        eid = r.json()["id"]

        # PUT v2 with mocked LLM block.
        def mock_block(*a, **kw):
            return {
                "risk_level": "high",
                "summary": "mock block",
                "findings": [{"severity": "high", "category": "test", "file": "x", "explanation": "mock"}],
                "template_placeholders_found": 0,
                "reviewed_by_model": "mock",
                "error": None,
            }

        monkeypatch.setattr(
            "src.store_guardrails.llm_review.review_bundle",
            mock_block,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_enabled",
            lambda: True,
        )
        monkeypatch.setattr(
            "app.api.store.get_guardrails_llm_provider_ready",
            lambda: True,
        )
        import io as _io
        import zipfile as _zip

        v2_marker = "V2_STAGED_PAYLOAD_UNIQUE_TOKEN"
        buf = _io.BytesIO()
        with _zip.ZipFile(buf, "w") as zf:
            zf.writestr(
                "dlstage/SKILL.md",
                "---\nname: dlstage\ndescription: "
                "Use when verifying admin download returns staged bytes for v2 blocked submissions\n---\n\n"
                + (
                    f"{v2_marker}. Body content long enough to clear the inline content-quality threshold for skill bodies. "
                    * 3
                ),
            )
        r = web_client.put(
            f"/api/store/entities/{eid}",
            files={"file": ("v2.zip", buf.getvalue(), "application/zip")},
            cookies=user_cookies,
        )
        assert r.status_code == 200, r.text

        # Confirm v2 sub is blocked + entity stayed at v1 (live = v1 bytes).
        conn = get_system_db()
        v2_sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        v2_sub = StoreSubmissionsRepository(conn).get(v2_sub_id)
        ent = StoreEntitiesRepository(conn).get(eid)
        conn.close()
        assert v2_sub["status"] == "blocked_llm"
        assert ent["version_no"] == 1

        # Admin downloads the v2 submission's bundle. Must serve the
        # STAGED v2 bytes (contain v2_marker), NOT live v1 (which
        # doesn't).
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/api/admin/store/submissions/{v2_sub_id}/bundle.zip",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            blob = b""
            for n in zf.namelist():
                blob += zf.read(n)
        assert v2_marker.encode() in blob, (
            "admin download must return STAGED v2 bytes (missing the v2-only marker — got live v1 bytes instead)"
        )


class TestAdminSortBySize:
    def test_sort_file_size_asc_desc(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u, _ = _create_user(web_client, "u@x.com")
        conn = get_system_db()
        StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="big",
            version="1",
            status="approved",
            file_size=10000,
        )
        StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="med",
            version="1",
            status="approved",
            file_size=5000,
        )
        StoreSubmissionsRepository(conn).create(
            submitter_id=u,
            submitter_email="u@x.com",
            type="skill",
            name="tiny",
            version="1",
            status="approved",
            file_size=100,
        )
        conn.close()

        # Admin endpoint passes sort/order through to the repo whitelist
        # (#23). Confirm both directions via the API.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/api/admin/store/submissions?sort=file_size&order=asc",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        names = [i["name"] for i in r.json()["items"]]
        assert names == ["tiny", "med", "big"], names

        r = web_client.get(
            "/api/admin/store/submissions?sort=file_size&order=desc",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        names = [i["name"] for i in r.json()["items"]]
        assert names == ["big", "med", "tiny"], names

    def test_invalid_sort_key_400(self, web_client):
        """#23 — sort whitelist rejects bogus keys at the API edge.
        Pre-fix, an unknown key fell through to a substring-replace
        chain that could surface 500s; now it's a clean 400."""
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/api/admin/store/submissions?sort=injected__column",
            cookies=admin_cookies,
        )
        assert r.status_code == 400, r.text
        assert "invalid_sort_key" in r.text


class TestQuota:
    def test_quota_blocks_after_threshold(self, web_client, monkeypatch):
        """Quota gate triggers on the LLM-tier reject count. Inline
        failures no longer create rows, so the quota is seeded via
        the repo (mimicking two prior blocked_llm verdicts in the
        last 24h). The third upload is gated upstream by 429."""
        from app import instance_config as ic
        from src.repositories.store_submissions import StoreSubmissionsRepository

        monkeypatch.setattr(ic, "get_guardrails_blocked_quota_per_day", lambda: 2)

        user_id, user_cookies = _create_user(web_client, "spammer@x.com")
        conn = get_system_db()
        repo = StoreSubmissionsRepository(conn)
        for i in range(2):
            repo.create(
                submitter_id=user_id,
                submitter_email="spammer@x.com",
                type="skill",
                name=f"seed-{i}",
                version="1.0.0",
                status="blocked_llm",
                entity_id=None,
            )
        conn.close()

        # Third upload — any clean ZIP would do; expect 429 before the
        # guardrail pipeline runs.
        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("clean-after-quota"), "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        assert r.status_code == 429, r.text
        body = r.json()["detail"]
        assert body["code"] == "quota_exceeded"
        assert body["limit"] == 2

    def test_quota_disabled_with_zero(self, web_client, monkeypatch):
        """quota=0 disables the gate entirely. Seed many blocked_llm
        rows; clean uploads still succeed."""
        from app import instance_config as ic
        from src.repositories.store_submissions import StoreSubmissionsRepository

        monkeypatch.setattr(ic, "get_guardrails_blocked_quota_per_day", lambda: 0)

        user_id, user_cookies = _create_user(web_client, "trusted@x.com")
        conn = get_system_db()
        for i in range(5):
            StoreSubmissionsRepository(conn).create(
                submitter_id=user_id,
                submitter_email="trusted@x.com",
                type="skill",
                name=f"history-{i}",
                version="1.0.0",
                status="blocked_llm",
                entity_id=None,
            )
        conn.close()

        r = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("clean-zero-quota"), "application/zip")},
            data={"type": "skill"},
            cookies=user_cookies,
        )
        # Clean upload — passes inline guardrails. With ANTHROPIC_API_KEY
        # absent in tests the guardrail pipeline auto-disables so the
        # entity lands at ``approved`` (201). Assert the success codes
        # explicitly so a 500 from an unrelated regression doesn't
        # masquerade as quota-disabled.
        assert r.status_code in (200, 201), r.text

    def test_quota_counter_includes_blocked_llm_and_review_error(self, web_client):
        """The counter narrows to ``blocked_llm`` + ``review_error`` —
        inline failures no longer create rows. Legacy ``blocked_inline``
        rows from pre-cutover instances are intentionally excluded
        (kept in DB as historical audit, not counted toward the live
        quota)."""
        from datetime import datetime, timedelta

        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, user_cookies = _create_user(web_client, "spammer-9@x.com")
        conn = get_system_db()
        repo = StoreSubmissionsRepository(conn)
        for i, status in enumerate(("blocked_inline", "blocked_llm", "review_error")):
            repo.create(
                submitter_id="spammer-9",
                submitter_email="spammer-9@x.com",
                type="skill",
                name=f"q9-{i}",
                version="1.0.0",
                status=status,
                entity_id=None,
                inline_checks={"manifest": {"status": "fail"}},
            )
        since = datetime.now(UTC) - timedelta(hours=24)
        count = repo.count_blocked_for_submitter_since("spammer-9", since)
        conn.close()
        assert count == 2, f"counter must skip legacy blocked_inline; got {count}"


# ---------------------------------------------------------------------------
# v32+ quarantine semantics
# ---------------------------------------------------------------------------


class TestQuarantineGates:
    def test_owner_cannot_delete_quarantined(self, web_client):
        """Owner trying to DELETE their own quarantined (blocked_llm)
        entity must be refused — admin investigates first."""
        user_id, user_cookies = _create_user(web_client, "u@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(user_id, "u@x.com", "q1")

        r = web_client.delete(
            f"/api/store/entities/{entity_id}",
            cookies=user_cookies,
        )
        assert r.status_code == 403
        body = r.json()["detail"]
        assert body["code"] == "quarantined_owner_cannot_delete"

    def test_owner_can_withdraw_a_crashed_review(self, web_client):
        """`review_error` is not a verdict — the owner must have an exit.

        Seen in production: a skill whose inline checks all passed sat in
        `review_error` (the LLM call crashed) for a month. Delete and Edit
        were both locked and re-uploading 409'd with "delete the existing
        entity first", so the author had no way out of a state nothing had
        ever objected to.
        """
        user_id, user_cookies = _create_user(web_client, "crash@x.com")
        entity_id, _ = _seed_quarantined_entity(
            user_id,
            "crash@x.com",
            "crashed",
            status="review_error",
        )

        r = web_client.delete(
            f"/api/store/entities/{entity_id}",
            cookies=user_cookies,
        )
        assert r.status_code == 204, r.text

    def test_owner_can_withdraw_while_the_verdict_is_pending(self, web_client):
        """Nothing has been judged yet — withdrawing your own not-yet-public
        upload erases no evidence."""
        user_id, user_cookies = _create_user(web_client, "pend@x.com")
        entity_id, _ = _seed_quarantined_entity(
            user_id,
            "pend@x.com",
            "pending",
            status="pending_llm",
        )

        r = web_client.delete(
            f"/api/store/entities/{entity_id}",
            cookies=user_cookies,
        )
        assert r.status_code == 204, r.text

    def test_a_newer_unjudged_upload_does_not_clear_an_adverse_verdict(self, web_client):
        """Devin Review on #1263: the objection must not expire.

        Reading only the LATEST submission let an author walk out of the gate:
        re-upload once, and the fresh `pending_llm` row becomes "latest" while
        the `blocked_llm` verdict stops counting — exactly the withdrawal this
        refusal exists to prevent. The sibling predicate
        `_entity_review_blocked` scans the whole chain for the same reason.
        """
        from src.db import get_system_db
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, user_cookies = _create_user(web_client, "evade@x.com")
        entity_id, _ = _seed_quarantined_entity(user_id, "evade@x.com", "evader")

        conn = get_system_db()
        StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="evade@x.com",
            type="skill",
            name="evader",
            version="1.0.1",
            status="pending_llm",
            entity_id=entity_id,
            inline_checks={"manifest": {"status": "pass", "issues": []}},
        )
        conn.close()

        r = web_client.delete(f"/api/store/entities/{entity_id}", cookies=user_cookies)

        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == "quarantined_owner_cannot_delete"

    def test_admin_can_delete_quarantined(self, web_client):
        user_id, _ = _create_user(web_client, "u@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(user_id, "u@x.com", "q2")

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(
            f"/api/store/entities/{entity_id}",
            cookies=admin_cookies,
        )
        # DELETE returns 204 No Content per the API design rule landed in
        # this PR (tests/test_api_design_rules.py rule 2).
        assert r.status_code == 204, r.text

    def test_non_owner_non_admin_cannot_view_quarantined(self, web_client):
        """Random user navigating to ANY per-entity asset endpoint gets
        404 — same as if the entity didn't exist (no leak via 403).
        Covers every ``_enforce_visibility`` caller in app/api/store.py
        + the marketplace flea detail."""
        owner_id, _ = _create_user(web_client, "owner@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "q3")

        _, intruder_cookies = _create_user(web_client, "snoop@x.com")
        r = web_client.get(
            f"/api/store/entities/{entity_id}",
            cookies=intruder_cookies,
        )
        assert r.status_code == 404, "detail must 404 for non-owner"
        r = web_client.get(
            f"/api/store/entities/{entity_id}/files",
            cookies=intruder_cookies,
        )
        assert r.status_code == 404, "files must 404 for non-owner"
        r = web_client.get(
            f"/api/store/entities/{entity_id}/photo",
            cookies=intruder_cookies,
        )
        assert r.status_code == 404, "photo must 404 for non-owner"
        r = web_client.get(
            f"/api/store/entities/{entity_id}/docs/anything.md",
            cookies=intruder_cookies,
        )
        assert r.status_code == 404, "docs must 404 for non-owner"

    def test_quarantined_entity_excluded_from_store_entities_list(self, web_client):
        """Random non-owner non-admin hitting the public flea-listing
        (`/api/store/entities`) must NOT see another user's quarantined
        entry. Mirrors the marketplace-items coverage but on the
        store-namespaced listing."""
        owner_id, owner_cookies = _create_user(web_client, "qowner@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(
            owner_id,
            "qowner@x.com",
            "q-list",
        )

        _, intruder_cookies = _create_user(web_client, "qsnoop@x.com")
        r = web_client.get("/api/store/entities", cookies=intruder_cookies)
        assert r.status_code == 200
        ids = {it["id"] for it in r.json().get("items", [])}
        assert entity_id not in ids, (
            "non-owner non-admin saw another user's quarantined entity in /api/store/entities listing"
        )

        r = web_client.get("/api/store/entities", cookies=owner_cookies)
        owner_ids = {it["id"] for it in r.json().get("items", [])}
        assert entity_id in owner_ids, "owner should see own quarantined entity in their listing"

    def test_owner_can_view_their_quarantined_entity(self, web_client):
        owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "q4")

        r = web_client.get(
            f"/api/store/entities/{entity_id}",
            cookies=owner_cookies,
        )
        assert r.status_code == 200

    def test_install_quarantined_refused_for_non_admin(self, web_client):
        """Even owner cannot add their own quarantined item to my-stack."""
        owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
        entity_id, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "q5")

        r = web_client.post(
            f"/api/store/entities/{entity_id}/install",
            cookies=owner_cookies,
        )
        assert r.status_code == 409
        assert r.json()["detail"] == "entity_not_approved"


# ---------------------------------------------------------------------------
# v32+ marketplace consolidation: visibility gates + owner-visible cards
# ---------------------------------------------------------------------------


class TestMarketplaceFleaConsolidation:
    def test_marketplace_flea_detail_404_for_non_owner_quarantined(self, web_client):
        """Random non-owner non-admin pasting an entity_id into
        /marketplace/flea/{id} gets 404 — same policy as the now-deleted
        /store/{id}."""
        owner_id, _ = _create_user(web_client, "owner@x.com")
        eid, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "c1")

        _, intruder_cookies = _create_user(web_client, "snoop@x.com")
        r = web_client.get(f"/marketplace/flea/{eid}", cookies=intruder_cookies)
        assert r.status_code == 404
        r = web_client.get(f"/api/marketplace/flea/{eid}/detail", cookies=intruder_cookies)
        assert r.status_code == 404

    def test_marketplace_flea_detail_owner_sees_quarantine_banner(self, web_client):
        """Owner landing on /marketplace/flea/{id} sees the quarantine
        banner with the failure summary AND the actual finding details
        — not just a generic "Quarantined" header."""
        owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
        eid, _sub_id = _seed_quarantined_entity(
            owner_id,
            "owner@x.com",
            "c2",
            llm_summary="reviewer flagged the bash eval",
            static_findings=[
                {
                    "file": "run.sh",
                    "line": 2,
                    "severity": "high",
                    "category": "code_exec",
                    "reason": "shell eval expanding a variable",
                    "explanation": "shell eval expanding a variable",
                    "snippet": "eval $1",
                },
            ],
        )

        r = web_client.get(f"/marketplace/flea/{eid}", cookies=owner_cookies)
        assert r.status_code == 200
        body = r.text
        assert "vis-banner" in body
        assert "Quarantined" in body
        # blocked_llm path renders the LLM verdict summary + per-finding
        # list. Banner must surface BOTH so the submitter knows WHY
        # without having to ping an admin.
        assert "Security findings" in body, "banner missing 'Security findings' section"
        assert "run.sh" in body, "banner missing path of offending file"
        assert "shell eval" in body, "banner missing reviewer summary"

    def test_review_error_banner_shows_error_detail(self, web_client):
        """#review_error — banner must surface the underlying error
        message + any inline_checks the runner captured before bailing.
        Pre-fix the banner only said 'couldn't complete its check' with
        no actionable detail."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        owner_id, owner_cookies = _create_user(web_client, "rev-err@x.com")
        # Stage entity + submission directly so we can land in review_error.
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="ent-rev-err",
            owner_user_id=owner_id,
            owner_username="rev-err",
            type="skill",
            name="rev-err",
            description="Test review_error banner",
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="hidden",
        )
        StoreSubmissionsRepository(conn).create(
            submitter_id=owner_id,
            submitter_email="rev-err@x.com",
            type="skill",
            name="rev-err",
            version="1.0.0",
            status="review_error",
            entity_id="ent-rev-err",
            inline_checks={
                "manifest": {"status": "pass", "issues": []},
                "static_security": {"status": "pass", "findings": []},
                "quality": {"status": "pass", "issues": [], "template_placeholders": 0},
            },
            llm_findings={
                "risk_level": None,
                "summary": None,
                "findings": [],
                "template_placeholders_found": 0,
                "reviewed_by_model": None,
                "error": "LLMTimeoutError: Anthropic connection error",
            },
        )
        conn.close()

        r = web_client.get(
            "/marketplace/flea/ent-rev-err",
            cookies=owner_cookies,
        )
        assert r.status_code == 200
        assert "vis-banner" in r.text
        assert "errored" in r.text or "Under review" in r.text
        # The actionable error detail must surface.
        assert "LLMTimeoutError" in r.text, "review_error banner must surface llm_findings.error"

    def test_legacy_store_detail_url_returns_404(self, web_client):
        """The /store/{id} route was deleted in v32+. Stale bookmarks 404."""
        _, owner_cookies = _create_user(web_client, "u@x.com")
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("legacy"), "application/zip")},
            data={"type": "skill"},
            cookies=owner_cookies,
        )
        eid = c.json()["id"]
        r = web_client.get(f"/store/{eid}", cookies=owner_cookies)
        assert r.status_code == 404

    def test_marketplace_listing_includes_owner_quarantined(self, web_client):
        """Submitter sees their own non-approved entries in the
        /api/marketplace/items?tab=flea grid; non-owner does not."""
        owner_id, owner_cookies = _create_user(web_client, "owner@x.com")
        eid, _sub_id = _seed_quarantined_entity(owner_id, "owner@x.com", "c4")

        # Owner — their own quarantined card surfaces with is_viewer_owner=True.
        r = web_client.get("/api/marketplace/items?tab=flea", cookies=owner_cookies)
        assert r.status_code == 200
        items = r.json()["items"]
        own = [it for it in items if it["id"] == f"flea-{eid}"]
        assert own, f"owner should see own quarantined item; got {[it['id'] for it in items]}"
        assert own[0]["visibility_status"] != "approved"
        assert own[0]["is_viewer_owner"] is True

        # Non-owner — same listing must NOT surface the quarantined entry.
        _, snoop_cookies = _create_user(web_client, "snoop@x.com")
        r = web_client.get("/api/marketplace/items?tab=flea", cookies=snoop_cookies)
        assert r.status_code == 200
        items = r.json()["items"]
        snoop = [it for it in items if it["id"] == f"flea-{eid}"]
        assert not snoop, "non-owner must not see another user's quarantined item"


# ---------------------------------------------------------------------------
# v35 archive (soft delete) semantics
# ---------------------------------------------------------------------------


class TestArchiveSoftDelete:
    def _upload_clean(self, web_client, cookies, name="clean1"):
        """Helper: upload a clean skill that lands as approved (no API key
        in test env -> auto-approve via guardrails-disabled fallback)."""
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
            data={
                "type": "skill",
                "description": (
                    "Use when verifying lifecycle and admin flows over a "
                    "clean reference bundle that passes every guardrail tier"
                ),
            },
            cookies=cookies,
        )
        assert c.status_code == 201, c.text
        return c.json()["id"]

    def test_archive_frees_name_for_reupload(self, web_client):
        """v36 rename-on-archive: owner uploads `myskill`, archives,
        re-uploads `myskill` → 201. Both rows exist; archived row's
        name carries the `__archived__<epoch>` marker."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_naming import is_archived_name

        _, owner_cookies = _create_user(web_client, "rename-archive@x.com")
        eid_v1 = self._upload_clean(web_client, owner_cookies, name="myskill")
        # Archive v1.
        r = web_client.delete(
            f"/api/store/entities/{eid_v1}",
            cookies=owner_cookies,
        )
        assert r.status_code == 204, r.text

        # Re-upload under the original name — must succeed.
        eid_v2 = self._upload_clean(web_client, owner_cookies, name="myskill")
        assert eid_v2 != eid_v1, "re-upload should produce a new entity id"

        conn = get_system_db()
        repo = StoreEntitiesRepository(conn)
        v1 = repo.get(eid_v1)
        v2 = repo.get(eid_v2)
        conn.close()
        assert v1["visibility_status"] == "archived"
        assert is_archived_name(v1["name"]), f"archived row name must carry the rename suffix; got {v1['name']!r}"
        assert v2["visibility_status"] in ("approved", "pending")
        assert v2["name"] == "myskill", f"new row should keep plain name; got {v2['name']!r}"

    def test_archive_renames_baked_skill_dir_on_disk(self, web_client):
        """The on-disk `skills/<old_suffix>/` directory is renamed to
        `skills/<new_suffix>/` and SKILL.md frontmatter is rewritten
        in lockstep so consumers' Claude Code resolves the new slug."""
        from app.utils import get_store_dir
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_naming import suffixed_name

        owner_id, owner_cookies = _create_user(web_client, "disk-rename@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="diskskill")

        old_suffix = suffixed_name("diskskill", "disk-rename")
        old_dir = Path(get_store_dir()) / eid / "plugin" / "skills" / old_suffix
        assert old_dir.is_dir(), f"pre-archive: missing {old_dir}"

        web_client.delete(
            f"/api/store/entities/{eid}",
            cookies=owner_cookies,
        )

        conn = get_system_db()
        new_name = StoreEntitiesRepository(conn).get(eid)["name"]
        conn.close()
        new_suffix = suffixed_name(new_name, "disk-rename")
        new_dir = Path(get_store_dir()) / eid / "plugin" / "skills" / new_suffix
        assert new_dir.is_dir(), f"post-archive: missing {new_dir}"
        assert not old_dir.exists(), f"old slug dir must be gone post-archive; still found {old_dir}"
        # Frontmatter rewritten to new suffix.
        skill_md = (new_dir / "SKILL.md").read_text(encoding="utf-8")
        assert f"name: {new_suffix}" in skill_md, f"SKILL.md frontmatter not updated; got:\n{skill_md[:200]}"

    def test_un_archive_strips_suffix_back_to_original(self, web_client):
        """Admin un-archive (set_visibility('approved') from 'archived')
        strips the `__archived__\\d+$` suffix and restores the original
        name + clears archive metadata."""
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_naming import is_archived_name

        owner_id, owner_cookies = _create_user(web_client, "unarch@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="back")
        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        conn = get_system_db()
        repo = StoreEntitiesRepository(conn)
        assert is_archived_name(repo.get(eid)["name"])
        repo.set_visibility(eid, "approved")
        row = repo.get(eid)
        conn.close()
        assert row["name"] == "back"
        assert row["visibility_status"] == "approved"
        assert row["archived_at"] is None
        assert row["archived_by"] is None

    def test_un_archive_when_name_taken_appends_restored_suffix(self, web_client):
        """Owner archives `taken`, re-uploads `taken` (new entity), admin
        un-archives the original. Original entity gets
        `taken-restored-1` since the slot is occupied."""
        from src.repositories.store_entities import StoreEntitiesRepository

        owner_id, owner_cookies = _create_user(web_client, "conflict-arch@x.com")
        eid_v1 = self._upload_clean(web_client, owner_cookies, name="taken")
        web_client.delete(f"/api/store/entities/{eid_v1}", cookies=owner_cookies)
        # Re-upload takes the slot.
        self._upload_clean(web_client, owner_cookies, name="taken")

        conn = get_system_db()
        repo = StoreEntitiesRepository(conn)
        repo.set_visibility(eid_v1, "approved")
        row = repo.get(eid_v1)
        conn.close()
        assert row["name"] == "taken-restored-1", (
            f"un-archive into taken slot must append -restored-1; got {row['name']!r}"
        )

    def test_active_same_name_still_409(self, web_client):
        """Regression: when the prior entity is NOT archived, the
        same-name 409 still fires."""
        _, owner_cookies = _create_user(web_client, "still409@x.com")
        self._upload_clean(web_client, owner_cookies, name="active")
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip("active"), "application/zip")},
            data={"type": "skill"},
            cookies=owner_cookies,
        )
        assert c.status_code == 409, c.text
        assert c.json()["detail"]["code"] == "conflict_owner_name"

    def test_admin_queue_strips_archive_suffix_for_display(self, web_client):
        """Admin queue renders the original name (not the suffixed one)
        in the row's name cell so admins don't see ugly markers."""
        owner_id, owner_cookies = _create_user(web_client, "displaystrip@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="displaytest")
        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/admin/store/submissions?status=archived",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        body = r.text
        assert "displaytest" in body
        assert "__archived__" not in body, "admin queue must strip the archive-rename suffix for display"

    def test_owner_can_archive_approved_entity(self, web_client):
        """DELETE without ?hard=true on owner's approved entity = soft archive.
        Bundle stays on disk; existing installs preserved."""
        from src.repositories.store_entities import StoreEntitiesRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-1")

        # Pre-archive sanity.
        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get(eid)
        assert ent["visibility_status"] == "approved"
        conn.close()

        r = web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get(eid)
        assert ent is not None  # row preserved
        assert ent["visibility_status"] == "archived"
        assert ent["archived_at"] is not None
        assert ent["archived_by"] == "owner"
        # Bundle dir still on disk.
        from app.utils import get_store_dir

        assert (get_store_dir() / eid).exists()
        conn.close()

    def test_owner_hard_delete_refused(self, web_client):
        """Owner cannot pass ?hard=true — admin-only path."""
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-2")
        r = web_client.delete(f"/api/store/entities/{eid}?hard=true", cookies=owner_cookies)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "hard_delete_admin_only"

    def test_admin_can_hard_delete(self, web_client):
        from app.utils import get_store_dir
        from src.repositories.store_entities import StoreEntitiesRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-3")
        bundle_dir = get_store_dir() / eid
        assert bundle_dir.exists()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/store/entities/{eid}?hard=true", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get(eid) is None
        conn.close()
        assert not bundle_dir.exists()

    def test_archived_excluded_from_marketplace_listing(self, web_client):
        """Approved → archived: every browse listing hides it (even owner)."""
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-4")
        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        # Owner — own archived must NOT surface in the public-style listing.
        r = web_client.get("/api/marketplace/items?tab=flea", cookies=owner_cookies)
        assert r.status_code == 200
        ids = {it["id"] for it in r.json()["items"]}
        assert f"flea-{eid}" not in ids

    def test_install_refused_on_archived(self, web_client):
        """Archived entities can't be added to my stack."""
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-5")
        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        _, other_cookies = _create_user(web_client, "other@x.com")
        r = web_client.post(
            f"/api/store/entities/{eid}/install",
            cookies=other_cookies,
        )
        assert r.status_code == 409
        assert r.json()["detail"] == "entity_not_approved"

    def test_archived_still_serves_existing_installs(self, web_client):
        """Pre-existing user_store_installs keep getting the entity in
        list_for_user even after archive (drives marketplace.zip serve)."""
        from src.repositories.user_store_installs import UserStoreInstallsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="arch-6")

        # Other user installs while approved.
        other_id, other_cookies = _create_user(web_client, "other@x.com")
        web_client.post(f"/api/store/entities/{eid}/install", cookies=other_cookies)

        # Owner archives.
        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        # Other user's stack still has it.
        conn = get_system_db()
        installs = UserStoreInstallsRepository(conn).list_for_user(other_id)
        ids = {r["id"] for r in installs}
        assert eid in ids, "archived entity must still serve to existing installs"
        # And carries archived flag for the badge.
        row = next(r for r in installs if r["id"] == eid)
        assert row["visibility_status"] == "archived"
        conn.close()

    def test_owner_cannot_archive_quarantined(self, web_client):
        """Owner Delete on quarantined still refused (existing v32 policy)."""
        user_id, user_cookies = _create_user(web_client, "u@x.com")
        eid, _sub_id = _seed_quarantined_entity(user_id, "u@x.com", "q-arch")

        r = web_client.delete(f"/api/store/entities/{eid}", cookies=user_cookies)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "quarantined_owner_cannot_delete"

    def test_admin_can_archive_quarantined(self, web_client):
        """Admin can archive a quarantined entity (separate from override
        + hard-delete paths — admin keeps full control)."""
        from src.repositories.store_entities import StoreEntitiesRepository

        user_id, _ = _create_user(web_client, "u@x.com")
        eid, _sub_id = _seed_quarantined_entity(user_id, "u@x.com", "q-arch2")

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/store/entities/{eid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        ent = StoreEntitiesRepository(conn).get(eid)
        assert ent["visibility_status"] == "archived"
        conn.close()

    def test_owners_endpoint_filters_quarantined_for_non_admin(self, web_client):
        """A user with only quarantined uploads must NOT appear in the
        public /api/store/owners dropdown."""
        user_id, _ = _create_user(web_client, "spammer@x.com")
        _seed_quarantined_entity(user_id, "spammer@x.com", "only-bad")

        _, other_cookies = _create_user(web_client, "other@x.com")
        r = web_client.get("/api/store/owners", cookies=other_cookies)
        assert r.status_code == 200
        owner_ids = {o["user_id"] for o in r.json()}
        assert "spammer" not in owner_ids

    def test_categories_endpoint_filters_quarantined_for_non_owner(self, web_client):
        """`/api/marketplace/categories?tab=flea` aggregates per-category
        counts. The visibility predicate is duplicated inline in
        marketplace.py (drift risk against repo); this test locks the
        parity with marketplace items so a future change to the repo
        clause that misses the inline copy gets caught."""
        owner_id, owner_cookies = _create_user(web_client, "qcat-owner@x.com")
        _seed_quarantined_entity(owner_id, "qcat-owner@x.com", "qcat")

        _, snoop_cookies = _create_user(web_client, "qcat-snoop@x.com")
        r = web_client.get(
            "/api/marketplace/categories?tab=flea",
            cookies=snoop_cookies,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        total = sum(c.get("count", 0) for c in body.get("items", []))
        assert total == 0, f"non-owner saw quarantined entry counted in /categories: {body}"

        r = web_client.get(
            "/api/marketplace/categories?tab=flea",
            cookies=owner_cookies,
        )
        body = r.json()
        owner_total = sum(c.get("count", 0) for c in body.get("items", []))
        assert owner_total >= 1, f"owner should count own quarantined entry in /categories: {body}"


# ---------------------------------------------------------------------------
# v35 lifecycle marking on submissions (archived / deleted)
# ---------------------------------------------------------------------------


class TestSubmissionLifecycleMarking:
    def _upload_clean(self, web_client, cookies, name="lc"):
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
            data={"type": "skill"},
            cookies=cookies,
        )
        assert c.status_code == 201, c.text
        return c.json()["id"]

    def test_archive_surfaces_via_entity_visibility_join(self, web_client):
        """Verdict on submission stays immutable; archived chip surfaces the row
        because store_entities.visibility_status flipped to 'archived'.
        Locks in the JOIN-based architecture replacing the prior denormalization."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="lc-arch")
        conn = get_system_db()
        sub = StoreSubmissionsRepository(conn).latest_for_entity(eid)
        sid = sub["id"]
        assert sub["status"] == "approved"
        conn.close()

        web_client.delete(f"/api/store/entities/{eid}", cookies=owner_cookies)

        # Verdict UNCHANGED — that's the whole point: submission.status is the
        # forensic record of what was decided at review time, not lifecycle.
        conn = get_system_db()
        sub = StoreSubmissionsRepository(conn).get(sid)
        assert sub["status"] == "approved"
        conn.close()

        # But the JOIN-based archived chip surfaces it because the entity's
        # visibility_status flipped.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/api/admin/store/submissions?status=archived",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        names = {s["name"] for s in r.json()["items"]}
        assert "lc-arch" in names

    def test_archived_chip_surfaces_entity_archived_outside_delete_flow(self, web_client):
        """Regression for the user-reported bug: archived entity didn't show up
        in ?status=archived because the prior denormalized field never flipped.
        Pre-seed a submission with status='approved' and manually flip the
        linked entity to visibility_status='archived' (simulating any code path
        that bypasses the soft-delete API), then assert the archived chip
        surfaces it."""
        from src.repositories.store_entities import StoreEntitiesRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="lc-bypass-archive")

        # Bypass the API: flip visibility directly at the repo layer.
        conn = get_system_db()
        StoreEntitiesRepository(conn).set_visibility(eid, "archived")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/api/admin/store/submissions?status=archived",
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        names = {s["name"] for s in r.json()["items"]}
        assert "lc-bypass-archive" in names

        # And the default queue excludes it.
        r = web_client.get("/api/admin/store/submissions", cookies=admin_cookies)
        names = {s["name"] for s in r.json()["items"]}
        assert "lc-bypass-archive" not in names

    def test_hard_delete_marks_submissions_deleted(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="lc-del")
        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/store/entities/{eid}?hard=true", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        conn = get_system_db()
        sub = StoreSubmissionsRepository(conn).get(sub_id)
        assert sub["status"] == "deleted"
        # entity_id is preserved as a tombstone — the live entity row
        # is gone, but keeping the pointer lets the detail page
        # resolve the activity timeline by querying audit_log for
        # `store_entity:{entity_id}` even after the row is dropped.
        assert sub["entity_id"] == eid
        conn.close()

    def test_default_listing_excludes_archived_and_deleted(self, web_client):
        """Admin queue defaults to actionable rows. Archived + deleted
        only surface when the user clicks the dedicated chip."""
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid_arch = self._upload_clean(web_client, owner_cookies, name="lc-d-arch")
        self._upload_clean(web_client, owner_cookies, name="lc-d-keep")
        web_client.delete(f"/api/store/entities/{eid_arch}", cookies=owner_cookies)

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/api/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200
        names = {s["name"] for s in r.json()["items"]}
        assert "lc-d-keep" in names
        assert "lc-d-arch" not in names

        # Explicit chip surfaces it.
        r = web_client.get(
            "/api/admin/store/submissions?status=archived",
            cookies=admin_cookies,
        )
        names = {s["name"] for s in r.json()["items"]}
        assert names == {"lc-d-arch"}

    def test_deleted_chip_surfaces_hard_deleted(self, web_client):
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="lc-d-hard")
        _, admin_cookies = _create_admin(web_client)
        web_client.delete(f"/api/store/entities/{eid}?hard=true", cookies=admin_cookies)

        r = web_client.get(
            "/api/admin/store/submissions?status=deleted",
            cookies=admin_cookies,
        )
        names = {s["name"] for s in r.json()["items"]}
        assert "lc-d-hard" in names

    def test_deleted_submission_detail_renders_timeline(self, web_client):
        """Regression: hard-deleted submissions used to lose their activity
        timeline because mark_deleted_for_entity nulled entity_id, severing
        the audit_log linkage. Tombstone semantics: entity_id is preserved
        post-delete so `store_entity:{entity_id}` audits keep resolving."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="lc-d-timeline")

        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/store/entities/{eid}?hard=true", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        # Detail page must render and include at least one audit row
        # (creation events scoped to store_entity:{eid} would otherwise
        # be invisible after the entity_id link was nulled).
        r = web_client.get(
            f"/admin/store/submissions/{sub_id}",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        # Sanity: the deleted submission's body references the original
        # entity_id (the tombstone), proving the linkage survives.
        assert eid in r.text


# ---------------------------------------------------------------------------
# Coverage gap fills (post-pre-PR audit)
# ---------------------------------------------------------------------------


class TestFleaDetailSubmissionStatusField:
    """The quarantine banner's auto-refresh JS polls
    `/api/marketplace/flea/{id}/detail` and reloads when
    `submission_status` flips off the pending verdicts. Visibility
    alone is insufficient because `blocked_llm` keeps the entity at
    `visibility_status='pending'`. This class locks in the contract
    that the field is populated for owner/admin only."""

    def _upload_clean(self, web_client, cookies, name="dst"):
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
            data={"type": "skill"},
            cookies=cookies,
        )
        assert c.status_code == 201, c.text
        return c.json()["id"]

    def test_owner_sees_submission_status(self, web_client):
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="dst-own")
        r = web_client.get(
            f"/api/marketplace/flea/{eid}/detail",
            cookies=owner_cookies,
        )
        assert r.status_code == 200
        body = r.json()
        # Verdict landed by the time create returned 201 (clean upload skips
        # LLM since fixtures don't carry a real api key) — value is whatever
        # status the runner left; just assert the field is populated.
        assert body.get("submission_status") is not None

    def test_admin_sees_submission_status_for_any_entity(self, web_client):
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="dst-adm")
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/api/marketplace/flea/{eid}/detail",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        assert r.json().get("submission_status") is not None

    def test_other_user_does_not_see_submission_status(self, web_client):
        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="dst-other")
        # Non-owner non-admin can hit the endpoint when entity is approved
        # (404 otherwise per the visibility gate). Field must stay null.
        _, viewer_cookies = _create_user(web_client, "viewer@x.com")
        r = web_client.get(
            f"/api/marketplace/flea/{eid}/detail",
            cookies=viewer_cookies,
        )
        if r.status_code == 200:
            assert r.json().get("submission_status") is None
        # If the entity isn't approved (404 for non-owner non-admin),
        # the leak isn't reachable either way — also acceptable.


class TestDetailPageEntityLifecycleRow:
    """The submission detail page renders Status (verdict) and Entity
    lifecycle side by side so admins see the verdict-vs-lifecycle
    distinction at a glance. Locks in the row's presence so a future
    template refactor can't silently drop it."""

    def _upload_clean(self, web_client, cookies, name="elr"):
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
            data={"type": "skill"},
            cookies=cookies,
        )
        assert c.status_code == 201, c.text
        return c.json()["id"]

    def test_detail_renders_entity_lifecycle_row(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="elr-1")
        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        conn.close()
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/admin/store/submissions/{sub_id}",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        # Both labels must coexist on the page.
        assert "Status (verdict)" in r.text
        assert "Entity lifecycle" in r.text


class TestAuditLogResourcePrefix:
    """Locks in the contract that submission-event audits land at
    resources the activity-timeline query knows how to find. Two
    paths emit them:

      * `app/api/store.py:_audit` helper hardcodes `store_entity:`
        prefix — submission events written this way live at
        `store_entity:{sub_id}`. Timeline query covers it.
      * `src/store_guardrails/runner.py` uses
        `store_submission:{sub_id}` — the post-fix convention.
        Timeline query covers it.

    Either format must surface in the rendered detail page so admins
    can audit the lifecycle of any submission."""

    def _upload_clean(self, web_client, cookies, name="aud"):
        c = web_client.post(
            "/api/store/entities",
            files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
            data={"type": "skill"},
            cookies=cookies,
        )
        assert c.status_code == 201, c.text
        return c.json()["id"]

    def test_helper_emitted_audits_surface_in_timeline(self, web_client):
        """The `_audit` helper writes resource=`store_entity:{sub_id}`
        for submission events. Timeline query must include that
        pattern so `store.submission.accepted` (or `.approved`) rows
        are visible on the detail page."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="aud-helper")
        conn = get_system_db()
        sub_id = StoreSubmissionsRepository(conn).latest_for_entity(eid)["id"]
        rows = conn.execute(
            """SELECT resource, action FROM audit_log
                WHERE resource = ?
                  AND action LIKE 'store.submission.%'""",
            [f"store_entity:{sub_id}"],
        ).fetchall()
        conn.close()
        assert rows, (
            "expected at least one store.submission.* audit row at "
            "resource=store_entity:{sub_id} — the helper format the "
            "timeline query relies on"
        )

        # And the rendered timeline must include the action.
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            f"/admin/store/submissions/{sub_id}",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        # Either accepted (guardrails on) or approved (guardrails off);
        # both appear in rows returned by the timeline query when the
        # query covers the helper's `store_entity:` resource pattern.
        assert any(
            a in r.text
            for a in (
                "store.submission.accepted",
                "store.submission.approved",
            )
        )

    def test_runner_audit_uses_prefixed_resource(self, monkeypatch, web_client):
        """runner.py's audit calls must use `store_submission:{id}` —
        we drive that path by faking a config-loader failure inside
        run_llm_review so the runner emits a `review_error` audit
        synchronously."""
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails import runner as runner_mod

        _, owner_cookies = _create_user(web_client, "owner@x.com")
        eid = self._upload_clean(web_client, owner_cookies, name="aud-runner")
        conn = get_system_db()
        subs = StoreSubmissionsRepository(conn)
        sub_id = subs.latest_for_entity(eid)["id"]
        plugin_dir = Path(get_store_dir()) / eid / "plugin"
        # The upload leaves the row at 'approved' — a terminal status the
        # compare-and-swap refuses. A review error arriving at a settled row
        # is now audited as bg_verdict_skipped, not review_error, so drive
        # this from the state the review-error path actually runs in.
        subs.update_status(sub_id, status="pending_llm", allow_terminal_overwrite=True)
        conn.close()

        def boom() -> str:
            raise RuntimeError("missing api key for test")

        runner_mod.run_llm_review(
            submission_id=sub_id,
            plugin_dir=plugin_dir,
            conn_factory=get_system_db,
            api_key_loader=boom,
            model_loader=lambda: "claude-haiku-4-5-20251001",
        )

        conn = get_system_db()
        rows = conn.execute(
            """SELECT resource, action FROM audit_log
                WHERE resource = ?
                  AND action = 'store.submission.review_error'""",
            [f"store_submission:{sub_id}"],
        ).fetchall()
        conn.close()
        assert rows, (
            "runner.py must emit prefixed store_submission:{id} so the "
            "timeline query resolves it — bare-id format is legacy only"
        )


class TestListPageFilterDropdowns:
    """Custom design-system dropdown on the list page's Type / Per page
    filters (#1055). `#f-type` / `#f-limit` stay real `<select>`s in the DOM
    (the GET form submits their `.value` unchanged) with a `ds.dropdown()`
    custom button+menu alongside each. Visibility between the two is a CSS
    theme decision (paper-skin.css), not a template one.
    """

    def test_native_selects_still_render_for_form_submission(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200
        text = r.text
        assert '<select id="f-type" name="type" class="ds-dropdown-native">' in text
        assert '<select id="f-limit" name="limit" class="ds-dropdown-native">' in text

    def test_custom_dropdown_markup_present(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200
        text = r.text
        assert 'data-ds-dropdown-target="f-type"' in text
        assert 'data-ds-dropdown-target="f-limit"' in text
        assert 'id="f-type-dd-btn"' in text
        assert 'id="f-limit-dd-btn"' in text
        assert 'role="menu"' in text
        assert 'role="menuitemradio"' in text
        for value in ("", "skill", "agent", "plugin"):
            assert f'data-value="{value}"' in text
        for value in ("25", "50", "100", "200"):
            assert f'data-value="{value}"' in text

    def test_dropdown_reflects_active_filters(self, web_client):
        """When `?type=agent&limit=100` is bookmarked, both the native
        select and the custom dropdown's initial state must agree."""
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(
            "/admin/store/submissions?type=agent&limit=100",
            cookies=admin_cookies,
        )
        assert r.status_code == 200
        text = r.text
        assert '<option value="agent"  selected>Agent</option>' in text
        assert '<option value="100" selected>100</option>' in text

    def test_dropdown_js_module_is_loaded(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200
        assert "js/components/ds_dropdown.js" in r.text


def test_the_withdrawal_gate_reads_the_shared_status_list():
    """Devin Review on #1263: two copies of "review rejected it" would drift.

    `_entity_review_blocked` and `user_store_installs.list_for_user` both
    decide from `BLOCKING_SUBMISSION_STATUSES`; the withdrawal gate must not
    keep its own.
    """
    import inspect

    from app.api import store
    from src.repositories.store_submissions import BLOCKING_SUBMISSION_STATUSES

    # One function answers it now, and both the endpoint and the detail page
    # call it — see `entity_has_adverse_verdict`.
    assert "BLOCKING_SUBMISSION_STATUSES" in inspect.getsource(store.entity_has_adverse_verdict)
    assert "entity_has_adverse_verdict(" in inspect.getsource(store.delete_entity)
    assert "blocked_llm" in BLOCKING_SUBMISSION_STATUSES


class TestTheArchiveButtonAgreesWithTheEndpoint:
    """Devin Review on #1263: the API allowed the withdrawal, the page did not.

    The author only ever sees the button, so an endpoint that permits what the
    template hides is the same trap in a different place — and this change set
    exists to give the author an exit.
    """

    def test_the_owner_sees_archive_on_an_unjudged_upload(self, web_client):
        user_id, cookies = _create_user(web_client, "exit@x.com")
        entity_id, _ = _seed_quarantined_entity(user_id, "exit@x.com", "unjudged", status="review_error")

        page = web_client.get(f"/marketplace/flea/{entity_id}", cookies=cookies)
        assert page.status_code == 200, page.text[:200]
        assert 'id="owner-archive-btn"' in page.text, "the author has no visible way out"

    def test_a_flagged_upload_keeps_the_button_locked(self, web_client):
        user_id, cookies = _create_user(web_client, "flagged@x.com")
        entity_id, _ = _seed_quarantined_entity(user_id, "flagged@x.com", "flagged")

        page = web_client.get(f"/marketplace/flea/{entity_id}", cookies=cookies)
        assert page.status_code == 200
        assert 'id="owner-archive-btn"' not in page.text, "review objected; the button must stay locked"


# ---------------------------------------------------------------------------
# TCRD-276 — the queue can be triaged without opening each row
# ---------------------------------------------------------------------------


class TestAnAlreadyDeletedItemOffersNothing:
    """Found by a UX review of the running page, not by a test.

    A hard delete tombstones the submission and keeps its `entity_id` for the
    audit timeline, so the row still resolves — and
    `safe_to_remove_whole_item` answers True for a missing entity ("counts as
    safe", right for the purge reclaiming debris, wrong as a UI scope signal).
    The page therefore rendered "entity gone" beside a "Delete item + all
    installs" button whose confirm itemised versions, bundles and votes that
    no longer existed: this ticket's own defect inverted.
    """

    @staticmethod
    def _tombstone(conn, eid="tomb-detail", name="already-deleted"):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        StoreEntitiesRepository(conn).create(
            id=eid,
            owner_user_id="author",
            owner_username="author",
            type="skill",
            name=name,
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="hidden",
        )
        subs = StoreSubmissionsRepository(conn)
        sid = subs.create(
            submitter_id="author",
            submitter_email="author@x.com",
            type="skill",
            name=name,
            version="1.0.0",
            status="blocked_llm",
            entity_id=eid,
        )
        subs.mark_deleted_for_entity(eid)
        conn.execute("DELETE FROM store_entities WHERE id = ?", [eid])
        return sid

    def test_no_destructive_button_and_no_invented_reason(self, web_client):
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        sid = self._tombstone(conn)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get(f"/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "Delete this upload and its item" not in html
        assert "Delete item + all installs" not in html
        assert "Delete submission record" not in html
        assert "already deleted" in html, "the page must say why there is nothing to do"
        # The fallback reason is for an unreadable history. A deleted item is
        # not that, and claiming it pointed the admin at a page that 404s.
        assert "its history could not be read" not in html
        assert "people depend on this" not in html


class TestARejectedFirstUploadIsNotCalledInReview:
    """`pending_llm -> blocked_llm` leaves the entity at `visibility_status
    = 'pending'` (src/db.py's transition table), so a REJECTED first upload
    rendered "In review" — on the column added to stop this page misreporting
    state, and inconsistently with `blocked_inline`, which writes `hidden`
    and so read "Quarantined".
    """

    @staticmethod
    def _pending_entity(conn, eid, name, sub_status):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        StoreEntitiesRepository(conn).create(
            id=eid,
            owner_user_id="author",
            owner_username="author",
            type="skill",
            name=name,
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="pending",
        )
        return StoreSubmissionsRepository(conn).create(
            submitter_id="author",
            submitter_email="author@x.com",
            type="skill",
            name=name,
            version="1.0.0",
            status=sub_status,
            entity_id=eid,
        )

    def test_rejected_reads_rejected_and_in_flight_reads_in_review(self, web_client):
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        self._pending_entity(conn, "pend-rej", "rejected-first-upload", "blocked_llm")
        self._pending_entity(conn, "pend-live", "still-in-review", "pending_llm")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "Rejected, not published" in html, "a landed rejection must not read as still in flight"
        assert "In review" in html, "and a genuinely pending one must still say so"


class TestTheWhenColumnSurvivesTheGlobalHydrator:
    """datetime.js's hydrator binds on DOMContentLoaded and rewrites every
    `time[datetime]` it has not already stamped — it ran after this page's
    parse-time render and replaced the relative text with an absolute local
    datetime. `data-hydrated="1"` is the documented opt-out (chats.html).
    """

    def test_the_cell_opts_out_and_uses_the_canonical_formatter(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "when@x.com")
        conn = get_system_db()
        StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="when@x.com",
            type="skill",
            name="when-row",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert 'data-hydrated="1"' in html, "without the opt-out the global hydrator overwrites the relative text"
        assert "AgnesTime.formatRelative" in html or "formatRelative" in html, (
            "use the canonical formatter, which has a 7-day ceiling the hand-rolled copy lacked"
        )
        # datetime.js is `defer`-loaded, so `AgnesTime` does not exist when
        # this inline script parses. Relying on the 10s interval to catch up
        # meant the column never went relative at all, because the poll
        # reloads the page at 5s while anything is pending. Render on
        # DOMContentLoaded, when deferred scripts have run.
        assert "DOMContentLoaded" in html, "the first relative paint must not wait on the interval"


class TestDeleteIsAdminOnly:
    """The DELETE route's own permission path.

    The existing non-admin 403 tests in this file cover the LISTING and
    RESCAN routes; this route had none, and TCRD-276 made its body
    materially more complex (the `safe_to_remove_whole_item` bound and the
    409 branch). A refusal that only happens to hold because of a decorator
    nobody asserts is one refactor away from not holding.
    """

    def test_a_non_admin_cannot_delete_even_a_deletable_upload(self, web_client):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _, user_cookies = _create_user(web_client, "notadmin@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="perm-spam",
            owner_user_id="author",
            owner_username="author",
            type="skill",
            name="perm-spam",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="hidden",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id="author",
            submitter_email="author@x.com",
            type="skill",
            name="perm-spam",
            version="1.0.0",
            status="blocked_llm",
            entity_id="perm-spam",
        )
        conn.close()

        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=user_cookies)
        assert r.status_code == 403, r.text

        # And the refusal is real, not cosmetic: the row survives.
        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get("perm-spam") is not None
        assert StoreSubmissionsRepository(conn).get(sid)["status"] == "blocked_llm"
        conn.close()


class TestTheAuthorSurfaceSurvivesADelete:
    """The tombstone keeps its `entity_id` while the entity row goes, so any
    surface that joins the two has to tolerate a dangling pointer. The admin
    queue's Item state column did not at first (it rendered "Unknown"); this
    checks the author's own side does not regress either.
    """

    def test_the_authors_library_still_renders_after_their_item_is_purged(self, web_client):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        author_id, author_cookies = _create_user(web_client, "theauthor@x.com")
        conn = get_system_db()
        StoreEntitiesRepository(conn).create(
            id="auth-gone",
            owner_user_id=author_id,
            owner_username="theauthor",
            type="skill",
            name="Doomed Skill",
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status="hidden",
        )
        sid = StoreSubmissionsRepository(conn).create(
            submitter_id=author_id,
            submitter_email="theauthor@x.com",
            type="skill",
            name="Doomed Skill",
            version="1.0.0",
            status="blocked_llm",
            entity_id="auth-gone",
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete(f"/api/admin/store/submissions/{sid}", cookies=admin_cookies)
        assert r.status_code == 204, r.text

        # The author opens their Library. It must render, and must not show a
        # row for something that no longer exists.
        lib = web_client.get("/library", cookies=author_cookies)
        assert lib.status_code == 200, lib.text
        assert "Doomed Skill" not in lib.text, "a purged item must not leave a row in its author's Library"


class TestTheQueueSaysWhatARowIs:
    """A row the author made Private sat in the Pending chip pulsing
    "awaiting review" and would never be published, because the queue
    rendered the review verdict and nothing about the item.

    `list_for_admin` has always selected the item's live `visibility_status`
    through its LEFT JOIN; no column drew it.
    """

    @staticmethod
    def _seed(conn, *, eid, visibility, name):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        StoreEntitiesRepository(conn).create(
            id=eid,
            owner_user_id="author",
            owner_username="author",
            type="skill",
            name=name,
            description="x" * 30,
            category=None,
            version="1.0.0",
            file_size=10,
            visibility_status=visibility,
        )
        return StoreSubmissionsRepository(conn).create(
            submitter_id="author",
            submitter_email="author@x.com",
            type="skill",
            name=name,
            version="1.0.0",
            status="pending_llm",
            entity_id=eid,
        )

    def test_a_private_draft_is_distinguishable_from_a_candidate(self, web_client):
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        self._seed(conn, eid="q-priv", visibility="hidden", name="private-draft")
        self._seed(conn, eid="q-live", visibility="approved", name="published-thing")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "Private draft" in html, "a deliberately-private row must say so"
        assert "Published" in html, "and a published one must not look the same"
        assert "visibility_status: hidden" in html
        assert "visibility_status: approved" in html
        # "Everyone" answers a member's "who can see this?", not a reviewer's
        # "did we block this?" — it must not leak onto this column.
        assert ">Everyone<" not in html

    def test_a_quarantined_item_is_not_called_private(self, web_client):
        """`hidden` is written by the author choosing Private AND by guardrail
        quarantine, so `visibility_status` alone cannot label it — and on the
        review queue, of all pages, calling a quarantined item "Private"
        misreports the state the page exists to act on. Split on
        `entity_has_adverse_verdict`, the predicate the detail page uses.

        See #1177 / #1178 for the two bugs a visibility-only read caused.
        """
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        # Both items are `hidden`. One was rejected by review; one never was.
        self._seed(conn, eid="q-quar", visibility="hidden", name="quarantined-thing")
        StoreSubmissionsRepository(conn).create(
            submitter_id="author",
            submitter_email="author@x.com",
            type="skill",
            name="quarantined-thing",
            version="0.9.0",
            status="blocked_llm",
            entity_id="q-quar",
        )
        self._seed(conn, eid="q-draft", visibility="hidden", name="just-a-draft")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "Quarantined" in html, "a rejected item must not read as Private"
        assert "Private draft" in html, "and an unrejected one must not read as blocked"

    def test_a_row_with_no_item_says_so_rather_than_claiming_private(self, web_client):
        """A TTL-purged or pre-entity row has no item to describe."""
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, _ = _create_user(web_client, "orphan@x.com")
        conn = get_system_db()
        StoreSubmissionsRepository(conn).create(
            submitter_id=user_id,
            submitter_email="orphan@x.com",
            type="skill",
            name="orphan-row",
            version="1.0.0",
            status="blocked_inline",
            entity_id=None,
        )
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "no item" in r.text

    def test_a_tombstoned_row_says_the_item_is_gone(self, web_client):
        """A hard delete keeps the tombstone's `entity_id` on purpose, so the
        LEFT JOIN yields a NULL visibility — which is NOT "this row never had
        an item". Falling through to the label lookup rendered every row on
        the queue's own Deleted filter as "Unknown".

        Found by deleting one through the UI, not by a test — which is why
        this one exists.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        self._seed(conn, eid="q-tomb", visibility="hidden", name="deleted-thing")
        # Exactly what the delete leaves behind: entity gone, pointer kept.
        StoreSubmissionsRepository(conn).mark_deleted_for_entity("q-tomb")
        conn.execute("DELETE FROM store_entities WHERE id = 'q-tomb'")
        assert StoreEntitiesRepository(conn).get("q-tomb") is None
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions?status=deleted", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "Deleted" in r.text
        assert "Unknown" not in r.text, "a row whose item was removed must say so, not shrug"

    def test_the_when_column_carries_a_relative_age(self, web_client):
        """Absolute UTC alone made the admin compute a stuck row's age."""
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        self._seed(conn, eid="q-age", visibility="hidden", name="age-row")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        assert "data-rel-since=" in r.text, "no hook for the relative renderer"
        assert "renderRelative" in r.text

    def test_the_auto_refresh_is_bounded_and_says_when_it_stops(self, web_client):
        """It used to reload every 5s forever while anything was pending."""
        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        self._seed(conn, eid="q-poll", visibility="hidden", name="poll-row")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        html = r.text

        assert "GIVE_UP_AFTER" in html, "the refresh must have a ceiling"
        assert "sessionStorage" in html, "a full reload resets the script, so the attempt count has to persist"
        assert "Stopped auto-refreshing" in html, (
            "going quiet is its own defect — a settled queue and one that gave up watching must not look identical"
        )
        # The unbounded original, which must not come back.
        assert "setTimeout(() => window.location.reload(), 5000)" not in html
        # And it must not SELECT with `:has()` — an unsupported selector
        # throws out of querySelectorAll and would take the row click
        # handlers down with it. Asserted on the call, not the substring:
        # the code comment explaining this decision names `tr:has(...)` too.
        assert "querySelectorAll('tr:has" not in html
        assert 'querySelectorAll("tr:has' not in html


class TestGrantsCountAsDependents:
    """A ``store_entity`` grant lets every member of a group install the item
    with no install row existing yet, so an install count of zero does not
    prove nobody depends on it. Fifth condition of the bound (TCRD-276,
    surfaced in review)."""

    def test_delete_refused_when_a_group_is_granted_the_item(self, web_client):
        from src.db import SYSTEM_EVERYONE_GROUP
        from src.repositories import resource_grants_repo, user_groups_repo
        from src.repositories.store_entities import StoreEntitiesRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        (sid,) = TestAdminDelete._seed(conn, eid="ent-granted")
        conn.close()
        everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
        resource_grants_repo().create(everyone["id"], "store_entity", "ent-granted")

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete("/api/admin/store/submissions/" + sid, cookies=admin_cookies)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "item_has_dependents"
        assert "shared with a group" in r.json()["detail"]["hint"]

        conn = get_system_db()
        assert StoreEntitiesRepository(conn).get("ent-granted") is not None, "item removed"
        conn.close()

        # The page names the reason, in the same register as the other three.
        html = web_client.get("/admin/store/submissions/" + sid, cookies=admin_cookies).text
        assert "it is shared with 1 group, whose members can install it" in html
        assert "Delete this upload and its item" not in html


class TestRefreshIsBoundedWithoutStorage:
    """When sessionStorage throws, the attempt counter cannot survive a full
    reload, so a 5s reload would never reach its ceiling. The page must not
    schedule one at all in that case and must say so."""

    def test_no_storage_means_no_timer(self, web_client):
        _, admin_cookies = _create_admin(web_client)
        html = web_client.get("/admin/store/submissions", cookies=admin_cookies).text
        assert "storageOk = false" in html, "a storage failure must be recorded, not swallowed as n = 0"
        assert "storageOk && n < GIVE_UP_AFTER" in html, "the reload timer must be gated on working storage"
        assert "blocks session storage" in html, "the stopped notice must explain why it is not refreshing"


class TestLateVerdictAfterDelete:
    """An admin deletes a pending upload while its review is still running.
    The review's late write must not resurrect the row (TCRD-276, surfaced
    in review)."""

    def test_late_review_does_not_overwrite_the_tombstone(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        _create_user(web_client, "author@x.com")
        conn = get_system_db()
        (sid,) = TestAdminDelete._seed(conn, eid="ent-racing", status="pending_llm")
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.delete("/api/admin/store/submissions/" + sid, cookies=admin_cookies)
        assert r.status_code == 204, r.text

        # The reviewer finishes now, the way runner.run_llm_review writes.
        conn = get_system_db()
        subs = StoreSubmissionsRepository(conn)
        assert subs.update_status(sid, status="approved") is False
        assert subs.get(sid)["status"] == "deleted"
        conn.close()

        # Still where the admin will look for it.
        r = web_client.get("/api/admin/store/submissions?status=deleted", cookies=admin_cookies)
        assert r.status_code == 200
        assert sid in {row["id"] for row in r.json()["items"]}


class TestStatusColumnUsesAHumanLabel:
    """TCRD-347 item 14: the queue's Status column used to print the raw
    review-status enum (`pending_llm`, `blocked_inline`, `review_error`)
    instead of a human label like the rest of the page. The raw value must
    still be reachable (for debugging), just not as the primary text."""

    def test_pending_statuses_read_in_review(self, web_client):
        _create_user(web_client, "author@x.com")
        _seed_submissions(
            [
                ("author", "author@x.com", "skill", "thing-a", "1.0", "pending_llm"),
                ("author", "author@x.com", "skill", "thing-b", "1.0", "pending_inline"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        html = web_client.get("/admin/store/submissions", cookies=admin_cookies).text
        assert ">In review<" in html
        assert ">pending_llm<" not in html
        assert ">pending_inline<" not in html
        assert 'title="pending_llm"' in html
        assert 'title="pending_inline"' in html

    def test_blocked_statuses_read_blocked(self, web_client):
        _create_user(web_client, "author@x.com")
        _seed_submissions(
            [
                ("author", "author@x.com", "skill", "thing-c", "1.0", "blocked_inline"),
                ("author", "author@x.com", "skill", "thing-d", "1.0", "blocked_llm"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        html = web_client.get("/admin/store/submissions", cookies=admin_cookies).text
        assert ">Blocked<" in html
        assert ">blocked_inline<" not in html
        assert ">blocked_llm<" not in html

    def test_review_error_reads_review_error(self, web_client):
        _create_user(web_client, "author@x.com")
        _seed_submissions(
            [
                ("author", "author@x.com", "skill", "thing-e", "1.0", "review_error"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        html = web_client.get("/admin/store/submissions", cookies=admin_cookies).text
        assert ">Review error<" in html
        assert ">review_error<" not in html

    def test_unpublished_reads_unpublished(self, web_client):
        """Devin review on #2732: a draft held back from review
        (UNPUBLISHED_SUBMISSION_STATUS) fell through the map's default and
        printed the raw enum like every other unmapped status would."""
        _create_user(web_client, "author@x.com")
        _seed_submissions(
            [
                ("author", "author@x.com", "skill", "thing-f", "1.0", "unpublished"),
            ]
        )
        _, admin_cookies = _create_admin(web_client)

        html = web_client.get("/admin/store/submissions", cookies=admin_cookies).text
        assert ">Unpublished<" in html
        assert 'title="unpublished"' in html

    def test_every_valid_status_has_a_label(self):
        """Devin review (analysis) on #2732: the label map duplicates
        `VALID_STATUSES` and already drifted once (`unpublished` was
        missing). Pins the two in sync so a future status added to one and
        not the other fails here instead of shipping as a raw enum."""
        from app.web.router import _SUBMISSION_STATUS_LABEL
        from src.repositories.store_submissions import VALID_STATUSES

        missing = VALID_STATUSES - set(_SUBMISSION_STATUS_LABEL)
        assert not missing, f"VALID_STATUSES has no human label for: {sorted(missing)}"


class TestFleaPluginDetailNameGoesThroughStoreDisplayName:
    """TCRD-347 item 15: the plugin detail page's `<title>` and hero heading
    fell back to the raw ``plugin_name``/``entity.title`` with no
    `store_display_name` filter — unlike the admin queue's own name cell
    (`s.name | store_display_name`, admin_store_submissions.html:335). The
    archive-marker leak this filter guards against cannot be reproduced
    end-to-end today: `store_entities.title` is NOT NULL and real archiving
    (`StoreEntitiesRepository.archive`) only ever renames `name`, never
    `title` — so this is a source-level regression pin on the template
    itself, the same shape as `TestTheCorpusFilePreviewNoteNamesTheTotal`
    above for the same reason (the call site is worth pinning regardless of
    whether today's schema can currently produce a dirty value)."""

    def test_title_block_and_hero_both_apply_the_filter(self):
        from pathlib import Path

        template = (
            Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "marketplace_plugin_detail.html"
        ).read_text(encoding="utf-8")
        title_line = next(line for line in template.splitlines() if "{% block title %}" in line)
        assert "store_display_name" in title_line
        hero_idx = template.index("kind='plugin', name=")
        hero_line = template[hero_idx : hero_idx + 200].splitlines()[0]
        assert "store_display_name" in hero_line


class TestOverrideTooltipPointsAtWhereTheButtonActuallyLives:
    """TCRD-347 item 16: the quarantine-adjacent Archive tooltip on the
    plugin detail page told the admin to use "Override (in quarantine
    banner)" — but the Override + publish button only exists on
    /admin/store/submissions/{id}, not on this page's quarantine banner
    (_quarantine_banner.html)."""

    def test_tooltip_no_longer_points_at_a_banner_button_that_does_not_exist(self):
        from pathlib import Path

        template = (
            Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "marketplace_plugin_detail.html"
        ).read_text(encoding="utf-8")
        assert "Override (in quarantine banner)" not in template
        assert "admin review queue" in template


class TestStoreSubmissionsResponseModelMatchesTodaysPayload:
    def test_full_row_validates_against_the_typed_response_model(self, web_client):
        from app.api.admin import StoreSubmissionsListResponse
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository

        u1, _ = _create_user(web_client, "carol@x.com")
        conn = get_system_db()
        entities = StoreEntitiesRepository(conn)
        entity = entities.create(
            id="ent-full-1",
            owner_user_id=u1,
            owner_username="carol",
            type="skill",
            name="full-thing",
            description="d",
            category=None,
            version="deadbeef",
            file_size=123,
            visibility_status="pending",
        )
        subs = StoreSubmissionsRepository(conn)
        sub_id = subs.create(
            submitter_id=u1,
            submitter_email="carol@x.com",
            type="skill",
            name="full-thing",
            version="deadbeef",
            status="blocked_llm",
            entity_id=entity["id"],
            inline_checks={"manifest_ok": True},
            llm_findings={"verdict": "blocked", "reason": "spam"},
            file_size=123,
            bundle_sha256="abc123",
        )
        entities.update_history_submission_id(entity["id"], 1, sub_id)
        conn.close()

        _, admin_cookies = _create_admin(web_client)
        r = web_client.get("/api/admin/store/submissions", cookies=admin_cookies)
        assert r.status_code == 200, r.text
        body = r.json()

        parsed = StoreSubmissionsListResponse.model_validate(body)
        item = next(i for i in parsed.items if i.id == sub_id)
        assert item.inline_checks == {"manifest_ok": True}
        assert item.llm_findings == {"verdict": "blocked", "reason": "spam"}
        assert item.file_size == 123
        assert item.bundle_sha256 == "abc123"
        assert item.submitter_email == "carol@x.com"
        assert item.entity_visibility_status == "pending"
        assert item.version_no == 1


class TestSubmissionActionsForCli:
    def test_non_admin_cannot_override_or_retry(self, web_client):
        from src.repositories.store_submissions import StoreSubmissionsRepository

        user_id, cookies = _create_user(web_client, "victim@x.com")
        _, sid = _seed_quarantined_entity(user_id, "victim@x.com", "guarded")
        override = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": "I would like this published"},
            cookies=cookies,
        )
        retry = web_client.post(f"/api/admin/store/submissions/{sid}/retry", cookies=cookies)
        listing = web_client.get("/api/admin/store/submissions", cookies=cookies)
        assert (override.status_code, retry.status_code, listing.status_code) == (403, 403, 403)
        conn = get_system_db()
        assert StoreSubmissionsRepository(conn).get(sid)["status"] == "blocked_llm"
        conn.close()

    def test_override_audit_row_is_attributed_to_the_admin_with_the_exact_reason(self, web_client):
        from src.repositories.audit import AuditRepository

        user_id, _ = _create_user(web_client, "owner-aud@x.com")
        _, sid = _seed_quarantined_entity(user_id, "owner-aud@x.com", "audited")
        admin_id, admin_cookies = _create_admin(web_client)
        reason = "false positive: constants are public"
        r = web_client.post(
            f"/api/admin/store/submissions/{sid}/override",
            json={"reason": reason},
            cookies=admin_cookies,
        )
        assert r.status_code == 200, r.text
        conn = get_system_db()
        rows, _cursor = AuditRepository(conn).query(
            user_id=admin_id,
            action="store.submission.overridden",
            limit=10,
        )
        conn.close()
        assert len(rows) == 1
        params = rows[0].get("params") or {}
        if isinstance(params, str):
            params = json.loads(params)
        assert params["reason"] == reason
        assert rows[0]["resource"] == f"store_submission:{sid}"

    def test_retry_while_a_review_is_in_flight_is_409_review_in_flight(self, web_client, monkeypatch):
        user_id, _ = _create_user(web_client, "owner-fly@x.com")
        _, sid = _seed_quarantined_entity(user_id, "owner-fly@x.com", "inflight")
        monkeypatch.setattr("app.api.admin.review_marker.mark_scheduled", lambda submission_id: None)
        _, admin_cookies = _create_admin(web_client)
        r = web_client.post(f"/api/admin/store/submissions/{sid}/retry", cookies=admin_cookies)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "review_in_flight"
