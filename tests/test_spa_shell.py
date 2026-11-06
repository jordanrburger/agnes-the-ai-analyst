"""app/web/spa.py — route list, asset tags, bootstrap, shell rendering."""

from __future__ import annotations

import dataclasses
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

from app.artifacts.edit_entry import EDIT_PROMPT_TEMPLATE
from app.branding import DEFAULT_BRAND_PATH, _load_cached, brand_spa_tokens_css
from app.web import spa
from app.web.spa import (
    ENTITIES,
    EntityLookup,
    SpaRoute,
    anchor_literal_routes,
    anchor_param_routes,
    build_spa_router,
    load_spa_routes,
    parse_spa_routes,
)


def _brand(path: Path) -> SimpleNamespace:
    """A stand-in carrying the one field `is_operator_brand` reads."""
    return SimpleNamespace(path=path)


# Captured before any fixture stubs it out, so a test can put the real one back.
REAL_READ_MANIFEST = spa.read_manifest

ADMIN_USER = {"id": 7, "email": "admin@example.com", "name": "Ada", "is_admin": True}
PLAIN_USER = {"id": 8, "email": "user@example.com", "name": None, "is_admin": False}

ROUTES = (
    spa.SpaRoute(path="/admin/widgets", spa=True, title="Widgets", stylesheets=("css/icon_btn.css",)),
    spa.SpaRoute(path="/admin/gated", spa=True, title="Gated", guard="always_off"),
    spa.SpaRoute(path="/me", spa=True, title="Me", chrome="app", admin=False),
    spa.SpaRoute(path="/admin/still-jinja", spa=False, title="Jinja"),
    spa.SpaRoute(path="/admin/things/{thing_id}", spa=True, title="Thing", entity="always_exists"),
    spa.SpaRoute(path="/admin/other-things/{thing_id}", spa=True, title="Other thing", entity="never_exists"),
)


# ---------------------------------------------------------------- pure functions


def test_load_spa_routes_missing_file_is_empty(tmp_path: Path) -> None:
    assert spa.load_spa_routes(tmp_path / "nope") == []


def test_load_spa_routes_parses_and_defaults(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [{"path": "/x", "spa": True}]}))
    (route,) = spa.parse_spa_routes(json.loads(p.read_text()))
    assert route == spa.SpaRoute(path="/x", spa=True)


@pytest.mark.parametrize(
    "entry, needle",
    [
        ({"path": "x", "spa": True}, "must start with"),
        ({"path": "/x", "spa": True, "chrome": "sidebar"}, "unknown chrome"),
        ({"path": "/x", "spa": True, "guard": "nope"}, "unknown guard"),
        ({"spa": True}, "missing 'path'"),
        ("/x", "must be an object"),
        ({"path": "/x", "spa": "yes"}, "spa must be bool"),
        ({"path": "/x", "spa": 1}, "spa must be bool"),
        ({"path": "/x", "spa": True, "admin": "no"}, "admin must be bool"),
        ({"path": "/x", "spa": True, "title": 7}, "title must be str"),
        ({"path": "/x", "spa": True, "guard": 7}, "guard must be str or null"),
        ({"path": "/x", "spa": True, "stylesheets": "a.css"}, "stylesheets must be list"),
        ({"path": "/x", "spa": True, "stylesheets": [7]}, "stylesheets must be a list of str"),
        ({"path": "/x", "spa": True, "section_tabs": "yes"}, "section_tabs must be bool"),
        ({"path": "/x", "spa": True, "detail_back": 1}, "detail_back must be str or null"),
        ({"path": "/x", "spa": True, "stylesheet": "a.css"}, r"unknown field\(s\) \['stylesheet'\]"),
        ({"path": "/x", "spa": True, "sheet": "yes"}, "sheet must be bool"),
        ({"path": "/x", "spa": True, "full_width": "yes"}, "full_width must be bool"),
        ({"path": "/x", "spa": True, "access": 7}, "access must be str or null"),
        ({"path": "/x", "spa": True, "access": "nope"}, "unknown access"),
    ],
)
def test_load_spa_routes_rejects_bad_entries(tmp_path: Path, entry: object, needle: str) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [entry]}))
    with pytest.raises(ValueError, match=needle):
        spa.parse_spa_routes(json.loads(p.read_text()))


@pytest.mark.parametrize(
    "entry, sheet",
    [
        ({"path": "/x", "spa": True, "chrome": "app", "admin": False}, True),
        ({"path": "/x", "spa": True, "chrome": "app", "admin": False, "sheet": False}, False),
        ({"path": "/x", "spa": True}, False),
        ({"path": "/x", "spa": True, "sheet": True}, True),
    ],
)
def test_app_chrome_pages_sit_on_the_white_sheet_by_default(entry: dict, sheet: bool) -> None:
    (route,) = spa.parse_spa_routes({"routes": [entry]})
    assert route.sheet is sheet


def test_access_names_a_registered_check(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [{"path": "/w", "spa": True, "access": "wallet", "admin": False}]}))
    assert spa.parse_spa_routes(json.loads(p.read_text()))[0].access == "wallet"


@pytest.mark.parametrize("allowed, status", [(True, 200), (False, 403)])
def test_access_check_decides_who_gets_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, allowed: bool, status: int
) -> None:
    seen: list[object] = []

    def check(user: dict) -> bool:
        seen.append(user)
        return allowed

    monkeypatch.setitem(spa.ACCESS, "probe", check)
    route = spa.SpaRoute(path="/probe", spa=True, title="Probe", chrome="app", admin=False, access="probe")
    r = _shell_client(tmp_path, monkeypatch, [route]).get("/probe")
    assert r.status_code == status
    assert seen and all(user == PLAIN_USER for user in seen)
    if not allowed:
        assert "APP|" not in r.text


def test_switch_guard_runs_before_the_access_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(spa.ACCESS, "probe", lambda user: pytest.fail("access checked behind a closed guard"))
    route = spa.SpaRoute(path="/probe", spa=True, chrome="app", admin=False, guard="always_off", access="probe")
    r = _shell_client(tmp_path, monkeypatch, [route]).get("/probe", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"


@pytest.mark.parametrize("pg", [True, False])
def test_artifacts_page_opens_only_where_artifacts_can_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pg: bool
) -> None:
    import src.repositories

    monkeypatch.setattr(spa, "artifacts_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    monkeypatch.setattr(src.repositories, "use_pg", lambda: pg)
    monkeypatch.setattr(spa, "_artifact_settings", dict)
    route = next(r for r in load_spa_routes() if r.path == "/artifacts")
    r = _shell_client(tmp_path, monkeypatch, [route]).get("/artifacts", follow_redirects=False)
    if pg:
        assert r.status_code == 200 and r.text.startswith("APP|Artifacts|")
    else:
        assert r.status_code == 302 and r.headers["location"] == "/"


@pytest.mark.parametrize("on", [True, False])
def test_received_memory_page_opens_only_where_memory_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on: bool
) -> None:
    from src.corporate_memory import delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: {"enabled": True} if on else None)
    monkeypatch.setattr(delivery, "use_pg", lambda: True)
    route = next(r for r in load_spa_routes() if r.path == "/memory/items")
    r = _shell_client(tmp_path, monkeypatch, [route]).get("/memory/items", follow_redirects=False)
    if on:
        assert r.status_code == 200
    else:
        assert r.status_code == 302 and r.headers["location"] == "/"


@pytest.mark.parametrize("old", ["/artifacts-preview", "/artifacts-filters"])
def test_the_retired_artifacts_addresses_redirect_with_their_query(shared_app, old: str) -> None:
    r = TestClient(shared_app).get(f"{old}?view=mine&keyword=pricing", follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == "/artifacts?view=mine&keyword=pricing"


def test_load_spa_routes_rejects_duplicate_paths(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"routes": [{"path": "/x", "spa": True}, {"path": "/x", "spa": False}]}))
    with pytest.raises(ValueError, match="duplicate path"):
        spa.parse_spa_routes(json.loads(p.read_text()))


# ---------------------------------------------------------------- path parameters


def test_param_route_requires_entity(tmp_path: Path) -> None:
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/admin/things/{thing_id}", "spa": True}]}))
    with pytest.raises(ValueError, match="entity"):
        parse_spa_routes(json.loads(p.read_text()))


def test_param_route_with_several_parameters_needs_a_multi_parameter_entity(tmp_path: Path) -> None:
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/{x}/b/{y}", "spa": True, "entity": "data_package"}]}))
    with pytest.raises(ValueError, match="several path parameters"):
        parse_spa_routes(json.loads(p.read_text()))


def test_unknown_entity_is_rejected(tmp_path: Path) -> None:
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/{x}", "spa": True, "entity": "nope"}]}))
    with pytest.raises(ValueError, match="entity"):
        parse_spa_routes(json.loads(p.read_text()))


def test_param_handler_name_is_an_identifier() -> None:
    route = SpaRoute(path="/admin/data-packages/{package_id}", spa=True, entity="data_package")
    (api_route,) = build_spa_router([route]).routes
    assert api_route.endpoint.__name__.isidentifier()


def test_anchor_puts_param_route_after_literal_siblings() -> None:
    from fastapi.responses import PlainTextResponse

    web = APIRouter()

    @web.get("/admin/things/new", response_class=PlainTextResponse)
    def new():
        return "builder"

    @web.get("/admin/things/{thing_id}", response_class=PlainTextResponse)
    def detail(thing_id: str):
        return "jinja"

    route = SpaRoute(path="/admin/things/{thing_id}", spa=True, entity="always_exists")
    app = FastAPI()
    app.include_router(build_spa_router([route]))
    app.include_router(web)
    anchor_param_routes(app)
    paths = [getattr(r, "path", None) for r in app.router.routes]
    spa_at = next(i for i, r in enumerate(app.router.routes) if getattr(r, "name", "").startswith("spa:"))
    # The spa route and its jinja twin share the identical `.path` string
    # ("/admin/things/{thing_id}"), so `paths.index(...)` on that value alone
    # cannot tell them apart — it always resolves to whichever comes first.
    # Find the jinja twin by name instead to check both halves of the
    # ordering: the literal sibling wins first (still reachable, never
    # shadowed), and the spa route sits immediately before its own twin.
    jinja_at = next(i for i, r in enumerate(app.router.routes) if getattr(r, "name", "") == "detail")
    assert paths.index("/admin/things/new") < spa_at < jinja_at


