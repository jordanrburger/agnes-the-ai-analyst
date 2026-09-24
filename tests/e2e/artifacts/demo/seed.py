#!/usr/bin/env python3
"""Seed the Artifacts user-test set on the local Artifacts compose stack.

    /path/to/.venv/bin/python tests/e2e/artifacts/demo/seed.py

What it does, in order:

1. identity: groups, demo people, two service accounts (the technical
   account `artifacts-demo` behind shared live data, and `review-assistant`,
   the identity an AI assistant's comments are written under);
2. data: the demo extract, the two tables, the row policy, the data package;
3. sweep: every artifact on the instance that is not part of the test set
   (any owner, trashed or not) is moved to the trash and purged, and each
   removal is printed. Duplicates of a test-set title are purged too;
4. the test set: artifacts "Test 01" .. "Test 13", the in-app guide,
   "Test 14" left in the trash so restoring can be tried, and "Test 15" /
   "Test 16" for the gate on per-reader ("viewer") data;
5. a summary table with every page and reader link.

Idempotent: a re-run converges instead of duplicating. A plain artifact gets a
new version only when its content changed since the last run (digests in
`.state.json` next to this file, git-ignored); sharing and settings are put
back every run. An artifact with a scripted history (comments, several
versions) is checked for that history and rebuilt from scratch only when it
is missing.

Everything goes through the product's REST APIs: the main origin as the
dev-mode admin, the reader host with a personal access token for everything a
non-admin does (comments, comment status, reads). The one exception is
minting a PAT for a demo PERSON, which the API only allows for yourself; the
seed does that through the app's own PAT code (`demo_common.mint_user_pat`).
Test 07 belongs to Alice: dev mode signs every main-origin request in as the
admin, so the seed creates it and hands it to her through the admin
ownership transfer (`POST /api/admin/artifacts/{id}/transfer-ownership`).

Per-reader ("viewer") data is served for a version only when its publisher
is an approved live-data author and its code passed the security check (or
an Admin approved it). This stack has no model, so every viewer version
lands in `needs_admin`: the seed approves the heads of Test 02, 03 and 16
through the real Admin API (`POST /api/admin/artifacts/{id}/code-review`)
with a stated reason. Test 15 is flagged by the deterministic scan (its
script navigates with a reader's rows). Test 16 is Alice's and its head
version is PUBLISHED by Alice: dev mode ignores bearer tokens on the main
origin, so that one version goes through the app's own service code inside
the container (`alice_publishes`, like `mint_user_pat`). Alice is kept OUT of
the "Artifact live-data authors" group, so Test 16's data stays held until a
tester adds her.

Env:
  DEMO_WEBHOOK_URL   public https URL of your webhook receiver (e.g. an
                     HTTPS tunnel to webhook_receiver.py). Without it the seed
                     shows the SSRF guard refusing a local http URL.
  AGNES_E2E_ARTIFACTS_PORT  main-origin port (default 8010)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import demo_common as dc
import pages

STATE_FILE = HERE / ".state.json"

GROUPS = ["Finance", "Sales", "Leadership", "AI assistants"]
USERS = [
    ("alice@example.com", "Alice Finance", ["Finance"]),
    ("bob@example.com", "Bob Sales", ["Sales"]),
    ("carol@example.com", "Carol Sales", ["Sales"]),
    ("dan@example.com", "Dan Leadership", ["Leadership"]),
]
SA_SLUG = "artifacts-demo"
ASSISTANT_SLUG = "review-assistant"
PACKAGE_SLUG = "demo-sales"
POLICY_SQL = (
    "SELECT * FROM demo_sales\n"
    "WHERE rep_email = $user_email\n"
    "   OR list_contains($user_groups, 'Finance')\n"
    "   OR list_contains($user_groups, 'Leadership')"
)
POLICY_NOTE = "Demo: a sales rep sees only their own deals; Finance and Leadership see every row."
LOCAL_WEBHOOK_URL = "http://host.docker.internal:8765/hook"
PASSWORD = "partner-2027"
EVERYONE = "everyone"  # the sharing API's sentinel for the whole workspace

T = {
    "01": "Test 01 — Finance dashboard",
    "02": "Test 02 — Sales rep view",
    "03": "Test 03 — Public report",
    "04": "Test 04 — Password-protected public link",
    "05": "Test 05 — Review with comments",
    "06": "Test 06 — Editors-only comments",
    "07": "Test 07 — Shared with me (watch)",
    "08": "Test 08 — Webhook and access analytics",
    "09": "Test 09 — Over-sharing guard",
    "10": "Test 10 — Company knowledge (Final)",
    "11": "Test 11 — Long history",
    "12": "Test 12 — Agent exchange",
    "13": "Test 13 — Draft in progress",
    "14": "Test 14 — In the trash",
    "15": "Test 15 — Held by the security check",
    "16": "Test 16 — Author not approved",
    "guide": "Artifacts — user test guide",
}
TRASHED_TITLE = T["14"]

AUTHORS_GROUP = "Artifact live-data authors"  # system group, seeded by migration 0157
APPROVAL_REASON = "Local demo stack: no LLM configured, approved by the seed"
REVIEW_WAIT_S = 90

# Optional: a tester's own step-by-step plan (a Markdown or HTML file, e.g. a
# translated copy) published as a private artifact next to the guide, so it
# is read in Agnes and survives the sweep. Set AGNES_DEMO_PLAN=<path>.
PLAN_FILE = os.environ.get("AGNES_DEMO_PLAN", "").strip()
if PLAN_FILE:
    T["plan"] = "User test plan"


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def step(msg: str) -> None:
    print(f"- {msg}", flush=True)


# ---------------------------------------------------------------------------
# identity: groups, users, service accounts
# ---------------------------------------------------------------------------


def ensure_groups(c) -> dict[str, str]:
    existing = {g["name"]: g["id"] for g in dc.expect(c.get("/api/admin/groups"), 200)}
    out = {}
    for name in GROUPS:
        if name not in existing:
            existing[name] = dc.expect(c.post("/api/admin/groups", json={"name": name}), 200, 201)["id"]
        out[name] = existing[name]
    step(f"groups: {', '.join(GROUPS)}")
    return out


def member_emails(c, group_id: str) -> set[str]:
    body = dc.expect(c.get(f"/api/admin/groups/{group_id}/members"), 200)
    rows = body if isinstance(body, list) else body.get("members") or body.get("data") or []
    return {(r.get("email") or "").lower() for r in rows}


def add_member(c, group_id: str, email: str) -> None:
    if email.lower() in member_emails(c, group_id):
        return
    dc.expect(c.post(f"/api/admin/groups/{group_id}/members", json={"email": email}), 200, 201)


def ensure_users(c, groups: dict[str, str]) -> dict[str, dict]:
    users = {u["email"].lower(): u for u in dc.expect(c.get("/api/users"), 200)}
    for email, name, member_of in USERS:
        if email not in users:
            users[email] = dc.expect(
                c.post("/api/users", json={"email": email, "name": name, "send_invite": False}), 200, 201
            )
        elif not users[email].get("active", True):
            dc.expect(c.post(f"/api/users/{users[email]['id']}/activate"), 200)
        for g in member_of:
            add_member(c, groups[g], email)
    step("people: alice (Finance), bob + carol (Sales), dan (Leadership); you are dev@localhost (Admin)")
    return users


def ensure_service_account(c, slug: str, name: str) -> dict:
    accounts = dc.expect(c.get("/api/admin/service-accounts"), 200)
    sa = next((a for a in accounts if a["email"].split("@")[0] == slug), None)
    if sa is None:
        sa = dc.expect(c.post("/api/admin/service-accounts", json={"name": name, "slug": slug}), 200, 201)
    if not sa.get("active", True):
        dc.expect(c.patch(f"/api/admin/service-accounts/{sa['id']}", json={"active": True}), 200)
    return sa


def retire_e2e_accounts(c) -> int:
    """Deactivate the throwaway service accounts the Artifacts e2e suite
    creates on every run (`e2e-artifact-data-<n>`), so the people pickers the
    tester uses (Access -> By person, the technical-account list) show the
    test cast rather than dozens of leftovers. Deactivated, not deleted."""
    n = 0
    for a in dc.expect(c.get("/api/admin/service-accounts"), 200):
        if a["email"].startswith("e2e-artifact-data-") and a.get("active", True):
            dc.expect(c.patch(f"/api/admin/service-accounts/{a['id']}", json={"active": False}), 200)
            n += 1
    return n


def ensure_accounts(c, groups: dict[str, str]) -> tuple[dict, dict]:
    sa = ensure_service_account(c, SA_SLUG, "Artifacts demo")
    # Reads demo_sales through the Finance branch of the row policy and the
    # Finance data-package grant, so it is a Finance member.
    add_member(c, groups["Finance"], sa["email"])
    dc.expect(
        c.put(
            f"/api/admin/service-accounts/{sa['id']}/artifact-audience",
            json={"group_ids": [groups["Finance"], groups["Leadership"]]},
        ),
        200,
    )
    step(f"technical account {sa['email']} (Finance member), artifact audience Finance + Leadership")
    assistant = ensure_service_account(c, ASSISTANT_SLUG, "Review assistant")
    add_member(c, groups["AI assistants"], assistant["email"])
    step(f"assistant identity {assistant['email']} (member of 'AI assistants')")
    return sa, assistant


# ---------------------------------------------------------------------------
# data: extract, registry, policy, package
# ---------------------------------------------------------------------------


def ensure_data(c, groups: dict[str, str]) -> None:
    summary = dc.write_demo_data("ensure")
    step(f"extract written to {dc.EXTRACT_DIR} ({summary['rows']} sales rows, as of {summary['as_of']})")

    registry = {t["id"]: t for t in dc.expect(c.get("/api/admin/registry"), 200)["tables"]}
    for name, server_only, desc in (
        ("demo_kpis", False, "Demo: headline KPIs derived from demo_sales (metric, value, as_of)."),
        ("demo_sales", True, "Demo: one row per closed deal. Row policy: reps see only their own rows."),
    ):
        if name not in registry:
            body = {
                "name": name,
                "source_type": "local",
                "query_mode": "local",
                "server_only": server_only,
                "description": desc,
                "folder": "Demo",
            }
            dc.expect(c.post("/api/admin/register-table", json=body), 200, 201)
    dc.trigger_rebuild(c)
    step("tables demo_kpis + demo_sales registered and synced")

    # Access policies: a live server-config flag, no restart needed.
    dc.expect(
        c.post("/api/admin/server-config", json={"sections": {"access_policies": {"enabled": True}}}),
        200,
    )
    current = next(t for t in dc.expect(c.get("/api/admin/registry"), 200)["tables"] if t["id"] == "demo_sales")
    if (current.get("access_policy_sql") or "").strip() != POLICY_SQL:
        dc.expect(
            c.put(
                "/api/admin/registry/demo_sales",
                json={"access_policy_sql": POLICY_SQL, "access_policy_note": POLICY_NOTE},
            ),
            200,
        )
    step("row policy on demo_sales (a rep sees own deals; Finance + Leadership see all)")

    packages = dc.expect(c.get("/api/admin/data-packages"), 200)
    packages = packages if isinstance(packages, list) else packages.get("data", [])
    pkg = next((p for p in packages if p.get("slug") == PACKAGE_SLUG), None)
    if pkg is None:
        pkg = dc.expect(
            c.post(
                "/api/admin/data-packages",
                json={"name": "Demo sales", "slug": PACKAGE_SLUG, "description": "Artifacts demo kit data."},
            ),
            200,
            201,
        )
    detail = dc.expect(c.get(f"/api/admin/data-packages/{pkg['id']}"), 200)
    have = {t.get("table_id") or t.get("id") for t in detail.get("tables") or []}
    for table in ("demo_sales", "demo_kpis"):
        if table not in have:
            dc.expect(c.post(f"/api/admin/data-packages/{pkg['id']}/tables", json={"table_id": table}), 200, 201)
    grants = dc.expect(c.get("/api/admin/grants"), 200)
    grants = grants if isinstance(grants, list) else grants.get("data") or grants.get("grants") or []
    granted = {g.get("group_id") for g in grants if g.get("resource_id") == pkg["id"]}
    for g in ("Finance", "Sales", "Leadership"):
        if groups[g] not in granted:
            dc.expect(
                c.post(
                    "/api/admin/grants",
                    json={
                        "group_id": groups[g],
                        "resource_type": "data_package",
                        "resource_id": pkg["id"],
                        "requirement": "required",
                    },
                ),
                200,
                201,
            )
    step("data package 'Demo sales' granted to Finance, Sales, Leadership")


# ---------------------------------------------------------------------------
# sweep: everything that is not the test set goes
# ---------------------------------------------------------------------------


def all_artifacts(c) -> list[dict]:
    out: list[dict] = []
    offset = 0
    while True:
        body = dc.expect(
            c.get("/api/artifacts", params={"view": "instance", "limit": 200, "offset": offset}),
            200,
        )
        rows = body.get("data", [])
        out += rows
        if len(rows) < 200:
            return out
        offset += 200


def remove(c, art: dict, why: str) -> None:
    if art["status"] != "trashed":
        dc.expect(c.delete(f"/api/artifacts/{art['id']}"), 204)
    dc.expect(c.delete(f"/api/artifacts/{art['id']}/purge"), 204)
    print(f"    removed [{why}] {art['title']!r} (owner {art.get('owner_email')}, {art['status']})", flush=True)


def sweep(c, state: dict) -> int:
    """Trash + purge every artifact that is not one test-set copy.

    Keeps, per test-set title, the oldest live copy (for "Test 14", the
    oldest TRASHED copy); every other row is removed."""
    keep_titles = set(T.values())
    rows = sorted(all_artifacts(c), key=lambda a: a.get("created_at") or "")
    kept: set[str] = set()
    removed = 0
    for art in rows:
        title = art.get("title") or ""
        wanted_trashed = title == TRASHED_TITLE
        if title in keep_titles and title not in kept and (art["status"] == "trashed") == wanted_trashed:
            kept.add(title)
            continue
        why = "duplicate" if title in keep_titles else "not in the test set"
        remove(c, art, why)
        state.pop(art["id"], None)
        removed += 1
    return removed


# ---------------------------------------------------------------------------
# artifact helpers
# ---------------------------------------------------------------------------


def find_artifact(c, title: str, *, trashed: bool = False) -> dict | None:
    for a in all_artifacts(c):
        if a.get("title") == title and (a["status"] == "trashed") == trashed:
            return dc.expect(c.get(f"/api/artifacts/{a['id']}"), 200)
    return None


def create(c, title: str, content: dict, **extra) -> dict:
    return dc.expect(c.post("/api/artifacts", json={"title": title, **content, **extra}), 200, 201)


def push_version(c, art: dict, content: dict, note: str | None = None) -> dict:
    body = {"base_version": art["head_version"], **content}
    if note:
        body["note"] = note
    dc.expect(c.post(f"/api/artifacts/{art['id']}/versions", json=body), 200, 201)
    return dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)


def upsert(c, state: dict, title: str, content: dict, **create_extra) -> dict:
    """Create the artifact, or push a new version when its content changed.
    A Final artifact is reopened for the push; the caller re-finalises it."""
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    art = find_artifact(c, title)
    if art is None:
        art = create(c, title, content, **create_extra)
    elif state.get(art["id"]) != digest:
        if art["status"] == "final":
            settings(c, art["id"], status="draft")
        art = push_version(c, art, content)
    state[art["id"]] = digest
    return art


def settings(c, art_id: str, **fields) -> None:
    dc.expect(c.patch(f"/api/artifacts/{art_id}", json=fields), 200)


def visibility(c, art: dict, value: str) -> None:
    if art.get("visibility") != value:
        dc.expect(c.put(f"/api/artifacts/{art['id']}/visibility", json={"visibility": value}), 200)


def share(c, art_id: str, levels: dict[str, str]) -> None:
    """`levels` maps a group id (or "everyone") to reader | commenter |
    editor. On the wire read is implied by `group_ids`; `levels` carries the
    elevated roles only. An empty map makes the artifact private."""
    elevated = {g: lvl for g, lvl in levels.items() if lvl != "reader"}
    dc.expect(
        c.put(
            f"/api/sharing/artifact/{art_id}",
            json={"group_ids": list(levels), "levels": elevated, "confirm_broad_share": True},
        ),
        200,
    )


def my_tags(c, art_id: str, tags: list[str]) -> None:
    """The admin's own (private) tags: the tester sees and filters by them."""
    dc.expect(c.put(f"/api/artifacts/{art_id}/tags", json={"tags": tags}), 200)


