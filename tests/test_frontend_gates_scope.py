from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.ci.frontend_gates_scope import Repo, grep_for, load_config, missing_pages, select

OPENAPI = "tests/snapshots/openapi.json"


def _openapi(groups_description: str) -> str:
    return json.dumps(
        {
            "paths": {
                "/api/admin/groups": {"get": {"responses": {"200": {"$ref": "#/components/schemas/Groups"}}}},
                "/api/admin/users": {"get": {"description": "users"}},
            },
            "components": {"schemas": {"Groups": {"description": groups_description}}},
        }
    )


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    files = {
        "web/pages/admin.users.json": {"path": "/admin/users", "gate": {}, "route": {"spa": True}},
        "web/pages/admin.groups.json": {"path": "/admin/groups", "gate": {}, "route": {"spa": True}},
        "web/pages/admin.groups.{id}.json": {"path": "/admin/groups/{id}", "gate": {}, "route": {"spa": True}},
        "web/pages/objects.{slug}.$.json": {"path": "/objects/{slug}/$", "route": {"spa": True}},
        "web/pages/objects.{slug}.{_splat}.json": {"path": "/objects/{slug}/{_splat:path}", "gate": {}},
        "web/pages/ungated.json": {"path": "/ungated", "route": {"spa": True}},
    }
    files |= {f"web/pages/other{n}.json": {"path": f"/other{n}", "gate": {}} for n in range(10)}
    for rel, body in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(json.dumps(body))
    sources = {
        "web/src/routes/admin/users.tsx": "import { UsersPage } from '../../features/users'\nexport const Route = createFileRoute('/admin/users/')({})\n",
        "web/src/routes/admin/groups.tsx": (
            "import { GroupsPage } from '../../features/groups/Page'\n"
            "const widgets = import.meta.glob('../../features/widgets/*.tsx')\n"
            "export const Route = createFileRoute('/admin/groups')({})\n"
        ),
        "web/tsconfig.json": json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}}),
        "web/package.json": json.dumps({"dependencies": {"react": "19"}}),
        "web/src/features/users/index.tsx": (
            "import React from 'react'\n"
            "import { IndexPage } from '../../patterns'\n"
            "import { fmt } from '@/features/shared/format'\n"
            "export const load = () => api.GET('/api/admin/users')\n"
            "export const old = () => api.GET('/api/admin/legacy-groups')\n"
            "export const me = () => api.GET('/api/session/me')\n"
        ),
        "web/src/features/shared/format.ts": "export const fmt = 1\n",
        "web/src/features/users/fixtures.ts": "export const rows = []\n",
        "web/src/features/users/index.test.tsx": "import { rows } from './fixtures'\n",
        "web/src/features/widgets/Chart.tsx": "export const Chart = 1\n",
        "web/src/features/groups/Page.tsx": "import { IndexPage } from '../../patterns'\nexport const load = () => api.GET('/api/admin/groups')\n",
        "web/src/patterns/index.ts": "export const IndexPage = 1\n",
        "web/src/routes/objects/$slug.$.tsx": "export const Route = createFileRoute('/objects/$slug/$')({})\n",
        "web/src/routes/ungated.tsx": (
            "export const load = () => api.GET('/api/ungated/data')\n"
            "export const Route = createFileRoute('/ungated')({})\n"
        ),
        "web/src/islands/rail.tsx": "export const Rail = 1\n",
        "app/api/groups.py": 'router = APIRouter(prefix="/api/admin")\n\n@router.get("/groups")\ndef groups():\n    return []\n',
        "app/web/templates/home.html": "<p>home</p>\n",
        "app/web/templates/dyn.html": "{% include widget_template %}\n",
        "app/web/templates/shared.html": '{% include "_connect/claude.html" %}\n',
        "app/web/templates/_connect/claude.html": "<p>connect</p>\n",
        "app/web/helpers.py": (
            "def render_shared(request):\n"
            '    return templates.TemplateResponse(request, "shared.html")\n'
            "\n\n"
            "def connect_guide(agent_id):\n"
            '    return f"_connect/{agent_id}.html"\n'
        ),
        "app/api/orphan.py": 'router = APIRouter(prefix="/api/orphan")\n\n@router.get("/things")\ndef things():\n    return []\n',
        "app/web/templates/admin_users.html": '<script src="/static/js/users.js"></script>\n',
        "app/web/static/js/users.js": "fetch('/api/admin/users')\n",
        "app/web/router.py": (
            "router = APIRouter()\n\n"
            '@router.get(f"{LEGACY_MIRROR_PREFIX}/admin/users")\n'
            '@router.get("/admin/users")\n'
            "def users(request):\n"
            '    return templates.TemplateResponse(request, "admin_users.html")\n'
            "\n\n"
            '@router.get("/other0")\n'
            "def dyn(request):\n"
            '    return templates.TemplateResponse(request, "dyn.html")\n'
            "\n\n"
            '@router.get("/other1")\n'
            "def shared(request):\n"
            '    return templates.TemplateResponse(request, "shared.html")\n'
        ),
        "app/api/ungated_data.py": 'router = APIRouter(prefix="/api/ungated")\n\n@router.get("/data")\ndef data():\n    return []\n',
        "app/auth/session.py": 'router = APIRouter(prefix="/api/session")\n\n@router.get("/me")\ndef me():\n    return {}\n',
        "app/branding.py": 'def favicon():\n    return "agnes-orb" + ".png"\n',
        "app/web/static/img/agnes-orb.png": "png\n",
        "app/api/git_routes.py": (
            'router = APIRouter(prefix="/api/git")\n\n\ndef pull():\n    return []\n\n\n'
            'router.add_api_route("/pull", pull, methods=["GET"])\n'
        ),
        "src/engine.py": "def run():\n    return 1\n",
        "app/api/models.py": "class Group(BaseModel):\n    name: str\n",
        "app/services/mailer.py": 'def body():\n    return render("digest.html")\n',
        OPENAPI: _openapi("after"),
    }
    for rel, text in sources.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    base = {
        OPENAPI: _openapi("before"),
        "app/api/groups.py": 'router = APIRouter(prefix="/api/admin")\n\n@router.get("/legacy-groups")\ndef groups():\n    return []\n',
        "web/src/features/gone.ts": "export const gone = 1\n",
    }
    return Repo(tmp_path, load_config(), base.get)