def _first_full_match(app: FastAPI, path: str):
    from starlette.routing import Match

    scope = {"type": "http", "method": "GET", "path": path, "root_path": "", "query_string": b"", "headers": []}
    return next(r for r in app.router.routes if r.matches(scope)[0] == Match.FULL)


def test_param_route_without_twin_stays_ahead_of_the_catch_all() -> None:
    from fastapi.responses import PlainTextResponse

    web = APIRouter()

    @web.get("/x/new", response_class=PlainTextResponse)
    def new():
        return "builder"

    @web.get("/{full_path:path}", response_class=PlainTextResponse)
    def _catch_all_404(full_path: str):
        return "missing"

    route = SpaRoute(path="/x/{item_id}", spa=True, entity="always_exists")
    app = FastAPI()
    app.include_router(build_spa_router([route]))
    app.include_router(web)
    anchor_param_routes(app)
    anchor_literal_routes(app)
    assert _first_full_match(app, "/x/new").name == "new"
    assert _first_full_match(app, "/x/123").name.startswith("spa:")
    assert _first_full_match(app, "/unknown").name == "_catch_all_404"


def test_literal_route_stays_behind_a_content_negotiated_twin() -> None:
    from fastapi.responses import PlainTextResponse
    from pydantic import BaseModel

    class Listing(BaseModel):
        items: list[str]

    api = APIRouter()

    @api.get(
        "/x/list",
        response_model=Listing,
        responses={200: {"content": {"text/html": {"schema": {"type": "string"}}}}},
    )
    def listing():
        return Listing(items=[])

    @api.get("/x/json", response_model=Listing)
    def json_only():
        return Listing(items=[])

    @api.get("/x/page", response_class=PlainTextResponse)
    def page():
        return "jinja"

    app = FastAPI()
    app.include_router(api)
    app.include_router(build_spa_router([SpaRoute(path=p, spa=True) for p in ("/x/list", "/x/json", "/x/page")]))
    anchor_literal_routes(app)
    assert _first_full_match(app, "/x/list").name == "listing"
    assert _first_full_match(app, "/x/json").name.startswith("spa:")
    assert _first_full_match(app, "/x/page").name.startswith("spa:")


def test_splat_route_needs_a_splat_lookup(tmp_path: Path) -> None:
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/{x}/$", "spa": True, "entity": "data_package"}]}))
    with pytest.raises(ValueError, match="splat lookup"):
        parse_spa_routes(json.loads(p.read_text()))


def test_splat_route_without_a_parameter_is_rejected(tmp_path: Path) -> None:
    p = tmp_path / "routes.json"
    p.write_text(json.dumps({"routes": [{"path": "/a/$", "spa": True}]}))
    with pytest.raises(ValueError, match="splat lookup"):
        parse_spa_routes(json.loads(p.read_text()))


def test_splat_route_registers_a_path_parameter() -> None:
    route = SpaRoute(path="/semantic-layer/{slug}/$", spa=True, entity="semantic_model")
    (api_route,) = build_spa_router([route]).routes
    assert api_route.path == "/semantic-layer/{slug}/{_splat:path}"
    assert api_route.name == "spa:/semantic-layer/{slug}/$"
    assert api_route.endpoint.__name__.isidentifier()


def test_anchor_puts_splat_route_before_its_differently_named_twin() -> None:
    from fastapi.responses import PlainTextResponse

    web = APIRouter()

    @web.get("/semantic-layer/{slug}", response_class=PlainTextResponse)
    def model(slug: str):
        return "model"

    @web.get("/semantic-layer/{slug}/{object_id:path}", response_class=PlainTextResponse)
    def semantic_object(slug: str, object_id: str):
        return "jinja"

    route = SpaRoute(path="/semantic-layer/{slug}/$", spa=True, entity="semantic_model")
    app = FastAPI()
    app.include_router(web)
    app.include_router(build_spa_router([route]))
    anchor_param_routes(app)
    names = [getattr(r, "name", None) for r in app.router.routes]
    assert names.index("spa:/semantic-layer/{slug}/$") == names.index("semantic_object") - 1
    assert _first_full_match(app, "/semantic-layer/acme").name == "model"
    assert _first_full_match(app, "/semantic-layer/acme/glossary:ARR/MRR").name.startswith("spa:")


def _splat_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seen: list) -> TestClient:
    def splat_exists(slug, rest, user, query):
        seen.append((slug, rest, dict(query)))
        return rest == "dataset:orders"

    monkeypatch.setitem(
        ENTITIES, "objects", EntityLookup(lambda _slug, _user: True, "object_not_found", splat_exists=splat_exists)
    )
    route = SpaRoute(path="/models/{slug}/$", spa=True, title="Object", chrome="app", admin=False, entity="objects")
    return _shell_client(tmp_path, monkeypatch, [route])


def test_splat_lookup_receives_the_rest_of_the_path_and_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list = []
    client = _splat_client(tmp_path, monkeypatch, seen)
    assert client.get("/models/acme/dataset:orders?model_id=m1").status_code == 200
    assert seen == [("acme", "dataset:orders", {"model_id": "m1"})]


def test_missing_splat_object_answers_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _splat_client(tmp_path, monkeypatch, [])
    r = client.get("/models/acme/glossary:ARR/MRR")
    assert r.status_code == 404
    assert r.json()["detail"] == "object_not_found"


@pytest.mark.parametrize(
    "path",
    [
        "/wallet/purchases/p_1",
        "/wallet/mandates/md_1",
        "/wallet/merchants/m_1",
        "/wallet/allowances/u_1",
    ],
)
def test_wallet_detail_routes_are_reachable(shared_app, path: str) -> None:
    assert _first_full_match(shared_app, path).name.startswith("spa:")


def test_missing_id_answers_the_same_404_as_jinja(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ENTITIES, "always_exists", EntityLookup(lambda _id, _user: True, "x_not_found"))
    monkeypatch.setitem(ENTITIES, "never_exists", EntityLookup(lambda _id, _user: False, "thing_not_found"))
    r = shell_app.get("/admin/other-things/gone")
    assert r.status_code == 404
    assert r.json()["detail"] == "thing_not_found"


def test_existing_id_renders_the_shell(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ENTITIES, "always_exists", EntityLookup(lambda _id, _user: True, "x_not_found"))
    monkeypatch.setitem(ENTITIES, "never_exists", EntityLookup(lambda _id, _user: False, "thing_not_found"))
    r = shell_app.get("/admin/things/pkg_1")
    assert r.status_code == 200