def data_settings(c, art_id: str, **fields) -> None:
    dc.expect(c.put(f"/api/artifacts/{art_id}/data-settings", json=fields), 200)


def _snapshots_ready(c, art_id: str) -> bool:
    snaps = dc.expect(c.get(f"/api/artifacts/{art_id}/data"), 200).get("snapshots") or {}
    return bool(snaps) and all(
        (s or {}).get("refreshed_at") and not (s or {}).get("last_error") for s in snaps.values()
    )


def refresh_shared(c, art_id: str) -> None:
    """Make sure a `shared` artifact opens with numbers (never "Not refreshed yet").

    Inside the cadence window the API answers 429: fine when every query
    already has a snapshot, otherwise wait for the window to pass."""
    deadline = time.monotonic() + 150
    while True:
        resp = c.post(f"/api/artifacts/{art_id}/data/refresh")
        if resp.status_code != 429:
            dc.expect(resp, 200, 202)
            break
        if _snapshots_ready(c, art_id):
            return
        if time.monotonic() > deadline:
            dc.die(f"{art_id} has no snapshot and its refresh window did not open", resp)
        time.sleep(5)
    while time.monotonic() < deadline:
        if _snapshots_ready(c, art_id):
            return
        time.sleep(1.5)
    dc.die(f"shared refresh of {art_id} did not land in time")