@pytest.mark.parametrize(
    ("changed", "mode", "pages"),
    [
        pytest.param(
            ["web/src/features/users/index.tsx"],
            "selected",
            {"/admin/users"},
            id="feature-selects-its-index-route-only",
        ),
        pytest.param(
            ["web/src/features/groups/Page.tsx"],
            "selected",
            {"/admin/groups", "/admin/groups/{id}"},
            id="layout-route-selects-its-children",
        ),
        pytest.param(
            [OPENAPI],
            "selected",
            {"/admin/groups", "/admin/groups/{id}"},
            id="changed-schema-selects-the-pages-calling-its-endpoint",
        ),
        pytest.param(
            ["app/api/groups.py"],
            "selected",
            {"/admin/groups", "/admin/groups/{id}", "/admin/users"},
            id="router-selects-the-callers-of-its-routes-before-and-after",
        ),
        pytest.param(["web/pages/admin.users.json"], "selected", {"/admin/users"}, id="page-record-selects-its-page"),
        pytest.param(
            ["web/src/routes/objects/$slug.$.tsx"],
            "selected",
            {"/objects/{slug}/{_splat:path}"},
            id="splat-route-selects-the-gated-record-under-it",
        ),
        pytest.param(["web/src/routes/ungated.tsx"], "all", set(), id="route-without-a-gate-record-runs-everything"),
        pytest.param(["web/src/patterns/index.ts"], "all", set(), id="shared-pattern-runs-everything"),
        pytest.param(["web/src/islands/rail.tsx"], "all", set(), id="module-no-route-reaches-runs-everything"),
        pytest.param(["src/engine.py"], "none", set(), id="backend-python-runs-nothing"),
        pytest.param(["app/api/models.py"], "none", set(), id="api-module-without-routes-runs-nothing"),
        pytest.param(
            ["src/engine.py", "app/api/groups.py"],
            "selected",
            {"/admin/groups", "/admin/groups/{id}", "/admin/users"},
            id="backend-python-beside-a-called-router-selects-its-callers",
        ),
        pytest.param(
            ["app/auth/session.py"], "selected", {"/admin/users"}, id="auth-router-selects-the-callers-of-its-routes"
        ),
        pytest.param(["app/api/ungated_data.py"], "none", set(), id="router-only-ungated-pages-call-runs-nothing"),
        pytest.param(["app/web/helpers.py"], "all", set(), id="app-web-python-runs-everything"),
        pytest.param(["app/branding.py"], "all", set(), id="python-naming-a-static-image-runs-everything"),
        pytest.param(["app/api/git_routes.py"], "all", set(), id="router-registering-routes-by-call-runs-everything"),
        pytest.param(["app/services/mailer.py"], "all", set(), id="python-naming-a-template-runs-everything"),
        pytest.param(["src/schema.sql"], "all", set(), id="unmapped-input-runs-everything"),
        pytest.param(
            ["app/web/templates/admin_users.html"],
            "selected",
            {"/admin/users", "/other0"},
            id="template-selects-the-page-rendering-it",
        ),
        pytest.param(
            ["app/web/static/js/users.js"],
            "selected",
            {"/admin/users", "/other0"},
            id="script-selects-the-pages-loading-it-and-every-dynamic-includer",
        ),
        pytest.param(["app/web/templates/home.html"], "all", set(), id="template-no-route-renders-runs-everything"),
        pytest.param(["web/src/features/shared/format.ts"], "selected", {"/admin/users"}, id="alias-import-is-an-edge"),
        pytest.param(
            ["web/src/features/widgets/Chart.tsx"],
            "selected",
            {"/admin/groups", "/admin/groups/{id}"},
            id="import-meta-glob-is-an-edge",
        ),
        pytest.param(
            ["web/src/features/users/fixtures.ts"], "all", set(), id="module-only-tests-import-runs-everything"
        ),
        pytest.param(["web/src/features/gone.ts"], "all", set(), id="deleted-module-runs-everything"),
        pytest.param(
            ["app/web/templates/shared.html"], "all", set(), id="template-rendered-outside-a-route-runs-everything"
        ),
        pytest.param(
            ["app/web/templates/_connect/claude.html"], "all", set(), id="template-with-a-computed-name-runs-everything"
        ),
        pytest.param(["app/api/orphan.py"], "none", set(), id="router-no-page-calls-runs-nothing"),
        pytest.param(
            ["web/src/features/users/index.test.tsx", "docs/x.md"], "none", set(), id="tests-and-docs-run-nothing"
        ),
    ],
)
def test_pull_request_runs_only_the_pages_its_diff_reaches(repo: Repo, changed, mode, pages) -> None:
    decision = select("pull_request", changed, repo)
    assert (decision.mode, decision.pages) == (mode, pages), decision.reasons


