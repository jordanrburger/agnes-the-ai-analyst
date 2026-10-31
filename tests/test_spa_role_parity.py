from __future__ import annotations

import dataclasses
import re
import uuid
from urllib.parse import unquote

import pytest

from app.web.legacy_mirror import LEGACY_MIRROR_PREFIX
from app.web.spa import build_spa_router, load_spa_routes
from tests.conftest import _seed_users_and_mint_tokens
from tests.test_admin_mcp_tool_grants_page import mk_mcp_tool
from tests.test_web_admin_package_detail import _mk_pkg
from tests.test_web_semantic_layer_browse import _seed_model

_PARAM_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

_ROUTES = load_spa_routes()
_ROLES = ("admin", "km_admin", "analyst", "viewer", "anonymous")
_KNOWN_DIVERGENCES: dict[tuple[str, str], str] = {}


@pytest.fixture(scope="module")
def _forced_spa_app(tmp_path_factory):
    import app.main as main_module

    data_dir = tmp_path_factory.mktemp("spa_role_parity")
    (data_dir / "extracts").mkdir()
    (data_dir / "analytics").mkdir()
    (data_dir / "state").mkdir()

    mp = pytest.MonkeyPatch()
    mp.setenv("DATA_DIR", str(data_dir))
    mp.setenv("SESSION_DATA_DIR", str(data_dir / "user_sessions"))
    mp.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    forced_routes = [dataclasses.replace(route, spa=True) for route in _ROUTES]
    mp.setattr(main_module, "spa_router", build_spa_router(forced_routes))

    app = main_module.create_app()
    seeded = _seed_users_and_mint_tokens(app)

    yield seeded

    mp.undo()


def _headers(seeded: dict, role: str) -> dict:
    if role == "anonymous":
        return {}
    return {"Authorization": f"Bearer {seeded[f'{role}_token']}"}


def _concrete_path(route) -> str:
    if route.entity == "session_transcript":
        return _mk_session_transcript(route.path)
    if route.entity == "store_entity_inner":
        return route.path.replace("{entity_id}", _mk_store_entity()).replace("{skill_name}", "probe").replace(
            "{agent_name}", "probe"
        )
    if route.entity == "curated_plugin":
        return (
            route.path.replace("{marketplace_id}/{plugin_name}", _mk_curated_plugin())
            .replace("{skill_name}", "probe")
            .replace("{agent_name}", "probe")
        )
    if route.entity == "collection_file":
        slug, file_id = _mk_collection_file()
        return route.path.replace("{slug}", slug).replace("{file_id}", file_id)
    match = _PARAM_RE.search(route.path)
    if match is None:
        return route.path
    if route.entity == "data_package":
        return route.path.replace(match.group(0), _mk_pkg())
    if route.entity == "mcp_tool":
        return route.path.replace(match.group(0), mk_mcp_tool())
    if route.entity in ("mcp_source", "admin_mcp_source"):
        return route.path.replace(match.group(0), _mk_mcp_source())
    if route.entity == "semantic_model":
        slug = _seed_model()["slug"]
        return route.path.replace(match.group(0), slug).removesuffix("$") + "dataset:orders"
    if route.entity == "store_submission":
        return route.path.replace(match.group(0), _mk_store_submission())
    if route.entity == "store_entity":
        return route.path.replace(match.group(0), _mk_store_entity())
    if route.entity == "user":
        return route.path.replace(match.group(0), "analyst1")
    if route.entity in ("artifact", "artifact_ask"):
        return route.path.replace(match.group(0), "missing-artifact")
    if route.entity == "studio_domain":
        return route.path.replace(match.group(0), "skill")
    if route.entity == "recipe_by_slug":
        return route.path.replace(match.group(0), _mk_recipe())
    if route.entity == "data_app":
        return route.path.replace(match.group(0), _mk_data_app())
    if route.entity == "collection_by_slug":
        return route.path.replace(match.group(0), _mk_collection())
    if route.entity == "memory_domain_by_slug":
        return route.path.replace(match.group(0), _mk_memory_domain())
    pytest.fail(f"no seed factory for {route.entity!r} — add one")


def _mk_store_submission() -> str:
    from src.repositories import store_submissions_repo

    return store_submissions_repo().create(
        submitter_id="analyst1",
        submitter_email="analyst@test.com",
        type="skill",
        name=f"parity-{uuid.uuid4().hex[:8]}",
        version="v1",
        status="pending_inline",
    )


def _mk_store_entity() -> str:
    from src.repositories import store_entities_repo

    entity_id = uuid.uuid4().hex
    store_entities_repo().create(
        id=entity_id,
        owner_user_id="analyst1",
        owner_username="analyst",
        type="plugin",
        name=f"parity-{entity_id[:8]}",
        description="probe",
        category=None,
        version="v1",
        visibility_status="approved",
    )
    return entity_id


def _mk_curated_plugin() -> str:
    from src.repositories import marketplace_plugins_repo, marketplace_registry_repo

    marketplace_id = f"parity-{uuid.uuid4().hex[:8]}"
    marketplace_registry_repo().register(
        id=marketplace_id, name=marketplace_id, url=f"https://example.test/{marketplace_id}.git"
    )
    marketplace_plugins_repo().replace_for_marketplace(
        marketplace_id, [{"name": "probe", "version": "1.0", "description": "probe"}]
    )
    return f"{marketplace_id}/probe"


def _mk_session_transcript(path: str) -> str:
    from app.api.admin_user_sessions import _session_data_dir

    name = f"parity-{uuid.uuid4().hex[:8]}.jsonl"
    user_dir = _session_data_dir() / "analyst1"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / name).write_text('{"type":"user","message":{"role":"user","content":"hi"}}\n')
    return path.replace("{username}", "analyst1").replace("{session_file}", name)