def comments(c, art_id: str) -> list[dict]:
    return dc.expect(c.get(f"/api/artifacts/{art_id}/comments"), 200).get("data", [])


def has_comment(rows: list[dict], body_start: str) -> dict | None:
    return next((r for r in rows if (r.get("body") or "").startswith(body_start)), None)


def passage_comment(reader, art: dict, version: int, quote: str, body: str) -> str:
    resp = reader.post(f"/p/{art['share_id']}/comments", json={"body": body, "exact": quote, "version": version})
    return dc.expect(resp, 201)["id"]


def document_comment(reader, art: dict, title: str, body: str) -> str:
    resp = reader.post(f"/p/{art['share_id']}/comments", json={"body": body, "title": title})
    return dc.expect(resp, 201)["id"]


def mark(c, art_id: str, thread_id: str, status: str, version: int | None = None, note: str | None = None) -> None:
    body: dict = {"status": status}
    if version is not None:
        body["addressed_in_version"] = version
    if note:
        body["note"] = note
    dc.expect(c.patch(f"/api/artifacts/{art_id}/comments/{thread_id}", json=body), 200)


def history_ok(c, art: dict | None, min_head: int, markers: list[str]) -> bool:
    """A scripted-history artifact is intact when it has at least `min_head`
    versions and every seeded comment (matched by its opening words)."""
    if art is None or (art.get("head_version") or 0) < min_head:
        return False
    rows = comments(c, art["id"])
    return all(has_comment(rows, m) for m in markers)