def test_refusal_answers_only_what_a_document_load_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.requests import Request

    monkeypatch.setitem(
        ENTITIES,
        "shy_thing",
        EntityLookup(lambda _id, _user: True, "thing_not_found", denied=lambda _id, _user: "not_shared:thing:secret"),
    )
    monkeypatch.setitem(spa.GUARDS, "always_off", lambda: False)
    monkeypatch.setattr(
        spa,
        "SPA_ROUTES",
        [
            SpaRoute(path="/things/{thing_id}", spa=True, admin=False, entity="shy_thing"),
            SpaRoute(path="/off/{thing_id}", spa=True, admin=False, entity="shy_thing", guard="always_off"),
        ],
    )

    def at(path: str) -> Request:
        return Request({"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []})

    refusal = spa.path_refusal(at("/things/t1"), PLAIN_USER)
    assert refusal is not None and (refusal.status_code, refusal.detail) == (403, "not_shared:thing:secret")
    assert spa.path_refusal(at("/off/t1"), PLAIN_USER) is None


def test_mcp_source_exists_is_scoped_to_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import mcp_passthrough

    user = {"id": "analyst1", "email": "analyst1@example.com"}
    monkeypatch.setattr(mcp_passthrough, "source_detail_payload", lambda source_id, u: {"id": source_id})
    assert spa._mcp_source_exists("src_visible", user) is True

    monkeypatch.setattr(mcp_passthrough, "source_detail_payload", lambda source_id, u: None)
    assert spa._mcp_source_exists("src_hidden", user) is False


def test_admin_mcp_source_route_finds_a_source_hidden_from_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:

    from app.api import mcp_passthrough
    from app.web.page_registry import routes_document
    from src import repositories

    route = next(r for r in routes_document()["routes"] if r["path"] == "/admin/mcp-sources/{source_id}")
    assert route["entity"] == "admin_mcp_source"

    admin = {"id": "admin1", "email": "admin1@example.com"}
    monkeypatch.setattr(mcp_passthrough, "source_detail_payload", lambda source_id, u: None)

    class _Repo:
        def get(self, source_id: str) -> dict[str, str] | None:
            return {"id": source_id} if source_id == "src_no_tools" else None

    monkeypatch.setattr(repositories, "mcp_sources_repo", lambda: _Repo())
    lookup = ENTITIES[route["entity"]]
    assert spa._mcp_source_exists("src_no_tools", admin) is False
    assert lookup.exists("src_no_tools", admin) is True
    assert lookup.exists("src_missing", admin) is False
    assert lookup.not_found == "mcp_source_not_found"


def test_wallet_purchase_entity_404(monkeypatch: pytest.MonkeyPatch) -> None:
    from src import repositories
    from src.repositories import RequiresPostgresBackend

    lookup = ENTITIES["wallet_purchase"]
    assert lookup.not_found == "purchase_not_found"
    user = {"id": "u1", "email": "u1@example.com"}

    class _Repo:
        def get_purchase(self, purchase_id: str) -> dict | None:
            return {"id": purchase_id} if purchase_id == "pur_1" else None

    monkeypatch.setattr(repositories, "wallet_repo", lambda: _Repo())
    assert lookup.exists("pur_1", user) is True
    assert lookup.exists("pur_gone", user) is False

    def _duckdb() -> None:
        raise RequiresPostgresBackend("wallet")

    monkeypatch.setattr(repositories, "wallet_repo", _duckdb)
    assert lookup.exists("pur_1", user) is False


def test_wallet_detail_entities_404(monkeypatch: pytest.MonkeyPatch) -> None:
    from src import repositories
    from src.repositories import RequiresPostgresBackend

    user = {"id": "u1", "email": "u1@example.com"}

    class _Wallet:
        def wallet_person(self, user_id: str) -> dict | None:
            return {"id": user_id, "name": None, "email": None} if user_id == "u_on_record" else None

        def list_merchants(self) -> list[dict]:
            return [{"id": "m_known"}]

        def get_mandate(self, mandate_id: str) -> dict | None:
            return {"id": mandate_id} if mandate_id == "md_known" else None

    monkeypatch.setattr(repositories, "wallet_repo", lambda: _Wallet())

    cases = [
        ("wallet_person", "user_not_found", "u_on_record", "u_not_on_record"),
        ("wallet_merchant", "merchant_not_found", "m_known", "m_gone"),
        ("wallet_mandate", "mandate_not_found", "md_known", "md_gone"),
    ]
    for name, code, known, gone in cases:
        lookup = ENTITIES[name]
        assert lookup.not_found == code
        assert lookup.exists(known, user) is True
        assert lookup.exists(gone, user) is False

    def _duckdb() -> None:
        raise RequiresPostgresBackend("wallet")

    monkeypatch.setattr(repositories, "wallet_repo", _duckdb)
    for name, _code, known, _gone in cases:
        assert ENTITIES[name].exists(known, user) is False


# ---------------------------------------------------------------- brand tokens


def test_brand_tokens_css_emits_tokens_for_the_bundled_default_brand(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unlike the Jinja `--ds-*` overrides, the SPA has no palette of its own to
    protect, so the bundled default drives it exactly as an operator brand
    would — never "" just because no operator configured a brand file."""
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(DEFAULT_BRAND_PATH))
    monkeypatch.setattr(spa, "get_instance_theme", lambda: "paper")
    assert spa.brand_tokens_css() == brand_spa_tokens_css(_load_cached(DEFAULT_BRAND_PATH))


@pytest.mark.parametrize(
    ("instance_theme", "light_file", "dark_file"),
    [
        ("paper", "agnes-paper.json", "agnes-paper.json"),
        ("blue", "agnes-blue.json", "agnes-blue.json"),
        ("navy", "agnes-navy.json", "agnes-navy.json"),
        # `auto` in light mode is the bare `:root` cascade — the navy look.
        ("auto", "agnes-navy.json", "agnes-navy.json"),
        # A `dark` instance flipped to light renders blue; its dark mode is the
        # plain dark palette, which is navy's (no variant is stamped).
        ("dark", "agnes-blue.json", "agnes-navy.json"),
    ],
)
def test_brand_tokens_css_follows_the_instance_theme_without_an_operator_brand(
    monkeypatch: pytest.MonkeyPatch, instance_theme: str, light_file: str, dark_file: str
) -> None:
    """A legacy-theme instance's SPA paints that theme, not paper's palette."""
    assets = DEFAULT_BRAND_PATH.parent
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(DEFAULT_BRAND_PATH))
    monkeypatch.setattr(spa, "get_instance_theme", lambda: instance_theme)
    light = json.loads((assets / light_file).read_text())["theme"]
    dark = json.loads((assets / dark_file).read_text())["theme"]["colorsDark"]
    css = spa.brand_tokens_css()
    light_block, dark_block = css.split("\n")
    assert f"--primary: {light['colors']['primary']};" in light_block
    assert f"--background: {light['colors']['background']};" in light_block
    assert f"--primary: {dark['primary']};" in dark_block
    assert f"--background: {dark['background']};" in dark_block


def test_an_operator_brand_wins_over_the_instance_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(Path("/operator/brand.json")))
    monkeypatch.setattr(spa, "get_instance_theme", lambda: "navy")
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: "#agnes-spa{--x:1}")
    assert spa.brand_tokens_css() == "#agnes-spa{--x:1}"


def test_brand_tokens_css_emits_tokens_for_an_operator_brand(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(Path("/operator/brand.json")))
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: "#agnes-spa{--x:1}")
    assert spa.brand_tokens_css() == "#agnes-spa{--x:1}"


def test_brand_tokens_css_resolves_the_brand_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """One resolution per render — an operator can rewrite the brand file while
    the server runs, and re-reading it a second time within the same render
    could hand back a different brand than the first read saw."""
    calls = 0

    def _get_brand() -> SimpleNamespace:
        nonlocal calls
        calls += 1
        return _brand(Path("/operator/brand.json"))

    monkeypatch.setattr(spa, "get_brand", _get_brand)
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: f"#agnes-spa{{--from:{brand.path}}}")

    assert spa.brand_tokens_css() == "#agnes-spa{--from:/operator/brand.json}"
    assert calls == 1


def test_read_manifest_missing_file_is_no_bundle(tmp_path: Path) -> None:
    assert spa.read_manifest(tmp_path / "nope.json") is None


def test_read_manifest_half_written_file_is_no_bundle(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A build killed mid-write leaves truncated JSON. Every SPA page reads this
    file, so raising here would 500 the lot of them instead of showing the notice."""
    p = tmp_path / "manifest.json"
    p.write_text('{"src/main.tsx": {"file": "assets/m')
    with caplog.at_level(logging.WARNING):
        assert spa.read_manifest(p) is None
    assert str(p) in caplog.text


def test_read_manifest_non_object_is_no_bundle(tmp_path: Path) -> None:
    p = tmp_path / "manifest.json"
    p.write_text("[]")
    assert spa.read_manifest(p) is None


def test_asset_tags_from_manifest() -> None:
    manifest = {"src/main.tsx": {"file": "assets/main-abc.js", "css": ["assets/main-def.css"]}}
    html = str(spa.asset_tags(manifest))
    assert html == (
        '<link rel="stylesheet" href="/static/spa/assets/main-def.css">'
        '<script type="module" src="/static/spa/assets/main-abc.js"></script>'
    )


def test_asset_tags_collects_css_from_transitively_imported_chunks() -> None:
    """A stylesheet shared by more than one entry point (main.tsx and the
    deck-preview island both `import './styles.css'`) is hoisted onto its OWN
    shared chunk by Vite rather than listed under either entry's own `css` —
    reachable only by walking that chunk's `imports`. Before this, `main.tsx`
    had no `css` of its own and no SPA page linked the design system's
    compiled Tailwind bundle at all."""
    manifest = {
        "src/main.tsx": {
            "file": "assets/main-abc.js",
            "imports": ["_styles-shared.js"],
        },
        "_styles-shared.js": {
            "file": "assets/styles-shared.js",
            "css": ["assets/styles-shared.css"],
        },
    }
    html = str(spa.asset_tags(manifest))
    assert html == (
        '<link rel="stylesheet" href="/static/spa/assets/styles-shared.css">'
        '<script type="module" src="/static/spa/assets/main-abc.js"></script>'
    )


def test_asset_tags_dedupes_css_shared_by_more_than_one_import() -> None:
    manifest = {
        "src/main.tsx": {
            "file": "assets/main-abc.js",
            "imports": ["_a.js", "_b.js"],
        },
        "_a.js": {"file": "assets/a.js", "css": ["assets/shared.css"]},
        "_b.js": {"file": "assets/b.js", "css": ["assets/shared.css", "assets/b-only.css"]},
    }
    html = str(spa.asset_tags(manifest))
    assert html == (
        '<link rel="stylesheet" href="/static/spa/assets/shared.css">'
        '<link rel="stylesheet" href="/static/spa/assets/b-only.css">'
        '<script type="module" src="/static/spa/assets/main-abc.js"></script>'
    )


def test_asset_tags_survives_an_import_chain_deeper_than_the_recursion_limit() -> None:
    """A corrupted manifest with a long acyclic `imports` chain must not raise
    RecursionError — every SPA page renders its tags from this walk."""
    depth = 5000
    manifest: dict[str, dict[str, object]] = {
        "src/main.tsx": {"file": "assets/main-abc.js", "imports": ["_0.js"]},
    }
    for i in range(depth):
        chunk: dict[str, object] = {"file": f"assets/{i}.js"}
        if i + 1 < depth:
            chunk["imports"] = [f"_{i + 1}.js"]
        else:
            chunk["css"] = ["assets/deepest.css"]
        manifest[f"_{i}.js"] = chunk
    html = str(spa.asset_tags(manifest))
    assert html == (
        '<link rel="stylesheet" href="/static/spa/assets/deepest.css">'
        '<script type="module" src="/static/spa/assets/main-abc.js"></script>'
    )


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"css": []}, id="no-file"),
        pytest.param({"file": ""}, id="empty-file"),
        pytest.param({"file": 3}, id="file-not-a-string"),
        pytest.param("assets/main-abc.js", id="entry-not-an-object"),
        pytest.param({"file": "assets/main-abc.js", "css": "assets/main-def.css"}, id="css-not-a-list"),
        pytest.param({"file": "assets/main-abc.js", "css": [None]}, id="css-entry-not-a-string"),
        pytest.param({"file": "assets/main-abc.js", "css": [], "imports": "not-a-list"}, id="imports-not-a-list"),
        pytest.param({"file": "assets/main-abc.js", "css": [], "imports": [None]}, id="import-entry-not-a-string"),
        pytest.param({"file": "assets/main-abc.js", "css": [], "imports": ["missing"]}, id="import-not-in-manifest"),
    ],
)
def test_asset_tags_malformed_entry_is_visible_alert(entry: object, caplog: pytest.LogCaptureFixture) -> None:
    """A syntactically valid manifest can still be nonsense. Every SPA page builds
    its tags from it, so a bad entry must take the same fail-soft path as no
    build at all rather than raising on each request."""
    with caplog.at_level(logging.WARNING):
        html = str(spa.asset_tags({"src/main.tsx": entry}))
    assert 'role="alert"' in html and "pnpm --dir web build" in html
    assert caplog.text


