from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.ci.frontend_gates_scope import Repo, grep_for, load_config, select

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
        "web/src/routes/admin/groups.tsx": "import { GroupsPage } from '../../features/groups/Page'\nexport const Route = createFileRoute('/admin/groups')({})\n",
        "web/src/features/users/index.tsx": "import { IndexPage } from '../../patterns'\nexport const load = () => api.GET('/api/admin/users')\n",
        "web/src/features/groups/Page.tsx": "import { IndexPage } from '../../patterns'\nexport const load = () => api.GET('/api/admin/groups')\n",
        "web/src/patterns/index.ts": "export const IndexPage = 1\n",
        "web/src/routes/objects/$slug.$.tsx": "export const Route = createFileRoute('/objects/$slug/$')({})\n",
        "web/src/routes/ungated.tsx": "export const Route = createFileRoute('/ungated')({})\n",
        "web/src/islands/rail.tsx": "export const Rail = 1\n",
        "app/api/groups.py": 'router = APIRouter(prefix="/api/admin")\n\n@router.get("/groups")\ndef groups():\n    return []\n',
        "app/web/templates/home.html": "<p>home</p>\n",
        "app/web/templates/admin_users.html": '<script src="/static/js/users.js"></script>\n',
        "app/web/static/js/users.js": "fetch('/api/admin/users')\n",
        "app/web/router.py": (
            "router = APIRouter()\n\n"
            '@router.get(f"{LEGACY_MIRROR_PREFIX}/admin/users")\n'
            '@router.get("/admin/users")\n'
            "def users(request):\n"
            '    return templates.TemplateResponse(request, "admin_users.html")\n'
        ),
        OPENAPI: _openapi("after"),
    }
    for rel, text in sources.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    base = {OPENAPI: _openapi("before")}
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
            {"/admin/groups", "/admin/groups/{id}"},
            id="router-selects-the-pages-calling-its-routes",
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
        pytest.param(["src/engine.py"], "all", set(), id="unmapped-input-runs-everything"),
        pytest.param(
            ["app/web/templates/admin_users.html"],
            "selected",
            {"/admin/users"},
            id="template-selects-the-page-rendering-it",
        ),
        pytest.param(
            ["app/web/static/js/users.js"], "selected", {"/admin/users"}, id="script-selects-the-pages-loading-it"
        ),
        pytest.param(["app/web/templates/home.html"], "all", set(), id="template-no-route-renders-runs-everything"),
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
        pytest.param("push", [], "all", id="push-runs-every-gate"),
    ],
)
def test_queue_and_push_never_select(repo: Repo, event, changed, mode) -> None:
    assert select(event, changed, repo).mode == mode


def test_selection_grep_matches_the_selected_page_and_not_its_neighbour() -> None:
    pattern = re.compile(grep_for({"/admin/users"}, load_config()))
    assert pattern.search("chromium a11y.spec.ts a11y: WCAG 2.1 AA per page /admin/users")
    assert pattern.search(
        "chromium structure.spec.ts structure: /admin/users has the same records as /_legacy/admin/users"
    )
    assert not pattern.search("chromium a11y.spec.ts a11y: WCAG 2.1 AA per page /admin/users/{user_id}")