def rebuild(c, state: dict, title: str) -> None:
    """Drop a scripted-history artifact whose history is incomplete, so it
    can be built again from version 1."""
    art = find_artifact(c, title)
    if art is not None:
        remove(c, art, "history incomplete, rebuilt")
        state.pop(art["id"], None)


# ---------------------------------------------------------------------------
# the viewer-data gate: security check + approved live-data authors
# ---------------------------------------------------------------------------


def review(c, art_id: str) -> dict:
    """The head version's security check (state, findings, author approval)."""
    return dc.expect(c.get(f"/api/artifacts/{art_id}/code-review"), 200)


def approve_head(c, art_id: str) -> str:
    """Admin "Approve anyway" for the head version, unless it already holds an
    approval under the current check policy. Returns what happened."""
    st = review(c, art_id)
    if st.get("state") == "approved" and st.get("policy") == st.get("current_policy"):
        return f"v{st['version']} already approved"
    dc.expect(
        c.post(
            f"/api/admin/artifacts/{art_id}/code-review",
            json={"decision": "approve", "reason": APPROVAL_REASON},
        ),
        200,
    )
    return f"v{st['version']} approved by the admin (was {st.get('state') or 'not checked'})"


def wait_review(c, art_id: str, timeout_s: int = REVIEW_WAIT_S) -> dict:
    """Wait until the head's check has left `pending` (the worker runs it)."""
    deadline = time.monotonic() + timeout_s
    while True:
        st = review(c, art_id)
        if st.get("state") not in (None, "pending"):
            return st
        if time.monotonic() > deadline:
            dc.die(
                f"the security check of {art_id} v{st.get('version')} is still {st.get('state')!r} - is the worker up?"
            )
        time.sleep(2)


def authors_group(c) -> str:
    groups = {g["name"]: g["id"] for g in dc.expect(c.get("/api/admin/groups"), 200)}
    if AUTHORS_GROUP not in groups:
        dc.die(f"no {AUTHORS_GROUP!r} group on this stack (migration 0157 seeds it)")
    return groups[AUTHORS_GROUP]


def remove_member(c, group_id: str, email: str, user_id: str) -> bool:
    if email.lower() not in member_emails(c, group_id):
        return False
    dc.expect(c.delete(f"/api/admin/groups/{group_id}/members/{user_id}"), 204)
    return True


_ALICE_PUBLISHES = r"""
import json, sys
from src.artifacts.service import service
from src.repositories import users_repo
args = json.loads(sys.argv[2])
u = users_repo().get_by_email_ci(sys.argv[1])
if not u:
    raise SystemExit("no such user: " + sys.argv[1])
v = service().submit_version(
    actor={"id": u["id"]},
    artifact_id=args["id"],
    content={"html": args["html"]},
    note=args["note"],
    base_version=args["base"],
    title=None,
    design_system_ref=None,
    queries=args["queries"],
)
print(json.dumps({"number": v["number"]}))
"""


def alice_publishes(art: dict, content: dict, note: str) -> int:
    """Publish one version AS ALICE through the app's own service code in the
    container (dev mode signs every main-origin request in as the admin, so a
    PAT cannot act as her there). The version's publisher is then Alice."""
    args = {
        "id": art["id"],
        "html": content["html"],
        "queries": content["queries"],
        "note": note,
        "base": art["head_version"],
    }
    out = dc.compose_exec_python(_ALICE_PUBLISHES, "alice@example.com", json.dumps(args))
    return int(json.loads(out.strip().splitlines()[-1])["number"])


# ---------------------------------------------------------------------------
# the test set
# ---------------------------------------------------------------------------


def seed_01(c, state, g, sa) -> dict:
    art = upsert(
        c,
        state,
        T["01"],
        {"html": pages.FINANCE_HTML, "queries": pages.FINANCE_QUERIES},
        visibility="instance",
        instance_audience="shared",
    )
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=True)
    share(c, art["id"], {g["Finance"]: "commenter", g["Leadership"]: "reader"})
    data_settings(c, art["id"], data_mode="shared", data_identity_user_id=sa["id"], refresh_min_interval_s=60)
    refresh_shared(c, art["id"])
    my_tags(c, art["id"], ["finance", "live-data"])
    return art