def test_asset_tags_dev_server_has_preamble_before_client() -> None:
    html = str(spa.asset_tags(None, dev_server="http://localhost:5173/"))
    assert html.index("@react-refresh") < html.index("@vite/client") < html.index("src/main.tsx")
    assert "http://localhost:5173/static/spa/@vite/client" in html


def test_asset_tags_dev_server_on_ipv6_loopback() -> None:
    """Vite listening on ``::1`` is a bracketed host — a valid origin, and the
    default one on a machine that resolves localhost to IPv6 first."""
    html = str(spa.asset_tags(None, dev_server="http://[::1]:5173"))
    assert "http://[::1]:5173/static/spa/@vite/client" in html


def test_asset_tags_ignores_whitespace_around_the_dev_server() -> None:
    """A value read from a file carries its newline. Trimming it loads the dev
    server the developer asked for; leaving it in would put a raw newline inside
    the quoted import URL of the inline preamble module."""
    html = str(spa.asset_tags(None, dev_server=" http://localhost:5173/\n"))
    assert "http://localhost:5173/static/spa/@vite/client" in html
    assert "\n" not in html.split("@vite/client")[0].split("import")[-1]


@pytest.mark.parametrize(
    "dev_server",
    [
        pytest.param("http://x'-alert(1)-'", id="apostrophe"),
        pytest.param("http://x</script><img src=x onerror=alert(1)>", id="script-close"),
        pytest.param('http://x"onload="alert(1)', id="double-quote"),
        pytest.param("javascript:alert(1)", id="not-http"),
        pytest.param("http://localhost:5173\nalert(1)", id="embedded-newline"),
        pytest.param("http://[:::1]:5173", id="malformed-ipv6"),
    ],
)
def test_asset_tags_rejects_a_dev_server_that_is_not_a_plain_url(
    dev_server: str, caplog: pytest.LogCaptureFixture
) -> None:
    """The base is interpolated into a single-quoted JS string in the refresh
    preamble. Escaping already neutralises it, but a value that is not an
    ordinary http(s) origin is a typo either way — refuse it and say so."""
    with caplog.at_level(logging.WARNING):
        html = str(spa.asset_tags(None, dev_server=dev_server))
    assert spa.DEV_SERVER_ENV in caplog.text
    assert "alert(1)" not in html
    assert 'role="alert"' in html


def test_asset_tags_missing_bundle_is_visible_alert() -> None:
    html = str(spa.asset_tags(None))
    assert 'role="alert"' in html and "pnpm --dir web build" in html


def test_bootstrap_json_escapes_script_close() -> None:
    out = str(spa.bootstrap_json({"x": "</script><b>"}))
    assert "</script>" not in out and "\\u003c" in out


def test_build_bootstrap_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_instance_name", lambda: "Acme Analyst")
    monkeypatch.setattr(spa, "get_instance_brand", lambda: "Agnes")
    monkeypatch.setattr(spa, "get_instance_brand_short", lambda: "Agnes")
    monkeypatch.setattr(spa, "client_flags", lambda request, user: {"guards": {}})
    data = spa.build_bootstrap(PLAIN_USER, "tok", ROUTES[2], list(ROUTES))
    assert data == {
        "user": {
            "id": "8",
            "email": "user@example.com",
            "name": "user@example.com",
            "is_admin": False,
            "can_chat": False,
            "can_read_transcripts": False,
        },
        "csrf_token": "tok",
        "instance": {"name": "Acme Analyst", "brand": "Agnes", "brand_short": "Agnes", "support": []},
        "route": "/me",
        "routes": [
            {
                "path": "/admin/widgets",
                "spa": True,
                "stylesheets": [spa.static_url("css/icon_btn.css")],
                "requires": "admin",
            },
            {"path": "/admin/gated", "spa": True, "guard": "always_off", "requires": "admin"},
            {"path": "/me", "spa": True},
            {"path": "/admin/still-jinja", "spa": False, "requires": "admin"},
            {
                "path": "/admin/things/{thing_id}",
                "spa": True,
                "literal_siblings": [],
                "entity": "always_exists",
                "requires": "admin",
            },
            {
                "path": "/admin/other-things/{thing_id}",
                "spa": True,
                "literal_siblings": [],
                "entity": "never_exists",
                "requires": "admin",
            },
        ],
        "flags": {"guards": {}},
    }


def test_bootstrap_hides_admin_and_switched_off_routes_from_a_visitor_who_is_not_signed_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from starlette.requests import Request

    monkeypatch.setattr(spa, "client_flags", lambda request, user: {"guards": {}})
    monkeypatch.setattr(spa, "GUARDS", {"always_off": lambda: False})
    monkeypatch.setattr(spa, "REQUEST_GUARDS", {"seat": lambda request, user: user is not None})
    seated = spa.SpaRoute(path="/seat", spa=True, title="Seat", chrome="app", admin=False, guard="seat")
    routes = [*ROUTES, seated]
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"",
            "headers": [],
            "route": SimpleNamespace(path="/"),
        }
    )

    def listed(user: dict | None, current: spa.SpaRoute = ROUTES[2]) -> list[str]:
        data = spa.build_bootstrap(user, "tok", current, routes, request=request)
        return [r["path"] for r in data["routes"]]

    assert listed(None) == ["/me"]
    assert listed(None, ROUTES[1]) == ["/admin/gated", "/me"]
    assert listed(PLAIN_USER) == [r.path for r in routes]
    assert listed(ADMIN_USER) == [r.path for r in routes]


def test_client_flags_answer_every_page_check_the_shell_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "GUARDS", {"on": lambda: True, "off": lambda: False, "broken": lambda: 1 / 0})
    monkeypatch.setattr(spa, "REQUEST_GUARDS", {"chat": lambda request, user: user is not None})
    monkeypatch.setattr(spa, "ACCESS", {"wallet": lambda user: True})

    def refuse(user, conn):
        raise HTTPException(status_code=403, detail="Admin access required")

    monkeypatch.setattr(spa, "REQUIRES", {"admin": refuse, "transcript_access": lambda user, conn: user})
    flags = spa.client_flags(None, PLAIN_USER)
    assert flags["guards"] == {"on": True, "off": False, "broken": False, "chat": False}
    assert flags["access"] == {"wallet": True}
    assert flags["requires"] == {"admin": False, "transcript_access": True}
    assert flags["not_found"] == sorted(spa.NOT_FOUND_GUARDS)
    assert spa.client_flags(None, None)["access"] == {"wallet": False}
    assert spa.client_flags(None, None)["requires"] == {"admin": False, "transcript_access": False}


def test_build_bootstrap_says_when_the_instance_has_its_own_logo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_instance_logo_svg", lambda: "<svg>lockup</svg>")
    assert spa.build_bootstrap(PLAIN_USER, "tok", ROUTES[2], list(ROUTES))["instance"]["has_logo"] is True


def test_settings_page_data_names_the_personal_agent_page() -> None:
    from app.api import page_data

    assert page_data.settings_page_data(None, PLAIN_USER)["personal_agent_href"] == "/me/personal-agent"


def test_build_bootstrap_says_when_the_page_is_embedded_in_a_pane() -> None:
    from starlette.requests import Request

    chat = spa.SpaRoute(path="/chat", spa=True, title="Chat", guard="chat")

    def request(query: bytes) -> Request:
        from types import SimpleNamespace

        scope = {"type": "http", "method": "GET", "path": "/chat", "query_string": query, "headers": []}
        return Request({**scope, "route": SimpleNamespace(path="/chat")})

    embedded = spa.build_bootstrap(PLAIN_USER, "tok", chat, [chat], request=request(b"agent=a1&embedded=1"))
    assert embedded["framed"] is True
    plain = spa.build_bootstrap(PLAIN_USER, "tok", chat, [chat], request=request(b"agent=a1"))
    assert "framed" not in plain


@pytest.mark.parametrize("reader_on", [False, True])
def test_artifacts_page_data_reads_the_instance_settings(
    monkeypatch: pytest.MonkeyPatch,
    shared_app,
    reader_on: bool,
) -> None:
    from app import instance_config
    from app.auth.dependencies import get_current_user
    from src.artifacts import spaces

    monkeypatch.setattr(spaces, "reader_enabled", lambda: reader_on)
    monkeypatch.setitem(shared_app.dependency_overrides, get_current_user, lambda: PLAIN_USER)

    monkeypatch.setattr(
        instance_config,
        "artifacts_config",
        lambda: {"external_access": "deny", "default_visibility": "public", "host": "hub.example.com"},
    )
    from app.api import page_data

    assert page_data.artifacts_page_data(PLAIN_USER) == {
        "space_reader_enabled": reader_on,
        "confluence_import_enabled": False,
        "web_editor": False,
        "editor_assistant": {"enabled": False, "configured": False},
        "edit_prompt": EDIT_PROMPT_TEMPLATE,
        "static_previews": False,
        "public_links": False,
        "default_visibility": "public",
        "host": "hub.example.com",
        "origin": "https://hub.example.com",
        "apps": False,
        "metric_governance": False,
    }
    response = TestClient(shared_app).get("/api/page-data/artifacts")
    assert response.status_code == 200
    assert response.json()["space_reader_enabled"] is reader_on
    assert "artifacts" not in spa.build_bootstrap(PLAIN_USER, "tok", ROUTES[2], list(ROUTES))


