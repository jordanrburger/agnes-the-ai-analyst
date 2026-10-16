"""Role parity between a forced ``spa:true`` route and its ``/_legacy`` twin.

Structural and pixel parity (``structure.spec.ts``, ``parity.spec.ts``) both
render as an authenticated admin. Neither exercises what a role actually gets
back — an anonymous 401, a non-admin 403, an admin's real 302 when a switch
is off — for the SPA shell handler versus the Jinja handler it mirrors. This
suite forces EVERY registered SPA route to ``spa: True`` (most are
``spa: False`` on ``main`` today; forcing means the check runs ahead of the
next flip, not only on the one route already live) and asserts the status
code — and, for a redirect, the ``Location`` — comes back identical for both
twins, across every legacy role plus anonymous.

The forced router lives on a dedicated ``create_app()`` for this module only:
mutating the session-shared app (``tests.conftest._shared_seeded_app``) would
change the route table every other test file's assertions were written
against.
"""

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
    """One dedicated app for the whole module, not per test — every
    ``create_app()`` call re-runs ~90 ``include_router`` calls, and every test
    below wants the exact same forced route table anyway."""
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
    """The route's path with its one parameter, if any, substituted for a
    freshly created entity's id — dead code today (no parameterized route is
    registered yet) but required by every future one."""
    if route.entity == "session_transcript":
        return _mk_session_transcript(route.path)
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
    if route.entity == "user":
        return route.path.replace(match.group(0), "analyst1")
    if route.entity == "recipe_by_slug":
        return route.path.replace(match.group(0), _mk_recipe())
    if route.entity == "data_app":
        return route.path.replace(match.group(0), _mk_data_app())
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
    """Undo what visiting the MIRROR itself adds to a redirect: an unauthenticated
    hit on `/_legacy/foo` comes back with `next=%2F_legacy%2Ffoo`, a query value
    that embeds the prefix rather than leading with it, so a literal
    ``str.startswith`` strip (fine for the response's own path) misses it. Decode
    first, then drop every occurrence of the prefix substring — safe because nothing
    else this suite's routes redirect to legitimately contains ``/_legacy``."""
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


@pytest.mark.parametrize("role", _ROLES)
def test_first_time_setup_serves_both_twins_on_an_empty_instance(_forced_spa_app, role, monkeypatch):
    """The seeded app has users, so the parametrized parity test sees `/login` from both twins;
    this one makes the user count 0 and checks both twins serve the wizard to every role."""
    from src.repositories.users import UserRepository
    from src.repositories.users_pg import UsersPgRepository

    for repo in (UserRepository, UsersPgRepository):
        monkeypatch.setattr(repo, "count_all", lambda self: 0)
    client = _forced_spa_app["client"]
    headers = _headers(_forced_spa_app, role)

    spa_resp = client.get(_FIRST_TIME_SETUP.path, headers=headers, follow_redirects=False)
    legacy_resp = client.get(f"{LEGACY_MIRROR_PREFIX}{_FIRST_TIME_SETUP.path}", headers=headers, follow_redirects=False)

    assert spa_resp.status_code == 200, spa_resp.headers.get("location")
    assert 'id="agnes-spa"' in spa_resp.text
    assert legacy_resp.status_code == 200, legacy_resp.headers.get("location")
