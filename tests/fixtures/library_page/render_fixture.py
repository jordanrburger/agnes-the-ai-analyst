"""One-off recorder for tests/fixtures/library_page/<role>.json.

Run this from a temporary `git worktree` checked out at the commit BEFORE
the `library_page` extraction (currently `bb9731017`) — never from the
current tree, and never via `git stash` — to regenerate the "before" side of
`tests/test_library_page_api_parity.py::
test_page_renders_the_same_rows_as_before_the_extraction`. Its own seeding
must stay in lockstep with `_seed_fixture_content` in that test file; a
deliberate content change means updating both and re-running this script.

    export DEVELOPER_DIR=/Library/Developer/CommandLineTools
    TMPWT=$(mktemp -d)
    git worktree add --detach "$TMPWT" bb9731017
    ln -s "$OLDPWD/.venv" "$TMPWT/.venv"   # reuse the current venv
    cp tests/fixtures/library_page/render_fixture.py "$TMPWT/render_fixture.py"
    cp tests/fixtures/library_page/lib_row_normalize.py "$TMPWT/lib_row_normalize.py"
    export DATA_DIR=$(mktemp -d)
    mkdir -p "$DATA_DIR/extracts" "$DATA_DIR/analytics" "$DATA_DIR/state"
    ( cd "$TMPWT" && .venv/bin/python render_fixture.py tests/fixtures/library_page )
    git worktree remove "$TMPWT" --force

The script writes `<role>.json` directly into the directory named on argv[1]
(default: the current directory) — point it at the real
`tests/fixtures/library_page/` in the CURRENT tree (not the temporary
worktree's own copy) to update the committed fixture in place.

Why a recorder at all, rather than hand-editing four JSON files: the row
text below is what `library.html` actually rendered at `bb9731017`, read
back out of a real response rather than typed from memory — the whole point
of a "before" fixture is that nobody hand-writes what "before" said.
"""

import json
import os
import sys

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
os.environ.setdefault("AGNES_DATA_APPS_ENABLED", "1")

from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.main import create_app
from src.db import SYSTEM_ADMIN_GROUP, get_system_db
from src.repositories.data_apps import DataAppsRepository
from src.repositories.data_packages import DataPackagesRepository
from src.repositories.resource_grants import ResourceGrantsRepository
from src.repositories.store_entities import StoreEntitiesRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository
from src.repositories.users import UserRepository

sys.path.insert(0, os.path.dirname(__file__))
from lib_row_normalize import normalized_rows

app = create_app()
client = TestClient(app)

conn = get_system_db()
repo = UserRepository(conn)
repo.create(id="admin1", email="admin@test.com", name="Admin")
repo.create(id="km_admin1", email="km@test.com", name="KM Admin")
repo.create(id="analyst1", email="analyst@test.com", name="Analyst")
repo.create(id="viewer1", email="viewer@test.com", name="Viewer")
admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")

grp = UserGroupsRepository(conn).create(name="fixture-group", description="fixture", created_by="admin1")
for uid in ("analyst1", "viewer1", "km_admin1"):
    UserGroupMembersRepository(conn).add_member(uid, grp["id"], source="admin", added_by="admin1")

pkg_id = DataPackagesRepository(conn).create(
    name="Fixture Data Package",
    slug="fixture-data-package",
    description="fixture",
    icon=None,
    color=None,
    created_by="admin1",
)
ResourceGrantsRepository(conn).create(
    group_id=grp["id"],
    resource_type="data_package",
    resource_id=pkg_id,
    assigned_by="admin1",
    requirement="required",
)
DataAppsRepository(conn).create(
    slug="fixture-data-app",
    name="Fixture Data App",
    owner_user_id="analyst1",
    description="fixture",
)
for etype, name in (("skill", "Fixture Skill"), ("plugin", "Fixture Plugin"), ("agent", "Fixture Agent")):
    StoreEntitiesRepository(conn).create(
        id=f"fixture-{etype}",
        owner_user_id="admin1",
        owner_username="admin",
        type=etype,
        name=name,
        description="fixture",
        category=None,
        version="v1",
        visibility_status="approved",
    )
conn.close()

r = client.post(
    "/api/collections",
    json={"name": "Fixture Collection"},
    headers={"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"},
)
assert r.status_code == 201, r.text

tokens = {
    "admin1": create_access_token("admin1", "admin@test.com"),
    "km_admin1": create_access_token("km_admin1", "km@test.com"),
    "analyst1": create_access_token("analyst1", "analyst@test.com"),
    "viewer1": create_access_token("viewer1", "viewer@test.com"),
}

out_dir = sys.argv[1] if len(sys.argv) > 1 else "."
summary = {}
for role, token in tokens.items():
    resp = client.get("/library", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, (role, resp.status_code)
    rows = normalized_rows(resp.text)
    with open(os.path.join(out_dir, f"{role}.json"), "w") as f:
        json.dump(rows, f, indent=2, sort_keys=True)
        f.write("\n")
    summary[role] = len(rows)

print(json.dumps(summary, indent=2, sort_keys=True))