@pytest.mark.parametrize("switch_on", [True, False], ids=["on", "off"])
def test_chat_page_data_tells_chat_whether_agent_conversations_are_on(
    monkeypatch: pytest.MonkeyPatch, switch_on: bool
) -> None:
    from app.api import page_data
    from app.chat import agent_conversations
    from app.web import page_flags

    monkeypatch.setattr(agent_conversations, "conversations_enabled", lambda: switch_on)
    monkeypatch.setattr(page_flags, "voice_enabled", lambda: False)
    monkeypatch.setattr(spa, "_chat_user_memory", lambda _user: {"on": False})
    assert page_data.chat_page_data(PLAIN_USER)["agent_conversations"] is switch_on


@pytest.mark.parametrize(
    ("switch_on", "view_as", "shown"),
    [(True, False, True), (False, False, False), (True, True, False)],
    ids=["signed-in", "switch-off", "view-as"],
)
def test_chat_page_data_offers_pin_to_home_only_to_the_owner(
    monkeypatch: pytest.MonkeyPatch, switch_on: bool, view_as: bool, shown: bool
) -> None:
    from app.api import page_data
    from app.web import page_flags

    monkeypatch.setattr(page_flags, "chat_pin_to_home_enabled", lambda request=None: switch_on)
    monkeypatch.setattr(page_flags, "voice_enabled", lambda: False)
    monkeypatch.setattr(spa, "_is_view_as", lambda _user: view_as)
    monkeypatch.setattr(spa, "_chat_user_memory", lambda _user: {"on": False})
    assert page_data.chat_page_data(PLAIN_USER)["pin_to_home"] is shown


def test_home_page_data_tells_home_which_features_it_can_show(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import page_data

    monkeypatch.setattr(spa, "_artifacts_available", lambda: False)
    monkeypatch.setattr(spa, "get_agent_profiles_enabled", lambda: True)
    monkeypatch.setattr(spa, "_home_guided_add_enabled", lambda: False)
    assert page_data.home_page_data(PLAIN_USER) == {"artifacts": False, "agents": True, "guided_add": False}
    monkeypatch.setattr(spa, "_artifacts_available", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert page_data.home_page_data(PLAIN_USER)["artifacts"] is False


def test_literal_siblings_lists_only_literal_get_paths_the_template_matches() -> None:
    from fastapi.responses import PlainTextResponse

    web = APIRouter()

    @web.get("/admin/things/new", response_class=PlainTextResponse)
    def new():
        return "builder"

    @web.post("/admin/things/bulk", response_class=PlainTextResponse)
    def bulk():
        return "post only"

    @web.get("/admin/things/{thing_id}/edit", response_class=PlainTextResponse)
    def edit(thing_id: str):
        return "two segments"

    @web.get("/admin/things/{thing_id}", response_class=PlainTextResponse)
    def detail(thing_id: str):
        return "jinja twin"

    app = FastAPI()
    app.include_router(web)
    assert spa.literal_siblings(app.router.routes, "/admin/things/{thing_id}") == ["/admin/things/new"]


def test_build_bootstrap_carries_literal_siblings_for_a_param_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_instance_name", lambda: "Acme Analyst")
    data = spa.build_bootstrap(
        PLAIN_USER, "tok", ROUTES[2], list(ROUTES), {"/admin/things/{thing_id}": ["/admin/things/new"]}
    )
    by_path = {r["path"]: r for r in data["routes"]}
    assert by_path["/admin/things/{thing_id}"]["literal_siblings"] == ["/admin/things/new"]
    assert "literal_siblings" not in by_path["/me"]


def test_route_entry_carries_section_tabs_only_when_opted_in() -> None:
    index = spa.SpaRoute(path="/admin/data-packages", spa=True, section_tabs=True)
    detail = spa.SpaRoute(path="/admin/data-packages/{package_id}", spa=True, entity="data_package")
    boot = spa.build_bootstrap(PLAIN_USER, "tok", index, [index, detail])
    by_path = {r["path"]: r for r in boot["routes"]}
    tabs = by_path["/admin/data-packages"]["section_tabs"]
    assert [t["label"] for t in tabs] == ["Sources", "Tables", "Data packages", "Semantic sources"]
    assert [t["active"] for t in tabs] == [False, False, True, False]
    assert [bool(t.get("chain")) for t in tabs] == [True, True, True, False]
    assert "section_tabs" not in by_path["/admin/data-packages/{package_id}"]


def test_route_entry_carries_its_stylesheets_so_a_hosted_page_can_load_them() -> None:
    styled = spa.SpaRoute(path="/admin/store/lint", spa=True, stylesheets=("css/admin_store_lint.css",))
    plain = spa.SpaRoute(path="/inbox", spa=True)
    off = spa.SpaRoute(path="/admin/old", spa=False, stylesheets=("css/admin_store_lint.css",))
    boot = spa.build_bootstrap(PLAIN_USER, "tok", plain, [styled, plain, off])
    by_path = {r["path"]: r for r in boot["routes"]}
    assert len(by_path["/admin/store/lint"]["stylesheets"]) == 1
    assert by_path["/admin/store/lint"]["stylesheets"][0].startswith("/static/css/admin_store_lint.css")
    assert "stylesheets" not in by_path["/inbox"]
    assert "stylesheets" not in by_path["/admin/old"]


def test_route_entry_marks_an_app_screen_so_the_inbox_keeps_it_out_of_its_pane() -> None:
    screen = spa.SpaRoute(path="/agents", spa=True, app_screen=True)
    plain = spa.SpaRoute(path="/inbox", spa=True)
    boot = spa.build_bootstrap(PLAIN_USER, "tok", plain, [screen, plain])
    by_path = {r["path"]: r for r in boot["routes"]}
    assert by_path["/agents"]["app_screen"] is True
    assert "app_screen" not in by_path["/inbox"]


# ---------------------------------------------------------------- shell rendering


@pytest.fixture
def shell_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    return _shell_client(tmp_path, monkeypatch, list(ROUTES))


def _shell_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, routes: list[SpaRoute]) -> TestClient:
    tdir = tmp_path / "templates"
    tdir.mkdir()
    (tdir / "spa_shell_admin.html").write_text(
        "ADMIN|{{ spa_title }}|{{ spa_bootstrap_json }}|{{ spa_asset_tags }}|{{ spa_tokens_css }}|"
        "{% for s in spa_stylesheets %}{{ s }};{% endfor %}"
    )
    (tdir / "spa_shell.html").write_text("APP|{{ spa_title }}|{{ spa_bootstrap_json }}|{{ spa_asset_tags }}")
    (tdir / "spa_shell_bare.html").write_text("BARE|{{ spa_title }}|{{ spa_bootstrap_json }}")
    (tdir / "spa_document.html").write_text("APP|{{ spa_title }}|{{ spa_bootstrap_json }}|{{ spa_asset_tags }}")
    (tdir / "spa_document_bare.html").write_text("BARE|{{ spa_title }}|{{ spa_bootstrap_json }}")
    monkeypatch.setattr(spa, "templates", Jinja2Templates(directory=str(tdir)))
    monkeypatch.setattr(spa, "_build_context", lambda request, user=None, **extra: {"user": user})
    monkeypatch.setattr(spa, "read_manifest", lambda path=None: {"src/main.tsx": {"file": "assets/m.js", "css": []}})
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(Path("/operator/brand.json")))
    monkeypatch.setattr(spa, "brand_spa_tokens_css", lambda brand, selector=None: "#agnes-spa{--x:1}")
    monkeypatch.setattr(spa, "get_instance_name", lambda: "Acme")
    monkeypatch.setitem(spa.GUARDS, "always_off", lambda: False)
    monkeypatch.delenv(spa.DEV_SERVER_ENV, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    app = FastAPI()
    app.include_router(spa.build_spa_router(routes))
    app.dependency_overrides[spa.require_admin] = lambda: ADMIN_USER
    app.dependency_overrides[spa.get_current_user] = lambda: PLAIN_USER
    return TestClient(app)


@pytest.mark.usefixtures("server_rail")
def test_spa_true_route_renders_admin_shell(shell_app: TestClient) -> None:
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    body = r.text
    assert body.startswith("ADMIN|Widgets|")
    assert '"route":"/admin/widgets"' in body
    assert '"is_admin":true' in body
    assert '<script type="module" src="/static/spa/assets/m.js"></script>' in body
    assert "#agnes-spa{--x:1}" in body
    assert body.endswith("css/icon_btn.css;")
    assert "web_csrf=" in r.headers.get("set-cookie", "")


@pytest.mark.usefixtures("server_rail")
def test_shell_emits_brand_tokens_for_the_bundled_default_too(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bundled default brand drives the SPA the same as an operator's would —
    `#agnes-spa`'s override is never gated on a configured brand file."""
    monkeypatch.setattr(spa, "get_brand", lambda: _brand(DEFAULT_BRAND_PATH))
    monkeypatch.setattr(spa, "spa_theme_tokens_css", lambda theme, selector=None: "#agnes-spa{--bundled:1}")
    body = shell_app.get("/admin/widgets").text
    assert body.startswith("ADMIN|Widgets|")
    assert "#agnes-spa{--bundled:1}" in body


def test_app_chrome_uses_plain_shell_and_plain_user(shell_app: TestClient) -> None:
    r = shell_app.get("/me")
    assert r.status_code == 200
    assert r.text.startswith("APP|Me|")
    assert '"name":"user@example.com"' in r.text


@pytest.mark.parametrize("can_chat", [True, False])
def test_shell_bootstrap_carries_the_chrome_can_chat(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch, can_chat: bool
) -> None:
    monkeypatch.setattr(spa, "_build_context", lambda request, user=None, **extra: {"user": user, "can_chat": can_chat})
    body = shell_app.get("/me").text
    assert f'"can_chat":{str(can_chat).lower()}' in body


@pytest.mark.parametrize("on", [True, False])
def test_shell_bootstrap_carries_the_rail_only_behind_client_navigation(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch, on: bool
) -> None:
    monkeypatch.setattr(spa, "client_navigation_enabled", lambda: on)
    monkeypatch.setattr(
        spa,
        "_build_context",
        lambda request, user=None, **extra: {"user": user, "session": {"user": user}, "can_chat": True},
    )
    body = shell_app.get("/me").text
    data = json.loads(body.split("|", 2)[2].rsplit("|", 1)[0])
    assert data.get("client_navigation", False) is on
    assert ("nav" in data) is on
    if on:
        assert data["nav"]["user"]["email"] == "user@example.com"
        assert data["nav"]["can"]["can_chat"] is True


@pytest.mark.parametrize("nav_style", ["rail", "topbar"])
@pytest.mark.parametrize("on", [True, False])
def test_client_navigation_serves_one_shell_and_the_unknown_path_catch_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on: bool, nav_style: str
) -> None:
    client = _shell_client(tmp_path, monkeypatch, list(ROUTES))
    spa.install_shell_catch_all(client.app)
    monkeypatch.setattr(spa, "SPA_ROUTES", list(ROUTES))
    monkeypatch.setattr(spa, "client_navigation_enabled", lambda: on)
    monkeypatch.setattr(
        spa,
        "_build_context",
        lambda request, user=None, **extra: {"user": user, "session": {"user": user}, "nav_style": nav_style},
    )
    client.app.dependency_overrides[spa.get_optional_user] = lambda: PLAIN_USER
    html = {"accept": "text/html"}
    assert client.get("/admin/widgets").text.startswith("APP|") is on
    r = client.get("/no/such/page", headers=html)
    assert r.status_code == 404
    assert r.text.startswith("APP|Error 404|") is on
    assert ('"not_found":true' in r.text) is on
    assert not client.get("/api/no-such", headers=html).text.startswith("APP|")
    assert not client.get("/static/x.css", headers=html).text.startswith("APP|")
    assert not client.get("/_pub/no-such", headers=html).text.startswith("APP|")
    assert not client.get("/no/such/page").text.startswith("APP|")
    client.app.dependency_overrides[spa.get_optional_user] = lambda: None
    r = client.get("/no/such?x=1", headers=html, follow_redirects=False)
    assert (r.status_code, r.headers.get("location")) == (
        (302, "/login?next=%2Fno%2Fsuch%3Fx%3D1") if on else (404, None)
    )


@pytest.mark.parametrize(
    "path, template",
    [("/me/later/42", "/me/later/{item_id}"), ("/no/such/page", "/{full_path:path}")],
)
def test_catch_all_labels_a_page_load_by_its_page_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, template: str
) -> None:
    from app.observability.metrics import path_template_of

    client = _shell_client(tmp_path, monkeypatch, list(ROUTES))
    spa.install_shell_catch_all(client.app)
    later = spa.SpaRoute(path="/me/later/{item_id}", spa=True, title="Later", chrome="app", admin=False)
    monkeypatch.setattr(spa, "SPA_ROUTES", [*ROUTES, later])
    monkeypatch.setattr(spa, "client_navigation_enabled", lambda: True)
    client.app.dependency_overrides[spa.get_optional_user] = lambda: PLAIN_USER
    labels: list[str] = []

    @client.app.middleware("http")
    async def record(request, call_next):
        response = await call_next(request)
        labels.append(path_template_of(request.scope))
        return response

    client.get(path, headers={"accept": "text/html"})
    assert labels == [template]