@pytest.mark.parametrize(
    ("event", "changed", "mode"),
    [
        pytest.param("merge_group", ["web/src/features/users/index.tsx"], "all", id="queue-runs-every-gate"),
        pytest.param("merge_group", ["README.md"], "none", id="queue-skips-a-diff-with-no-gate-input"),
        pytest.param("merge_group", ["src/engine.py"], "all", id="queue-runs-every-gate-for-backend-python"),
        pytest.param("push", [], "all", id="push-runs-every-gate"),
    ],
)
def test_queue_and_push_never_select(repo: Repo, event, changed, mode) -> None:
    assert select(event, changed, repo).mode == mode


def test_selection_grep_matches_the_selected_page_and_not_its_neighbour() -> None:
    pattern = re.compile(grep_for({"/admin/users"}, load_config()))
    assert pattern.search("chromium a11y.spec.ts a11y: WCAG 2.1 AA per page /admin/users")
    assert pattern.search(
        "chromium layout.spec.ts layout: React pages have no stacked frames, padding or unstyled links /admin/users"
    )
    assert not pattern.search("chromium a11y.spec.ts a11y: WCAG 2.1 AA per page /admin/users/{user_id}")


@pytest.mark.parametrize(
    ("extra", "source"),
    [
        pytest.param(
            "web/src/features/users/bad.ts", "import { x } from '@/features/missing'\n", id="unresolved-alias"
        ),
        pytest.param("web/src/features/users/bad.ts", "import { x } from 'not-a-dependency'\n", id="unknown-package"),
        pytest.param("web/src/features/users/bad.ts", "import { x } from './missing'\n", id="unresolved-relative"),
        pytest.param("web/src/features/users/bad.ts", "const m = import(`./${name}`)\n", id="computed-import"),
    ],
)
def test_an_import_the_graph_cannot_follow_runs_everything(repo: Repo, extra, source) -> None:
    (repo.root / extra).write_text(source)
    assert select("pull_request", ["web/src/features/groups/Page.tsx"], repo).mode == "all"


def test_a_literal_path_behind_vite_ignore_still_runs_everything(repo: Repo) -> None:
    (repo.root / "web/src/features/users/loader.ts").write_text("const m = import(/* @vite-ignore */ './heavy/Page')\n")
    assert select("pull_request", ["web/src/features/groups/Page.tsx"], repo).mode == "all"


@pytest.mark.parametrize(
    "source",
    [
        "const m = import(/* @vite-ignore */ url)\n",
        "const m = import( /* @vite-ignore */ url)\n",
        "const m = import(\n  /* @vite-ignore */ url)\n",
    ],
)
def test_a_vite_ignored_runtime_import_does_not_run_everything(repo: Repo, source: str) -> None:
    (repo.root / "web/src/features/users/loader.ts").write_text(source)
    assert select("pull_request", ["web/src/features/groups/Page.tsx"], repo).mode != "all"


def test_a_page_the_listing_does_not_cover_is_reported() -> None:
    listing = (
        "  [chromium] › a11y.spec.ts:61:5 › a11y: WCAG 2.1 AA per page › /admin/users\n"
        "  [chromium] › guards.spec.ts:34:3 › gates: a page must still be itself › /admin/groups\n"
        '  [chromium] › other.spec.ts:1:1 › a page titled "/admin/tables": renders\n'
    )
    assert missing_pages({"/admin/users", "/admin/groups", "/admin/tables", "/x"}, listing, load_config()) == [
        "/admin/groups",
        "/x",
    ]