def seed_02(c, state, g) -> dict:
    art = upsert(
        c,
        state,
        T["02"],
        {"html": pages.SALES_HTML, "queries": pages.SALES_QUERIES},
        visibility="instance",
        instance_audience="shared",
    )
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=True)
    share(c, art["id"], {g["Sales"]: "reader", g["Finance"]: "commenter"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    my_tags(c, art["id"], ["sales", "live-data"])
    art["_review"] = approve_head(c, art["id"])
    return art


def seed_03(c, state, g) -> dict:
    art = upsert(c, state, T["03"], {"html": pages.PUBLIC_HTML, "queries": pages.PUBLIC_QUERIES}, visibility="public")
    visibility(c, art, "public")
    if art.get("has_password"):
        dc.expect(c.delete(f"/api/artifacts/{art['id']}/password"), 204)
    share(c, art["id"], {g["Sales"]: "reader"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    my_tags(c, art["id"], ["marketing", "public"])
    note = approve_head(c, art["id"])
    return {**dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200), "_review": note}


def seed_04(c, state) -> dict:
    art = upsert(c, state, T["04"], {"html": pages.PASSWORD_HTML}, visibility="public", password=PASSWORD)
    visibility(c, art, "public")
    # Setting a password again would sign out everyone who already unlocked
    # it, so only when none is set.
    if not art.get("has_password"):
        dc.expect(c.put(f"/api/artifacts/{art['id']}/password", json={"password": PASSWORD}), 200)
    my_tags(c, art["id"], ["public", "partners"])
    return dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)


def _review_levels(g) -> dict[str, str]:
    return {
        g["Finance"]: "editor",
        g["Sales"]: "commenter",
        g["Leadership"]: "reader",
        g["AI assistants"]: "commenter",
    }


def seed_05(c, state, g, pats) -> dict:
    """Two passage comments by Bob and one by Alice on v1, the assistant's
    document comment, then v2 addresses Bob's first comment and Alice (an
    Editor) dismisses his second."""
    markers = ["The workspace takes", "Should the NDA", "Is two working days", pages.REVIEW_AGENT_BODY[:30]]
    art = find_artifact(c, T["05"])
    if not history_ok(c, art, 2, markers):
        rebuild(c, state, T["05"])
        art = create(
            c,
            T["05"],
            {"markdown": pages.REVIEW_V1},
            visibility="instance",
            instance_audience="shared",
            comments_open=False,
            keywords=["onboarding", "partners"],
        )
        share(c, art["id"], _review_levels(g))
        bob, alice, bot = dc.reader_as(pats["bob"]), dc.reader_as(pats["alice"]), dc.reader_as(pats["assistant"])
        c1 = passage_comment(
            bob,
            art,
            1,
            pages.REVIEW_QUOTE_BOB_1,
            "The workspace takes two days now, not five. Partners read this as a promise.",
        )
        c2 = passage_comment(
            bob, art, 1, pages.REVIEW_QUOTE_BOB_2, "Should the NDA come after the first call? Two partners asked."
        )
        passage_comment(
            alice,
            art,
            1,
            pages.REVIEW_QUOTE_ALICE,
            "Is two working days still true for P1 issues? Finance's SLA says four hours.",
        )
        document_comment(bot, art, pages.REVIEW_AGENT_TITLE, pages.REVIEW_AGENT_BODY)
        art = push_version(c, art, {"markdown": pages.REVIEW_V2}, note="Workspace setup: two working days")
        mark(c, art["id"], c1, "addressed", version=2)
        resp = alice.post(
            f"/p/{art['share_id']}/comments/{c2}/status",
            json={"status": "dismissed", "note": "Legal requires the NDA before any call."},
        )
        dc.expect(resp, 200)
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=True)
    share(c, art["id"], _review_levels(g))
    my_tags(c, art["id"], ["review", "partners"])
    return art


def seed_06(c, state, g, pats) -> dict:
    markers = ["Could the Sales roles", "Is the $610,000", pages.HIRING_AGENT_BODY[:30]]
    art = find_artifact(c, T["06"])
    if not history_ok(c, art, 1, markers):
        rebuild(c, state, T["06"])
        art = create(
            c,
            T["06"],
            {"markdown": pages.HIRING_MD},
            visibility="instance",
            instance_audience="shared",
            comments_open=False,
            comments_visible=False,
            keywords=["hiring", "budget"],
        )
        share(c, art["id"], _review_levels(g))
        passage_comment(
            dc.reader_as(pats["bob"]),
            art,
            1,
            pages.HIRING_QUOTE_BOB,
            "Could the Sales roles open in December? January start dates slip to March.",
        )
        passage_comment(
            dc.reader_as(pats["carol"]),
            art,
            1,
            pages.HIRING_QUOTE_CAROL,
            "Is the $610,000 before or after the recruiting fees?",
        )
        document_comment(dc.reader_as(pats["assistant"]), art, pages.HIRING_AGENT_TITLE, pages.HIRING_AGENT_BODY)
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=False)
    share(c, art["id"], _review_levels(g))
    my_tags(c, art["id"], ["review", "confidential"])
    return art


def seed_07(c, state, users) -> dict:
    """Alice's travel policy, shared with everyone as Readers. Content is
    not re-pushed once it exists: simulate.py `new-version` publishes new
    revisions so the tester's watch has something to report."""
    alice_id = users["alice@example.com"]["id"]
    art = find_artifact(c, T["07"])
    if art is None:
        art = create(
            c,
            T["07"],
            {"markdown": pages.travel_policy(1)},
            visibility="instance",
            instance_audience="shared",
            keywords=["travel", "policy"],
        )
    settings(c, art["id"], instance_audience="shared", comments_open=True, comments_visible=True)
    share(c, art["id"], {EVERYONE: "reader"})
    if art.get("owner_user_id") != alice_id:
        dc.expect(
            c.post(f"/api/admin/artifacts/{art['id']}/transfer-ownership", json={"new_owner_user_id": alice_id}),
            200,
        )
    my_tags(c, art["id"], ["policy", "travel"])
    return dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)


_WATCHER_AGENT_NAMES = ("Untitled", "Artifact watcher")