@pytest.mark.parametrize(
    "path, headers, user, status, answer",
    [
        ("/hello", {}, None, 200, "BARE|Hello|"),
        ("/me/keys", {"authorization": "Bearer pat"}, None, 401, None),
        ("/old-place", {}, PLAIN_USER, 302, "/new-place"),
        ("/admin/later", {}, None, 302, "/login?next=%2Fadmin%2Flater"),
        ("/me/denied", {}, PLAIN_USER, 403, None),
    ],
)
def test_catch_all_serves_a_listed_page_through_page_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    headers: dict[str, str],
    user: dict | None,
    status: int,
    answer: str | None,
) -> None:
    client = _shell_client(tmp_path, monkeypatch, list(ROUTES))
    spa.install_shell_catch_all(client.app)
    unmounted = [
        spa.SpaRoute(path="/hello", spa=True, title="Hello", chrome="bare", admin=False, public=True),
        spa.SpaRoute(path="/me/keys", spa=True, title="Keys", chrome="app", admin=False, session_only=True),
        spa.SpaRoute(path="/old-place", spa=True, title="Old", chrome="app", admin=False, redirect="moved"),
        spa.SpaRoute(path="/admin/later", spa=True, title="Later"),
        spa.SpaRoute(path="/me/denied", spa=True, title="Denied", chrome="app", admin=False, access="never"),
    ]
    monkeypatch.setattr(spa, "SPA_ROUTES", [*ROUTES, *unmounted])
    monkeypatch.setitem(spa.REDIRECTS, "moved", lambda request, user: "/new-place")
    monkeypatch.setitem(spa.ACCESS, "never", lambda user: False)
    monkeypatch.setattr(spa, "client_navigation_enabled", lambda: True)
    client.app.dependency_overrides[spa.get_optional_user] = lambda: user
    r = client.get(path, headers={"accept": "text/html", **headers}, follow_redirects=False)
    assert r.status_code == status
    if status == 302:
        assert r.headers["location"] == answer
    elif answer is not None:
        assert r.text.startswith(answer)