def _mk_recipe() -> str:
    from src.repositories import recipes_repo

    slug = f"parity-{uuid.uuid4().hex[:8]}"
    recipes_repo().create(
        slug=slug,
        title="Parity recipe",
        description="probe",
        icon=None,
        color=None,
        sql_template=None,
        related_table_ids=None,
        created_by="admin1",
    )
    return slug


def _mk_data_app() -> str:
    from src.repositories import data_apps_repo

    slug = f"parity-{uuid.uuid4().hex[:8]}"
    data_apps_repo().create(slug=slug, name="Parity app", owner_user_id="admin1")
    return slug


def _mk_collection() -> str:
    from src.repositories import file_corpora_repo

    slug = f"parity-{uuid.uuid4().hex[:8]}"
    file_corpora_repo().create(name="Parity collection", slug=slug, description=None, created_by="analyst1")
    return slug


def _mk_collection_file() -> tuple[str, str]:
    from src.repositories import corpus_files_repo, file_corpora_repo

    slug = f"parity-{uuid.uuid4().hex[:8]}"
    corpus_id = file_corpora_repo().create(name="Parity collection", slug=slug, description=None, created_by="analyst1")
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="plan.pdf",
        sha256=f"sha_{slug}",
        file_type="pdf",
        size_bytes=1,
        storage_path=None,
    )
    return slug, file_id


def _mk_memory_domain() -> str:
    from src.repositories import memory_domains_repo

    slug = f"parity-{uuid.uuid4().hex[:8]}"
    memory_domains_repo().create(
        name="Parity domain", slug=slug, description=None, icon=None, color=None, created_by="admin1"
    )
    return slug


def _mk_mcp_source() -> str:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import mcp_sources_repo, tool_registry_repo, user_groups_repo

    source_id = f"src_{uuid.uuid4().hex[:8]}"
    mcp_sources_repo().upsert(
        id=source_id, name=source_id, transport="http", url="https://parity.example/mcp", scope="shared"
    )
    tool_id = f"{source_id}.list_items"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="list_items",
        exposed_name="parity_list_items",
        mode="passthrough",
    )
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    tool_registry_repo().add_grant(tool_id, everyone["id"])
    return source_id


@pytest.mark.parametrize("role", _ROLES)
@pytest.mark.parametrize("route", [r for r in _ROUTES if r.legacy], ids=lambda r: r.path)
def test_status_and_redirect_parity(_forced_spa_app, route, role, request):
    if (route.path, role) in _KNOWN_DIVERGENCES:
        request.applymarker(pytest.mark.xfail(strict=True, reason=_KNOWN_DIVERGENCES[(route.path, role)]))
    seeded = _forced_spa_app
    client = seeded["client"]
    headers = _headers(seeded, role)
    path = _concrete_path(route)

    spa_resp = client.get(path, headers=headers, follow_redirects=False)
    legacy_resp = client.get(f"{LEGACY_MIRROR_PREFIX}{path}", headers=headers, follow_redirects=False)

    assert spa_resp.status_code == legacy_resp.status_code, (
        f"{path} ({role}): spa={spa_resp.status_code} legacy={legacy_resp.status_code}"
    )

    if 300 <= spa_resp.status_code < 400:
        spa_location = _normalize_location(spa_resp.headers.get("location", ""))
        legacy_location = _normalize_location(legacy_resp.headers.get("location", ""))
        assert spa_location == legacy_location, (
            f"{path} ({role}): spa Location={spa_location!r} legacy Location={legacy_location!r}"
        )


def _normalize_location(location: str) -> str:
    return unquote(location).replace(LEGACY_MIRROR_PREFIX, "")


_STORE_EXAMPLES = next(r for r in _ROUTES if r.path == "/store/examples")


@pytest.mark.parametrize("role", _ROLES)
def test_store_examples_serves_the_shell_to_every_signed_in_role(_forced_spa_app, role):
    client = _forced_spa_app["client"]
    resp = client.get(_STORE_EXAMPLES.path, headers=_headers(_forced_spa_app, role), follow_redirects=False)
    if role == "anonymous":
        assert resp.status_code == 302, resp.status_code
        assert _normalize_location(resp.headers["location"]).startswith("/login"), resp.headers["location"]
        return
    assert resp.status_code == 200, resp.text
    assert 'id="agnes-spa"' in resp.text
    assert (
        client.get(f"{LEGACY_MIRROR_PREFIX}{_STORE_EXAMPLES.path}", headers=_headers(_forced_spa_app, role)).status_code
        == 404
    )


_FIRST_TIME_SETUP = next(r for r in _ROUTES if r.path == "/first-time-setup")


@pytest.mark.parametrize("scheduler_user", [False, True], ids=["empty", "scheduler-only"])
def test_first_time_setup_serves_the_wizard_on_an_empty_instance(
    _forced_spa_app, scheduler_user, tmp_path, monkeypatch
):
    from app.auth.scheduler_token import ensure_scheduler_user
    from src.db import close_system_db

    for sub in ("state", "analytics", "extracts"):
        (tmp_path / sub).mkdir()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    close_system_db()
    try:
        if scheduler_user:
            ensure_scheduler_user()
        client = _forced_spa_app["client"]
        spa_resp = client.get(_FIRST_TIME_SETUP.path, follow_redirects=False)
    finally:
        close_system_db()

    assert spa_resp.status_code == 200, spa_resp.headers.get("location")
    assert 'id="agnes-spa"' in spa_resp.text