def reset_watch_prerequisites(c, dev_id: str) -> list[str]:
    """Put the tester (dev@localhost) back where Test 07 starts: no watches,
    no watch channels, and none of the throwaway agents the one-click
    "Create a watcher agent" button makes (the button is offered only to
    someone with no agent yet). The tester's own agents named "Untitled…" or
    "Artifact watcher…" are the only agents touched."""
    done = []
    for w in dc.expect(c.get("/api/me/artifact-watches"), 200).get("data", []):
        dc.expect(c.delete(f"/api/artifacts/{w['artifact_id']}/watches/{w['id']}"), 204)
        done.append(f"watch {w['id']}")
    for ch in dc.expect(c.get("/api/me/artifact-watch-channels"), 200).get("data", []):
        dc.expect(c.delete(f"/api/me/artifact-watch-channels/{ch['id']}"), 204)
        done.append(f"watch channel {ch.get('name')!r}")
    for agent in dc.expect(c.get("/api/v1/agents", params={"runnable": "true"}), 200).get("data", []):
        name = agent.get("name") or ""
        mine = agent.get("owner_user_id") == dev_id
        if mine and name.startswith(_WATCHER_AGENT_NAMES) and not agent.get("is_default"):
            dc.expect(c.delete(f"/api/v1/agents/{agent['id']}"), 204)
            done.append(f"agent {name!r} ({agent.get('slug')})")
    return done


def seed_08(c, state, pats) -> tuple[dict, str]:
    art = upsert(c, state, T["08"], {"html": pages.ANALYTICS_HTML}, visibility="instance", instance_audience="everyone")
    settings(c, art["id"], instance_audience="everyone", readership_enabled=True, comments_open=True)
    my_tags(c, art["id"], ["announcement", "pricing"])
    # Bob and Carol open it, so Access analytics has names and numbers. A
    # read is recorded once per reader per window, so re-runs do not inflate.
    for who in ("bob", "carol"):
        dc.expect(dc.reader_as(pats[who]).get(f"/p/{art['share_id']}"), 200)

    url = os.environ.get("DEMO_WEBHOOK_URL", "").strip()
    hooks = dc.expect(c.get(f"/api/artifacts/{art['id']}/webhooks"), 200).get("data", [])
    if url:
        if any(h.get("url") == url and h.get("active", True) for h in hooks):
            return art, f"webhook already registered for {url}"
        created = dc.expect(
            c.post(f"/api/artifacts/{art['id']}/webhooks", json={"url": url, "events": ["read", "version", "comment"]}),
            200,
            201,
        )
        return art, (
            f"webhook registered for {url}. Signing secret (shown once):\n"
            f"    export DEMO_WEBHOOK_SECRET='{created.get('secret')}'"
        )
    refused = c.post(
        f"/api/artifacts/{art['id']}/webhooks",
        json={"url": LOCAL_WEBHOOK_URL, "events": ["read", "version", "comment"]},
    )
    if refused.status_code < 400:
        dc.die("the SSRF guard accepted a local http webhook URL - that is an app bug", refused)
    return art, (
        f"no DEMO_WEBHOOK_URL, so the seed tried {LOCAL_WEBHOOK_URL}: refused as expected "
        f"({refused.status_code}); add a public https webhook in the UI (webhook.site)"
    )


def seed_09(c, state, g, sa) -> tuple[dict, list[str]]:
    art = upsert(
        c,
        state,
        T["09"],
        {"html": pages.BOARD_HTML, "queries": pages.BOARD_QUERIES},
        visibility="instance",
        instance_audience="shared",
    )
    visibility(c, art, "instance")
    settings(c, art["id"], instance_audience="shared")
    share(c, art["id"], {g["Finance"]: "reader", g["Leadership"]: "reader"})
    data_settings(c, art["id"], data_mode="shared", data_identity_user_id=sa["id"], refresh_min_interval_s=60)
    refresh_shared(c, art["id"])
    my_tags(c, art["id"], ["finance", "board", "live-data"])
    lines = []
    r = c.put(
        f"/api/sharing/artifact/{art['id']}",
        json={"group_ids": [g["Finance"], g["Sales"]], "levels": {}, "confirm_broad_share": True},
    )
    lines.append(f"share with Finance + Sales -> {r.status_code} {r.text[:160]}")
    if r.status_code != 409:
        dc.die("expected 409 audience_exceeded when sharing to Sales", r)
    r = c.put(f"/api/artifacts/{art['id']}/visibility", json={"visibility": "public"})
    lines.append(f"make it public             -> {r.status_code} {r.text[:160]}")
    if r.status_code != 409:
        dc.die("expected 409 audience_exceeded when making it public", r)
    return art, lines


def seed_10(c, state) -> dict:
    art = upsert(
        c,
        state,
        T["10"],
        {"markdown": pages.KNOWLEDGE_MD, "summary": pages.KNOWLEDGE_SUMMARY, "keywords": pages.KNOWLEDGE_KEYWORDS},
        visibility="instance",
        instance_audience="everyone",
    )
    settings(c, art["id"], instance_audience="everyone", status="final")
    my_tags(c, art["id"], ["knowledge", "definitions"])
    return dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)


def seed_11(c, state) -> dict:
    versions = pages.runbook_versions()
    art = find_artifact(c, T["11"])
    if not history_ok(c, art, len(versions), []):
        rebuild(c, state, T["11"])
        _, first = versions[0]
        art = create(
            c, T["11"], {"markdown": first}, visibility="instance", instance_audience="everyone", keywords=["runbook"]
        )
        for note, markdown in versions[1:]:
            art = push_version(c, art, {"markdown": markdown}, note=note)
    settings(c, art["id"], instance_audience="everyone")
    my_tags(c, art["id"], ["ops", "quarterly"])
    return art