def test_gated_off_route_redirects_home(shell_app: TestClient) -> None:
    r = shell_app.get("/admin/gated", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"


def test_spa_false_route_is_not_mounted(shell_app: TestClient) -> None:
    assert shell_app.get("/admin/still-jinja").status_code == 404


def test_dev_server_env_switches_tags(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_DEV_MODE", "1")
    monkeypatch.setenv(spa.DEV_SERVER_ENV, "http://localhost:5173")
    r = shell_app.get("/admin/widgets")
    assert "http://localhost:5173/static/spa/@vite/client" in r.text


def test_unreadable_manifest_renders_the_alert_not_a_500(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bad = tmp_path / "manifest.json"
    bad.write_text("{")
    monkeypatch.setattr(spa, "MANIFEST_PATH", bad)
    monkeypatch.setattr(spa, "read_manifest", REAL_READ_MANIFEST)
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    assert 'role="alert"' in r.text


def test_dev_server_does_not_read_the_manifest(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_DEV_MODE", "1")
    monkeypatch.setenv(spa.DEV_SERVER_ENV, "http://localhost:5173")

    def refuse(path: Path | None = None) -> None:
        raise AssertionError("read the built manifest while the dev server was configured")

    monkeypatch.setattr(spa, "read_manifest", refuse)
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    assert "http://localhost:5173/static/spa/@vite/client" in r.text


def test_an_unusable_dev_server_falls_back_to_the_built_bundle(
    shell_app: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manifest is skipped for the dev server's sake, so a value the shell
    cannot use must not also hide a bundle that is sitting on disk."""
    monkeypatch.setenv("LOCAL_DEV_MODE", "1")
    monkeypatch.setenv(spa.DEV_SERVER_ENV, "not-a-url")
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    assert "assets/m.js" in r.text
    assert 'role="alert"' not in r.text


def test_real_route_list_is_valid() -> None:
    routes = spa.load_spa_routes()
    assert any(r.path == "/admin/knowledge-digests" for r in routes)


def test_real_app_keeps_every_literal_sibling_ahead_of_its_param_route(seeded_app) -> None:
    """No new `create_app()`: reuses the session-shared app `seeded_app` already
    built, and checks the anchoring `anchor_param_routes` does at startup — the
    guard that keeps a path like `/admin/data-packages/new` reachable forever
    once a sibling `spa: true` param route exists."""
    routes = seeded_app["client"].app.router.routes
    for i, route in enumerate(routes):
        # `.name`/`.path` are present-but-None on some route types (e.g. a
        # `Mount`), which a bare `getattr(..., default)` does not catch.
        name = getattr(route, "name", "") or ""
        path = getattr(route, "path", None)
        if not (name.startswith("spa:") and path and "{" in path):
            continue
        # A LITERAL sibling the template would swallow (`/x/new` under `/x/{id}`).
        # The Jinja twin shares the template itself, so it is not literal and sits
        # after the SPA route by design: that is what the flip is.
        for later in routes[i + 1 :]:
            later_path = getattr(later, "path", None)
            if not later_path or "{" in later_path or "GET" not in (getattr(later, "methods", None) or ()):
                continue
            assert not route.path_regex.fullmatch(later_path), (
                f"literal route {later_path!r} comes after the spa: route {path!r} that would swallow it"
            )


def _real_package(name: str = "Shell Probe") -> str:
    import uuid

    from src.repositories import data_packages_repo

    return data_packages_repo().create(
        slug=f"shell-{uuid.uuid4().hex[:8]}",
        name=name,
        description="",
        icon=None,
        color=None,
        created_by="test",
    )


_BOOTSTRAP_SCRIPT = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


def _bootstrap(response) -> dict | None:
    match = _BOOTSTRAP_SCRIPT.search(response.text)
    return json.loads(match.group(1)) if match else None


class TestFlippedAdminChatOnTheRealApp:
    def _get(self, seeded_app, accept: str):
        return seeded_app["client"].get(
            "/admin/chat",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}", "Accept": accept},
            follow_redirects=False,
        )

    def test_a_browser_gets_the_shell(self, seeded_app) -> None:
        r = self._get(seeded_app, "text/html")
        assert r.status_code == 200
        assert _bootstrap(r) is not None

    def test_a_json_client_still_gets_the_session_list(self, seeded_app) -> None:
        r = self._get(seeded_app, "application/json")
        assert r.status_code == 200
        assert "sessions" in r.json()


class TestFlippedPackageDetailOnTheRealApp:
    """`/admin/data-packages/{package_id}` is `spa: true`. The shell answers for an
    id that exists and the Jinja 404 for one that does not, and the two literal
    and deeper siblings under the same prefix keep their own handlers."""

    def _get(self, seeded_app, path: str):
        return seeded_app["client"].get(
            path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}, follow_redirects=False
        )

    def test_an_existing_id_serves_the_shell(self, seeded_app) -> None:
        r = self._get(seeded_app, f"/admin/data-packages/{_real_package()}")
        assert r.status_code == 200
        assert _bootstrap(r) is not None

    def test_a_missing_id_answers_404(self, seeded_app) -> None:
        r = self._get(seeded_app, "/admin/data-packages/pkg_does_not_exist")
        assert r.status_code == 404
        assert _bootstrap(r) is None

    def test_new_serves_the_shell(self, seeded_app) -> None:
        r = self._get(seeded_app, "/admin/data-packages/new")
        assert r.status_code == 200
        assert _bootstrap(r) is not None

    def test_edit_serves_the_shell(self, seeded_app) -> None:
        r = self._get(seeded_app, f"/admin/data-packages/{_real_package()}/edit")
        assert r.status_code == 200
        assert _bootstrap(r) is not None

    def test_the_bootstrap_tells_the_client_new_is_not_a_package(self, seeded_app) -> None:
        """The client router matches the template too. Without the server's literal
        siblings in the bootstrap, a client-side transition to `/new` would render
        package "new" instead of handing off to the builder."""
        r = self._get(seeded_app, f"/admin/data-packages/{_real_package()}")
        bootstrap = _bootstrap(r)
        assert bootstrap is not None
        routes = {e["path"]: e for e in bootstrap["routes"]}
        entry = routes["/admin/data-packages/{package_id}"]
        assert entry["spa"] is True
        assert "/admin/data-packages/new" in entry["literal_siblings"]


@pytest.fixture
def _apps_flipped(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main

    flipped = [
        SpaRoute(path=r.path, spa=True, title=r.title, chrome=r.chrome, admin=r.admin) if r.path == "/apps" else r
        for r in load_spa_routes()
    ]
    monkeypatch.setattr(app.main, "spa_router", build_spa_router(flipped))


class TestFlippedAppsIndexOnAFreshApp:
    @pytest.fixture
    def client(self, _apps_flipped, seeded_app_fresh, monkeypatch: pytest.MonkeyPatch):
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        data_apps_repo().create(slug="flip-app", name="flip-app", owner_user_id="analyst1", description="")
        token = seeded_app_fresh["analyst_token"]

        def get(path: str):
            return seeded_app_fresh["client"].get(
                path, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
            )

        return get

    def test_apps_serves_the_shell(self, client) -> None:
        r = client("/apps")
        assert r.status_code == 200
        assert _bootstrap(r) is not None


@pytest.fixture
def _app_detail_flipped(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main

    flipped = [
        SpaRoute(path=r.path, spa=True, title=r.title, chrome=r.chrome, admin=r.admin, entity=r.entity)
        if r.path == "/apps/detail/{slug}"
        else r
        for r in load_spa_routes()
    ]
    monkeypatch.setattr(app.main, "spa_router", build_spa_router(flipped))


class TestFlippedAppDetailOnAFreshApp:
    @pytest.fixture
    def client(self, _app_detail_flipped, seeded_app_fresh, monkeypatch: pytest.MonkeyPatch):
        from src.repositories import data_apps_repo

        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        data_apps_repo().create(slug="flip-app", name="flip-app", owner_user_id="analyst1", description="")
        token = seeded_app_fresh["analyst_token"]

        def get(path: str):
            return seeded_app_fresh["client"].get(
                path, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
            )

        return get

    def test_known_app_serves_the_shell(self, client) -> None:
        r = client("/apps/detail/flip-app")
        assert r.status_code == 200
        assert _bootstrap(r) is not None

    def test_unknown_app_is_a_typed_404(self, client) -> None:
        r = client("/apps/detail/no-such-app")
        assert r.status_code == 404
        assert r.json()["detail"] == "data_app_not_found"


def test_dev_server_is_ignored_outside_local_dev_mode(shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The variable names the origin the page loads its scripts from. A deployed
    instance has no Vite server to point at, so the value is not read there at
    all — the built bundle answers, as if it had never been set."""
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    monkeypatch.setenv(spa.DEV_SERVER_ENV, "http://localhost:5173")
    r = shell_app.get("/admin/widgets")
    assert r.status_code == 200
    assert "localhost:5173" not in r.text
    assert "assets/m.js" in r.text


def test_a_route_cannot_go_react_before_the_image_can_serve_it() -> None:
    """A `spa: true` route renders the shell, whose only content is the React
    bundle's script tag. The bundle is gitignored and dockerignored, so unless
    the image builds it, flipping a route ships a page whose script 404s. The
    plan puts the ``node:22-alpine`` stage in the same task as the flip
    (``docs/superpowers/plans/2026-09-23-frontend-spa-shell-and-pilot.md``).
    """
    repo_root = Path(__file__).resolve().parents[1]
    flipped = [r.path for r in spa.load_spa_routes() if r.spa]
    dockerfile = (repo_root / "Dockerfile").read_text()
    builds_the_bundle = "node:" in dockerfile and "static/spa" in dockerfile
    assert not flipped or builds_the_bundle, (
        f"{', '.join(flipped)} render the React bundle, but the Dockerfile does not build it "
        "and app/web/static/spa/ is in .gitignore and .dockerignore — the image would serve "
        "a shell whose script 404s. Add the node:22-alpine build stage that copies the bundle "
        "into the runtime image in this same change."
    )


def test_the_image_builds_the_bundle_the_islands_load() -> None:
    """A widget island (``spa.ISLAND_ENTRIES``) is mounted by a live Jinja page
    today, not after a flip, so the image must carry the bundle now. Without
    it the island's script never loads and the page silently falls back to
    its pre-island behaviour on every deployed instance. The bundle has to
    land in the LAST stage, which is what a plain ``docker build .`` ships."""
    repo_root = Path(__file__).resolve().parents[1]
    assert spa.ISLAND_ENTRIES, "no islands left — drop this test with the last one"
    for dockerfile in ("Dockerfile", "tests/e2e/Dockerfile.e2e"):
        text = (repo_root / dockerfile).read_text()
        assert re.search(r"^FROM node:22-alpine(@sha256:[0-9a-f]{64})? AS web$", text, re.MULTILINE), (
            f"{dockerfile} has no web build stage"
        )
        last_stage = text.rsplit("\nFROM ", 1)[-1]
        assert "COPY --from=web /src/app/web/static/spa /app/app/web/static/spa" in last_stage, (
            f"{dockerfile}: the final stage does not copy the built bundle, so the image "
            "serves pages whose island script 404s"
        )


def _forced_mcp_tool_grants_route() -> SpaRoute:
    route = next(r for r in load_spa_routes() if r.path == "/admin/mcp-tools/{tool_id}/grants")
    return dataclasses.replace(route, spa=True)


@pytest.mark.usefixtures("server_rail")
def test_mcp_tool_grants_route_looks_up_the_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    route = _forced_mcp_tool_grants_route()
    assert route.entity == "mcp_tool"
    monkeypatch.setitem(
        ENTITIES, "mcp_tool", EntityLookup(lambda tool_id, user: tool_id == "tool1", "mcp_tool_not_found")
    )
    client = _shell_client(tmp_path, monkeypatch, [route])
    found = client.get("/admin/mcp-tools/tool1/grants")
    assert found.status_code == 200
    assert found.text.startswith("ADMIN|Tool grants|")
    missing = client.get("/admin/mcp-tools/gone/grants")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "mcp_tool_not_found"


@pytest.mark.parametrize(
    ("named", "expected"),
    [
        (False, {"href": "/library?section=data_package", "label": "All data packages"}),
        (True, {"href": "/data-packages", "label": "All data packages"}),
    ],
)
def test_route_entry_carries_the_resolved_detail_back(
    monkeypatch: pytest.MonkeyPatch, named: bool, expected: dict[str, str]
) -> None:
    from app.web import route_helpers

    monkeypatch.setattr(route_helpers, "get_named_browse_destinations_enabled", lambda: named)
    detail = spa.SpaRoute(path="/catalog/p/{slug}", spa=False, detail_back="data_package")
    plain = spa.SpaRoute(path="/me", spa=True)
    by_path = {e["path"]: e for e in spa.build_bootstrap(PLAIN_USER, "tok", plain, [detail, plain])["routes"]}
    assert by_path["/catalog/p/{slug}"]["detail_back"] == expected
    assert "detail_back" not in by_path["/me"]


@pytest.mark.usefixtures("server_rail")
def test_a_sheet_route_paints_the_page_white_like_the_index_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = [
        spa.SpaRoute(path="/sheet", spa=True, title="Sheet", chrome="app", admin=False, sheet=True),
        spa.SpaRoute(path="/plain", spa=True, title="Plain", chrome="app", admin=False),
    ]
    client = _shell_client(tmp_path, monkeypatch, routes)
    (tmp_path / "templates" / "spa_shell.html").write_text("APP|{{ spa_title }}|sheet={{ spa_sheet }}")
    assert "sheet=True" in client.get("/sheet").text
    assert "sheet=False" in client.get("/plain").text
    real = (Path(spa.__file__).parent / "templates" / "spa_shell.html").read_text()
    assert '{% if spa_sheet %}class="page-sheet"{% endif %}' in real


@pytest.mark.usefixtures("server_rail")
def test_a_full_width_route_drops_the_centred_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    routes = [spa.SpaRoute(path="/wide", spa=True, title="Wide", chrome="app", admin=False, full_width=True)]
    client = _shell_client(tmp_path, monkeypatch, routes)
    (tmp_path / "templates" / "spa_shell.html").write_text("APP|{{ spa_title }}|full={{ spa_full_width }}")
    assert "full=True" in client.get("/wide").text
    real = (Path(spa.__file__).parent / "templates" / "spa_shell.html").read_text()
    assert "{% if spa_full_width %}container--full{% endif %}" in real


@pytest.mark.usefixtures("server_rail")
def test_an_app_screen_route_marks_the_body_and_the_stylesheet_strips_the_page_chrome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = [spa.SpaRoute(path="/screen", spa=True, title="Screen", chrome="app", admin=False, app_screen=True)]
    client = _shell_client(tmp_path, monkeypatch, routes)
    (tmp_path / "templates" / "spa_shell.html").write_text("APP|{{ spa_title }}|screen={{ spa_app_screen }}")
    assert "screen=True" in client.get("/screen").text
    real = (Path(spa.__file__).parent / "templates" / "spa_shell.html").read_text()
    assert "{% if spa_app_screen %} container--app-screen{% endif %}" in real
    css = (Path(spa.__file__).parent / "static" / "style-custom.css").read_text()
    assert ".container.container--app-screen { max-width: none; padding: 0; }" in css


class TestRecipeShellHidesWhatTheApiHides:
    @pytest.fixture
    def recipe_shell(self, seeded_app, shell_app: TestClient) -> TestClient:
        route = SpaRoute(path="/catalog/r/{slug}", spa=True, chrome="app", admin=False, entity="recipe_by_slug")
        app = FastAPI()
        app.include_router(spa.build_spa_router([route]))
        app.dependency_overrides[spa.get_current_user] = lambda: {
            "id": "analyst1",
            "email": "analyst@test.com",
            "name": "Analyst",
            "is_admin": False,
        }
        return TestClient(app)

    def test_an_ungranted_recipe_answers_404(self, recipe_shell: TestClient) -> None:
        from tests.test_api_recipe_detail import _create_recipe

        _create_recipe("shell-ungranted", "Ungranted")
        r = recipe_shell.get("/catalog/r/shell-ungranted")
        assert r.status_code == 404
        assert r.json()["detail"] == "recipe_not_found"

    def test_a_draft_recipe_answers_404_even_with_a_grant(self, recipe_shell: TestClient) -> None:
        from tests.test_api_recipe_detail import _create_recipe, _grant, _group_with

        rid = _create_recipe("shell-draft", "Draft", status="draft")
        _grant(_group_with("analyst1", "Analysts-shell-draft"), rid)
        r = recipe_shell.get("/catalog/r/shell-draft")
        assert r.status_code == 404
        assert r.json()["detail"] == "recipe_not_found"

    def test_a_granted_recipe_serves_the_shell(self, recipe_shell: TestClient) -> None:
        from tests.test_api_recipe_detail import _create_recipe, _grant, _group_with

        rid = _create_recipe("shell-granted", "Granted")
        _grant(_group_with("analyst1", "Analysts-shell-granted"), rid)
        r = recipe_shell.get("/catalog/r/shell-granted")
        assert r.status_code == 200
        assert r.text.startswith("APP|")

    def test_a_missing_recipe_answers_404(self, recipe_shell: TestClient) -> None:
        r = recipe_shell.get("/catalog/r/no-such-recipe")
        assert r.status_code == 404
        assert r.json()["detail"] == "recipe_not_found"


class TestDocumentationPageShell:
    @pytest.fixture
    def doc_shell(self, seeded_app, shell_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        from app import documentation

        monkeypatch.setattr(documentation, "get_page", lambda slug: object() if slug == "quickstart" else None)
        route = SpaRoute(path="/documentation/{slug}", spa=True, chrome="app", admin=False, entity="doc_page")
        app = FastAPI()
        app.include_router(spa.build_spa_router([route]))
        app.dependency_overrides[spa.get_current_user] = lambda: {
            "id": "analyst1",
            "email": "analyst@test.com",
            "name": "Analyst",
            "is_admin": False,
        }
        return TestClient(app)

    def test_an_unknown_slug_answers_the_jinja_404(self, doc_shell: TestClient) -> None:
        r = doc_shell.get("/documentation/nope")
        assert r.status_code == 404
        assert r.json()["detail"] == "Documentation page not found"

    def test_a_visible_page_serves_the_shell(self, doc_shell: TestClient) -> None:
        r = doc_shell.get("/documentation/quickstart")
        assert r.status_code == 200
        assert r.text.startswith("APP|")


@pytest.mark.parametrize(
    "entry, needle",
    [
        ({"path": "/p", "spa": True, "chrome": "bare", "public": True, "admin": True}, "public route"),
        ({"path": "/p", "spa": True, "chrome": "app", "admin": False, "public": True}, "go together"),
        ({"path": "/p", "spa": True, "chrome": "bare", "admin": False}, "go together"),
        (
            {"path": "/p", "spa": True, "chrome": "bare", "admin": False, "public": True, "redirect": "nope"},
            "unknown redirect",
        ),
    ],
)
def test_public_route_rules(entry: dict, needle: str) -> None:
    with pytest.raises(ValueError, match=needle):
        parse_spa_routes({"routes": [entry]})


def _public_route() -> SpaRoute:
    return SpaRoute(path="/public", spa=True, title="Public", chrome="bare", admin=False, public=True, redirect="probe")


def _public_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    client = _shell_client(tmp_path, monkeypatch, [_public_route()])
    client.app.dependency_overrides[spa.get_current_user] = lambda: pytest.fail("public route asked for a session")
    return client


def test_public_route_serves_the_bare_shell_without_a_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(spa.REDIRECTS, "probe", lambda _request, _user: None)
    monkeypatch.setattr(spa, "get_instance_support", lambda: 'Mail <a href="mailto:a@example.com">us</a>')
    r = _public_client(tmp_path, monkeypatch).get("/public")
    assert r.status_code == 200
    assert r.text.startswith("BARE|Public|")
    assert '{"text":"us","href":"mailto:a@example.com"}' in r.text


def test_public_route_follows_its_redirect_when_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(spa.REDIRECTS, "probe", lambda _request, _user: "https://example.com/policy")
    r = _public_client(tmp_path, monkeypatch).get("/public", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://example.com/policy"


def test_support_parts_keep_only_safe_links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        spa,
        "get_instance_support",
        lambda: '<b>Call</b> <a href="javascript:alert(1)">x</a><script>y</script><a href="https://h.example">h</a>',
    )
    assert spa.support_parts() == [
        {"text": "Call x", "href": None},
        {"text": "h", "href": "https://h.example"},
    ]


def test_support_parts_separate_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "get_instance_support", lambda: "<p>Email a@example.com</p><p>Hours 9-5</p>")
    assert spa.support_parts() == [{"text": "Email a@example.com Hours 9-5", "href": None}]


@pytest.mark.parametrize(
    "href",
    [
        "https://",
        "https:///evil",
        "https://a b.example",
        "https://a.example\\@evil",
        "http:evil.example",
        "ftp://a.example",
    ],
)
def test_support_parts_drop_malformed_links(monkeypatch: pytest.MonkeyPatch, href: str) -> None:
    monkeypatch.setattr(spa, "get_instance_support", lambda: f'<a href="{href}">x</a>')
    assert spa.support_parts() == [{"text": "x", "href": None}]


@pytest.mark.parametrize(
    ("path", "target"),
    [
        ("/agents/b93e4027", "/agents?open=b93e4027"),
        ("/agents/close-checker?view=attention", "/agents?open=close-checker&view=attention"),
        ("/agents/templates", "/agents?view=templates"),
        ("/agents/templates/tpl_42", "/agents?view=templates&tpl=tpl_42"),
        ("/agents/templates?category=finance", "/agents?view=templates&category=finance"),
    ],
)
def test_an_agent_address_opens_it_beside_the_list(shared_app, path: str, target: str) -> None:
    r = TestClient(shared_app).get(path, follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == target


@pytest.mark.parametrize(("path", "is_spa"), [("/agents/build", True), ("/agents/schedules", True)])
def test_the_agents_sub_pages_are_not_agent_addresses(seeded_app_fresh, path: str, is_spa: bool) -> None:
    token = seeded_app_fresh["analyst_token"]
    r = seeded_app_fresh["client"].get(path, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False)
    assert r.status_code == 200
    assert (_bootstrap(r) is not None) is is_spa


def test_the_default_agents_builder_address_opens_chat(seeded_app_fresh) -> None:
    from src.repositories import agents_repo

    default = agents_repo().get_or_create_default("analyst1")
    agents_repo().create(id="named-agent", owner_user_id="analyst1", name="Named", slug="named-agent")
    token = seeded_app_fresh["analyst_token"]

    def get(agent_id: str):
        return seeded_app_fresh["client"].get(
            f"/agents/build?open={agent_id}", headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
        )

    r = get(default["id"])
    assert r.status_code == 302
    assert r.headers["location"] == "/chat"
    assert get("named-agent").status_code == 200
