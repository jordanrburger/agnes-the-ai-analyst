"""`POST /api/admin/design-systems/import-examples` — the admin one-shot that
seeds an instance with the starter design systems shipped in
``docs/examples/design-systems/``.

DuckDB side: the design-system tables are Postgres-only (A3 ratchet), so all
this backend can assert is the gate (non-admin refused) and the fail-clean
contract (an admin gets the typed ``501``, never an unhandled 500). The real
import — idempotency, the bundle version that lands, the audit rows — runs
against real Postgres in ``tests/db_pg/test_design_systems_import_examples_pg.py``.
"""

from __future__ import annotations

import json

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")


def test_example_bundles_are_shipped_and_well_formed():
    """The endpoint's payload IS these files — a malformed one would only be
    found at import time on a customer instance otherwise."""
    from app.api.design_systems import EXAMPLE_DESIGN_SYSTEMS_DIR, load_example_design_systems

    assert EXAMPLE_DESIGN_SYSTEMS_DIR.is_dir(), EXAMPLE_DESIGN_SYSTEMS_DIR
    examples = load_example_design_systems()
    assert len(examples) == 10, [e["slug"] for e in examples]
    slugs = [e["slug"] for e in examples]
    assert len(set(slugs)) == len(slugs), "two example files claim the same slug"
    for example in examples:
        assert example["name"] and isinstance(example["bundle"], dict)
        # Every one must survive the same validator the REST upload path runs,
        # or "import the starter systems" would 422 halfway through.
        from app.instance_config import artifacts_limits
        from src.artifacts.designs import DesignLimits, validate_bundle

        validate_bundle(example["bundle"], limits=DesignLimits.from_config(artifacts_limits()["design_systems"]))


def test_import_examples_requires_admin(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/design-systems/import-examples", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 403, r.text


def test_import_examples_is_typed_501_on_duckdb_backend(seeded_app):
    """PG-only feature, DuckDB-backed instance: a typed 501, never a 500."""
    r = seeded_app["client"].post("/api/admin/design-systems/import-examples", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_list_examples_requires_admin(seeded_app):
    r = seeded_app["client"].get("/api/admin/design-systems/examples", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 403, r.text


def test_list_examples_works_on_duckdb_backend(seeded_app):
    from app.api.design_systems import load_example_design_systems

    r = seeded_app["client"].get("/api/admin/design-systems/examples", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert {e["slug"] for e in body["data"]} == {e["slug"] for e in load_example_design_systems()}
    assert all(set(e) == {"slug", "name", "description"} for e in body["data"])


def test_list_examples_is_503_when_the_image_ships_none(seeded_app, monkeypatch):
    import app.api.design_systems as ds_api

    monkeypatch.setattr(ds_api, "load_example_design_systems", list)
    r = seeded_app["client"].get("/api/admin/design-systems/examples", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["error"] == "examples_unavailable"


def test_example_files_carry_no_customer_specific_hostnames():
    """Vendor-agnostic public repo: an example bundle must not pin a private
    deployment's host into every instance that imports it. Fonts are the only
    external hosts a bundle may name, and the validator already restricts
    those to the configured allowlist — this guards the free-text halves
    (component HTML/CSS, guidance) that nothing else looks at."""
    from app.api.design_systems import load_example_design_systems

    for example in load_example_design_systems():
        blob = json.dumps(example["bundle"])
        for token in (".internal/", "://localhost", "://127.0.0.1", "://10.", "://192.168."):
            assert token not in blob, f"{example['slug']} bundle contains {token!r}"


def test_both_dockerignore_files_ship_the_example_bundles():
    """The image reads these files at runtime, so an ignore rule that keeps
    them out of the build context turns the Import button into a 503 that no
    unit test would catch.

    There are TWO ignore lists — the root one for the production image and
    `tests/e2e/Dockerfile.e2e.dockerignore`, which BuildKit uses INSTEAD of
    the root list for the E2E image — and the second is a hand-maintained
    copy of the first. They drifted the moment this exception was added to
    only one of them; this is the guard for the next time.
    """
    from pathlib import Path

    root = Path(".dockerignore").read_text(encoding="utf-8").splitlines()
    e2e = Path("tests/e2e/Dockerfile.e2e.dockerignore").read_text(encoding="utf-8").splitlines()
    for name, lines in (("root", root), ("e2e", e2e)):
        assert "docs/" in lines, f"{name} .dockerignore no longer excludes docs/ — this guard is stale"
        assert "!docs/examples/design-systems" in lines, (
            f"{name} .dockerignore drops the starter design-system bundles from the build context"
        )
        assert lines.index("!docs/examples/design-systems") > lines.index("docs/"), (
            f"{name} .dockerignore: the exception must come AFTER `docs/`, or the later rule wins"
        )