def seed_12(c, state, g, pats) -> dict:
    markers = [pages.SESSION_AGENT_BODY[:30]]
    art = find_artifact(c, T["12"])
    if not history_ok(c, art, 2, markers):
        rebuild(c, state, T["12"])
        art = create(
            c,
            T["12"],
            {"markdown": pages.SESSION_V1},
            visibility="instance",
            instance_audience="everyone",
            comments_open=False,
            keywords=["churn", "analysis"],
        )
        share(c, art["id"], {g["AI assistants"]: "commenter"})
        thread = document_comment(
            dc.reader_as(pats["assistant"]), art, pages.SESSION_AGENT_TITLE, pages.SESSION_AGENT_BODY
        )
        art = push_version(c, art, {"markdown": pages.SESSION_V2}, note="Added the cohort finding from the assistant")
        mark(c, art["id"], thread, "addressed", version=2, note="Folded into Findings and Next step.")
    settings(c, art["id"], instance_audience="everyone", comments_open=False, comments_visible=True)
    share(c, art["id"], {g["AI assistants"]: "commenter"})
    my_tags(c, art["id"], ["analysis", "churn"])
    return art


def seed_13(c, state) -> dict:
    art = upsert(c, state, T["13"], {"markdown": pages.DRAFT_MD}, visibility="instance", instance_audience="shared")
    visibility(c, art, "instance")
    settings(c, art["id"], instance_audience="shared", status="draft")
    share(c, art["id"], {})
    my_tags(c, art["id"], ["planning"])
    return art


def seed_14(c) -> dict:
    """One artifact left in the trash, to restore (it returns as a Draft)."""
    art = find_artifact(c, TRASHED_TITLE, trashed=True)
    if art is None:
        live = find_artifact(c, TRASHED_TITLE)
        art = live or create(c, TRASHED_TITLE, {"markdown": pages.TRASH_MD}, visibility="instance")
        dc.expect(c.delete(f"/api/artifacts/{art['id']}"), 204)
        art = dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)
    return art


def seed_15(c, state, g) -> tuple[dict, str]:
    """Viewer data, owner dev (Admin, so an approved author), whose script
    sends a reader's rows off the page: the scan flags it, no model needed.
    A tester's "Approve anyway" / "Revoke approval" leaves another state;
    an admin re-run puts it back to the scan's verdict."""
    art = upsert(
        c,
        state,
        T["15"],
        {"html": pages.HELD_HTML, "queries": pages.GATE_QUERIES},
        visibility="instance",
        instance_audience="shared",
    )
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=True)
    share(c, art["id"], {g["Sales"]: "reader", g["Finance"]: "editor"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    my_tags(c, art["id"], ["security"])
    st = review(c, art["id"])
    if st.get("state") not in ("pending", "flagged"):
        # never checked, or an admin decision from an earlier test run
        dc.expect(c.post(f"/api/artifacts/{art['id']}/code-review/rerun", json={}), 200)
    st = wait_review(c, art["id"])
    if st.get("state") != "flagged":
        dc.die(f"{T['15']}: the security check answered {st.get('state')!r}, expected 'flagged'")
    return art, f"v{st['version']} flagged by the {st.get('reviewer')} ({len(st.get('findings') or [])} finding(s))"


def seed_16(c, state, g, users) -> tuple[dict, str]:
    """Alice's artifact, viewer data switched on by the Admin, head version
    published by Alice and approved by the Admin; Alice is not an approved
    live-data author, so readers' data is held on the author rule alone."""
    alice = users["alice@example.com"]
    content = {"html": pages.UNAPPROVED_HTML, "queries": pages.GATE_QUERIES}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    art = find_artifact(c, T["16"])
    if art is None:
        art = create(c, T["16"], content, visibility="instance", instance_audience="shared")
    settings(c, art["id"], instance_audience="shared", comments_open=False, comments_visible=True)
    share(c, art["id"], {g["Sales"]: "reader"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    if art.get("owner_user_id") != alice["id"]:
        dc.expect(
            c.post(f"/api/admin/artifacts/{art['id']}/transfer-ownership", json={"new_owner_user_id": alice["id"]}),
            200,
        )
    my_tags(c, art["id"], ["security"])
    art = dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)
    if (review(c, art["id"]).get("author") or {}).get("user_id") != alice["id"] or state.get(art["id"]) != digest:
        if art["status"] == "final":
            settings(c, art["id"], status="draft")
        alice_publishes(art, content, "Alice's version for the sales team")
    state[art["id"]] = digest
    removed = remove_member(c, authors_group(c), alice["email"], alice["id"])
    approved = approve_head(c, art["id"])
    st = review(c, art["id"])
    if (st.get("author") or {}).get("user_id") != alice["id"] or st["author"]["approved"] or st["data_released"]:
        dc.die(f"{T['16']}: expected the head published by Alice, not approved, data held; got {st}")
    return dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200), (
        f"head v{st['version']} published by alice@example.com; {approved}; "
        f"alice {'removed from' if removed else 'not in'} {AUTHORS_GROUP!r}"
    )


_GUIDE_STUB = "# Artifacts — user test guide\n\nThe full guide is version 2 of this artifact.\n"


def seed_guide(c, state, rows: list[dict], links: dict[str, str]) -> dict:
    """Publish LIFE_SITUATIONS.md with the link table on top and every
    `{{PLACEHOLDER}}` replaced by this stack's real link. Created as a stub
    first: the guide's own links must exist before its text is rendered."""
    art = find_artifact(c, T["guide"])
    if art is None:
        art = create(c, T["guide"], {"markdown": _GUIDE_STUB}, visibility="instance", instance_audience="everyone")
    links = {**links, "GUIDE_PAGE": f"{dc.MAIN}/artifacts/{art['id']}", "GUIDE_READER": art["url"]}
    guide = (HERE / "LIFE_SITUATIONS.md").read_text()
    for key, value in links.items():
        guide = guide.replace("{{" + key + "}}", value)
    leftover = sorted(set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", guide)))
    if leftover:
        dc.die(f"LIFE_SITUATIONS.md uses placeholders the seed does not fill: {', '.join(leftover)}")
    table = [
        "## Your test links",
        "",
        "| # | Artifact | Owner | Artifact page | Reader link |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        table.append(f"| {r['no']} | {r['title']} | {r['owner']} | [open]({r['page']}) | [read]({r['reader']}) |")
    markdown = "\n".join(table) + "\n\n" + guide
    art = upsert(
        c,
        state,
        T["guide"],
        {
            "markdown": markdown,
            "summary": "Fifteen situations to try Artifacts end to end on this test stack, with a link to each.",
            # `artifacts-guide` is what the /artifacts landing's "Try it"
            # dialogs look for (app/web/router.py `_ARTIFACTS_GUIDE_KEYWORD`).
            "keywords": ["artifacts-guide", "test", "walkthrough"],
        },
        visibility="instance",
        instance_audience="everyone",
    )
    settings(c, art["id"], instance_audience="everyone")
    my_tags(c, art["id"], ["guide"])
    return art


def main() -> None:
    c = dc.api()
    health = c.get("/api/health")
    if health.status_code != 200:
        dc.die(f"stack not reachable at {dc.MAIN} - is the Artifacts compose stack up?", health)
    state = load_state()

    print("Identity")
    g = ensure_groups(c)
    users = ensure_users(c, g)
    sa, assistant = ensure_accounts(c, g)
    retired = retire_e2e_accounts(c)
    if retired:
        step(f"{retired} leftover e2e service account(s) deactivated")
    pats = {
        "alice": dc.mint_user_pat("alice@example.com", "user-test-seed"),
        "bob": dc.mint_user_pat("bob@example.com", "user-test-seed"),
        "carol": dc.mint_user_pat("carol@example.com", "user-test-seed"),
        "assistant": dc.mint_service_account_pat(c, assistant["id"], "user-test-seed"),
    }
    step("short-lived tokens minted for alice, bob, carol and the assistant (memory only)")

    print("Data")
    ensure_data(c, g)

    print("Sweep (everything outside the test set is trashed and purged)")
    n = sweep(c, state)
    step(f"{n} artifact(s) removed" if n else "nothing to remove")
    save_state(state)

    print("Artifacts")
    arts: dict[str, dict] = {}
    arts["01"] = seed_01(c, state, g, sa)
    step(f"{T['01']}: shared live data under {SA_SLUG}; Finance Commenter, Leadership Reader")
    arts["02"] = seed_02(c, state, g)
    step(f"{T['02']}: each reader's own data; Sales Reader, Finance Commenter")
    arts["03"] = seed_03(c, state, g)
    step(f"{T['03']}: public link, live panel for signed-in readers")
    arts["04"] = seed_04(c, state)
    step(f"{T['04']}: public link with password {PASSWORD!r}")
    arts["05"] = seed_05(c, state, g, pats)
    step(f"{T['05']}: v2, 4 comments (1 addressed in v2, 1 dismissed, 2 open)")
    arts["06"] = seed_06(c, state, g, pats)
    step(f"{T['06']}: comments visible to Editors only; 3 comments")
    arts["07"] = seed_07(c, state, users)
    step(f"{T['07']}: owned by alice@example.com, everyone reads it")
    reset = reset_watch_prerequisites(c, users["dev@localhost"]["id"])
    step("your watches start empty" + (f" (removed: {', '.join(reset)})" if reset else ""))
    arts["08"], hook_msg = seed_08(c, state, pats)
    step(f"{T['08']}: readership on, read by bob + carol; {hook_msg}")
    arts["09"], refusals = seed_09(c, state, g, sa)
    step(f"{T['09']}: both over-sharing attempts refused (409)")
    arts["10"] = seed_10(c, state)
    step(f"{T['10']}: Final, author-written summary")
    arts["11"] = seed_11(c, state)
    step(f"{T['11']}: {arts['11']['head_version']} versions")
    arts["12"] = seed_12(c, state, g, pats)
    step(f"{T['12']}: assistant's document comment addressed in v2")
    arts["13"] = seed_13(c, state)
    step(f"{T['13']}: private Draft")
    arts["14"] = seed_14(c)
    step(f"{T['14']}: in the trash")
    step(f"{T['02']}: security check {arts['02'].pop('_review')}")
    step(f"{T['03']}: security check {arts['03'].pop('_review')}")
    arts["15"], msg15 = seed_15(c, state, g)
    step(f"{T['15']}: {msg15}")
    arts["16"], msg16 = seed_16(c, state, g, users)
    step(f"{T['16']}: {msg16}")
    save_state(state)

    def page(a: dict) -> str:
        return f"{dc.MAIN}/artifacts/{a['id']}"

    owner = {k: ("alice@example.com" if k in ("07", "16") else "dev@localhost") for k in arts}
    rows = []
    links: dict[str, str] = {"PASSWORD": PASSWORD}
    for key in sorted(arts):
        a = arts[key]
        reader = a["review_url"] if key in ("05", "06") else a["url"]
        rows.append({"no": key, "title": T[key], "owner": owner[key], "page": page(a), "reader": reader})
        links[f"P{key}_PAGE"] = page(a)
        links[f"P{key}_READER"] = a["url"]
        links[f"P{key}_REVIEW"] = a["review_url"]
    guide = seed_guide(c, state, [r for r in rows if r["no"] != "14"], links)
    if PLAN_FILE:
        plan_text = Path(PLAN_FILE).read_text(encoding="utf-8")
        plan_kind = "html" if PLAN_FILE.lower().endswith((".html", ".htm")) else "markdown"
        plan = upsert(c, state, T["plan"], {plan_kind: plan_text})
        step(f"{T['plan']}: {dc.MAIN}/artifacts/{plan['id']}  (from {PLAN_FILE})")
    save_state(state)

    print("\nTest 09: the two changes the audience rule must refuse (expected):")
    for line in refusals:
        print(f"  {line}")

    print("\nSummary")
    all_rows = rows + [
        {"no": "--", "title": T["guide"], "owner": "dev@localhost", "page": page(guide), "reader": guide["url"]}
    ]
    for r in all_rows:
        print(f"{r['no']:3} {r['title']:44} {r['owner']:18} page:   {r['page']}")
        print(f"{'':3} {'':44} {'':18} reader: {r['reader']}")
    print(
        f"\nTest 04 password: {PASSWORD}"
        "\nReader links use https://hub.localhost (Caddy, self-signed: accept the certificate once)."
        "\nView as another person: Admin -> Access -> By person -> View a page as them."
    )


if __name__ == "__main__":
    main()
