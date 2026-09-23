#!/usr/bin/env python3
"""Seed the Artifacts demo on the local Publications compose stack.

    /path/to/.venv/bin/python tests/e2e/publications/demo/seed.py

Idempotent: re-running reuses every group, user, table, package, service
account and artifact it already created (artifacts are matched by title) and
pushes a new version only when a page's content changed since the last run
(tracked in `.state.json` next to this file, git-ignored).

Env:
  DEMO_WEBHOOK_URL   public https URL of your webhook receiver (e.g. an
                     HTTPS tunnel to webhook_receiver.py). Without it the seed
                     demonstrates the SSRF guard refusing a local http URL.
  AGNES_E2E_PUBLICATIONS_PORT  main-origin port (default 8010)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import demo_common as dc
import pages

STATE_FILE = HERE / ".state.json"

GROUPS = ["Finance", "Sales", "Leadership"]
USERS = [
    ("alice@example.com", "Alice Finance", ["Finance"]),
    ("bob@example.com", "Bob Sales", ["Sales"]),
    ("carol@example.com", "Carol Sales", ["Sales"]),
]
SA_SLUG = "artifacts-demo"
PACKAGE_SLUG = "demo-sales"
POLICY_SQL = (
    "SELECT * FROM demo_sales\n"
    "WHERE rep_email = $user_email\n"
    "   OR list_contains($user_groups, 'Finance')\n"
    "   OR list_contains($user_groups, 'Leadership')"
)
POLICY_NOTE = "Demo: a sales rep sees only their own deals; Finance and Leadership see every row."
LOCAL_WEBHOOK_URL = "http://host.docker.internal:8765/hook"

T_FINANCE = "Demo: Finance dashboard"
T_SALES = "Demo: Sales rep view"
T_PUBLIC = "Demo: Public report"
T_GUEST = "Demo: Guest review"
T_ANALYTICS = "Demo: Access analytics + webhook"
T_OVERSHARE = "Demo: Over-sharing guard"
T_GUIDE = "Artifacts — life situations"


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def step(msg: str) -> None:
    print(f"- {msg}", flush=True)


# ---------------------------------------------------------------------------
# identity: groups, users, service account
# ---------------------------------------------------------------------------


def ensure_groups(c) -> dict[str, str]:
    existing = {g["name"]: g["id"] for g in dc.expect(c.get("/api/admin/groups"), 200)}
    out = {}
    for name in GROUPS + ["Everyone"]:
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
    step("users: alice@example.com (Finance), bob@example.com + carol@example.com (Sales)")
    return users


def ensure_service_account(c, groups: dict[str, str]) -> dict:
    accounts = dc.expect(c.get("/api/admin/service-accounts"), 200)
    sa = next((a for a in accounts if a["email"].split("@")[0] == SA_SLUG), None)
    if sa is None:
        sa = dc.expect(
            c.post("/api/admin/service-accounts", json={"name": "Artifacts demo", "slug": SA_SLUG}), 200, 201
        )
    if not sa.get("active", True):
        dc.expect(c.patch(f"/api/admin/service-accounts/{sa['id']}", json={"active": True}), 200)
    # The account reads demo_sales through the Finance branch of the policy
    # and through Finance's data-package grant, so it is a Finance member.
    add_member(c, groups["Finance"], sa["email"])
    dc.expect(
        c.put(
            f"/api/admin/service-accounts/{sa['id']}/artifact-audience",
            json={"group_ids": [groups["Finance"], groups["Leadership"]]},
        ),
        200,
    )
    step(f"service account {sa['email']} (member of Finance) with artifact audience Finance, Leadership")
    return sa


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
    step("tables registered: demo_kpis (local), demo_sales (local, server_only)")

    dc.trigger_rebuild(c)
    step("sync triggered (?source=local); demo_sales answers /api/query")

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
    step("access_policies.enabled=true; row policy attached to demo_sales")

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
    for g in GROUPS:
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
    step("data package 'Demo sales' (demo_sales, demo_kpis) granted to Finance, Sales, Leadership")


# ---------------------------------------------------------------------------
# artifacts
# ---------------------------------------------------------------------------


def find_artifact(c, title: str) -> dict | None:
    body = dc.expect(c.get("/api/artifacts", params={"limit": 200}), 200)
    for a in body.get("data", []):
        if a.get("title") == title and not a.get("trashed_at"):
            return a
    return None


def upsert_artifact(c, state: dict, title: str, content: dict, create_extra: dict) -> dict:
    """Create the artifact, or push a new version when its content changed."""
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    art = find_artifact(c, title)
    if art is None:
        art = dc.expect(c.post("/api/artifacts", json={"title": title, **content, **create_extra}), 200, 201)
    elif state.get(art["id"]) != digest:
        dc.expect(
            c.post(f"/api/artifacts/{art['id']}/versions", json={"base_version": art["head_version"], **content}),
            200,
            201,
        )
        art = dc.expect(c.get(f"/api/artifacts/{art['id']}"), 200)
    state[art["id"]] = digest
    return art


def share(c, art_id: str, levels: dict[str, str]) -> None:
    """`levels` maps group id -> read | contribute | manage. On the wire,
    read is implied by `group_ids`; the `levels` map carries only the
    elevated ones (`read` is accepted too, and simply shares the group)."""
    elevated = {g: lvl for g, lvl in levels.items() if lvl != "read"}
    dc.expect(
        c.put(
            f"/api/sharing/publication/{art_id}",
            json={"group_ids": list(levels), "levels": elevated, "confirm_broad_share": True},
        ),
        200,
    )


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
    already has a snapshot, otherwise wait for the window to pass and
    refresh then (a new query set can land inside the window of an older
    refresh)."""
    import time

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


def seed_finance(c, state, groups, sa) -> dict:
    art = upsert_artifact(
        c,
        state,
        T_FINANCE,
        {"html": pages.FINANCE_HTML, "queries": pages.FINANCE_QUERIES},
        {"visibility": "instance", "instance_audience": "shared", "comments_mode": "shared"},
    )
    share(c, art["id"], {groups["Finance"]: "read", groups["Leadership"]: "read"})
    data_settings(c, art["id"], data_mode="shared", data_identity_user_id=sa["id"], refresh_min_interval_s=60)
    refresh_shared(c, art["id"])
    return art


def seed_sales(c, state, groups) -> dict:
    art = upsert_artifact(
        c,
        state,
        T_SALES,
        {"html": pages.SALES_HTML, "queries": pages.SALES_QUERIES},
        {"visibility": "instance", "instance_audience": "shared"},
    )
    share(c, art["id"], {groups["Sales"]: "read", groups["Finance"]: "read"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    return art


def make_public(c, art: dict) -> None:
    if art.get("visibility") != "public":
        dc.expect(c.put(f"/api/artifacts/{art['id']}/visibility", json={"visibility": "public"}), 200)


def seed_public(c, state, groups) -> dict:
    art = upsert_artifact(
        c,
        state,
        T_PUBLIC,
        {"html": pages.PUBLIC_HTML, "queries": pages.PUBLIC_QUERIES},
        {"visibility": "public"},
    )
    make_public(c, art)
    # Also shared with Sales. Not needed to read a public link (alice reads
    # it with no grant, see LIFE_SITUATIONS.md, situation C), but it keeps
    # the artifact in Sales readers' "Shared with me" list.
    share(c, art["id"], {groups["Sales"]: "read"})
    data_settings(c, art["id"], data_mode="viewer", refresh_min_interval_s=60)
    return art


def seed_guest(c, state, groups) -> tuple[dict, str | None]:
    art = upsert_artifact(
        c,
        state,
        T_GUEST,
        {"markdown": pages.GUEST_MARKDOWN},
        {"visibility": "public", "comments_mode": "anyone"},
    )
    # Public, not instance: a browser guest's first request carries no
    # credential (the invitation lives in the URL fragment), so on an
    # instance-only artifact the reader host bounces it to the main-origin
    # sign-in before the page can read the fragment. See LIFE_SITUATIONS.md d.
    make_public(c, art)
    invitations = dc.expect(c.get(f"/api/artifacts/{art['id']}/invitations"), 200).get("data", [])
    live = [i for i in invitations if not i.get("revoked_at") and i.get("name") == "Demo guest reviewer"]
    link = state.get(f"guest_link:{art['id']}")
    # The remembered link must still point at an OPEN invitation: someone may
    # have revoked it while testing (the guide asks them to), and printing a
    # dead link is worse than minting a fresh one.
    stored_id = (link or "").split("#invite=", 1)[-1].split(".", 1)[0] if link else ""
    if not live or not link or stored_id not in {i["id"] for i in live}:
        for inv in live:  # the secret is shown once; mint a fresh one rather than print a stale link
            c.delete(f"/api/artifacts/{art['id']}/invitations/{inv['id']}")
        inv = dc.expect(
            c.post(
                f"/api/artifacts/{art['id']}/invitations",
                json={"name": "Demo guest reviewer", "may_propose": True},
            ),
            200,
            201,
        )
        link = inv.get("url") or f"{art['review_url']}#invite={inv['id']}.{inv['secret']}"
        state[f"guest_link:{art['id']}"] = link
    return art, link


def seed_analytics(c, state) -> tuple[dict, str]:
    art = upsert_artifact(
        c,
        state,
        T_ANALYTICS,
        {"html": pages.ANALYTICS_HTML},
        {"visibility": "instance", "instance_audience": "everyone", "comments_mode": "anyone"},
    )
    dc.expect(c.patch(f"/api/artifacts/{art['id']}", json={"readership_enabled": True}), 200)

    url = os.environ.get("DEMO_WEBHOOK_URL", "").strip()
    hooks = dc.expect(c.get(f"/api/artifacts/{art['id']}/webhooks"), 200).get("data", [])
    if url:
        if any(h.get("url") == url and h.get("active", True) for h in hooks):
            return art, f"webhook already registered for {url}"
        created = dc.expect(
            c.post(
                f"/api/artifacts/{art['id']}/webhooks",
                json={"url": url, "events": ["read", "version", "comment", "proposal"]},
            ),
            200,
            201,
        )
        return art, (
            f"webhook registered for {url}. Signing secret (shown once):\n"
            f"    export DEMO_WEBHOOK_SECRET='{created.get('secret')}'"
        )
    refused = c.post(
        f"/api/artifacts/{art['id']}/webhooks",
        json={"url": LOCAL_WEBHOOK_URL, "events": ["read", "version", "comment", "proposal"]},
    )
    if refused.status_code < 400:
        dc.die("the SSRF guard accepted a local http webhook URL - that is an app bug", refused)
    return art, (
        f"no DEMO_WEBHOOK_URL set, so the seed tried {LOCAL_WEBHOOK_URL} and the SSRF guard refused it "
        f"({refused.status_code}: {refused.text[:200]}). See README -> Webhooks for the HTTPS tunnel recipe."
    )


def seed_overshare(c, state, groups, sa) -> tuple[dict, list[str]]:
    """The board pack: live numbers under the service account, shared with
    exactly the account's audience, first refresh done. Then it tries the two
    changes the audience rule must refuse (a refused change never lands, so
    nothing needs undoing)."""
    art = upsert_artifact(
        c,
        state,
        T_OVERSHARE,
        {"html": pages.BOARD_HTML, "queries": pages.BOARD_QUERIES},
        {"visibility": "instance", "instance_audience": "shared"},
    )
    if art.get("visibility") != "instance":
        dc.expect(c.put(f"/api/artifacts/{art['id']}/visibility", json={"visibility": "instance"}), 200)
    share(c, art["id"], {groups["Finance"]: "read", groups["Leadership"]: "read"})
    data_settings(c, art["id"], data_mode="shared", data_identity_user_id=sa["id"], refresh_min_interval_s=60)
    refresh_shared(c, art["id"])
    lines = []
    r = c.put(
        f"/api/sharing/publication/{art['id']}",
        json={
            "group_ids": [groups["Finance"], groups["Sales"]],
            "levels": {},
            "confirm_broad_share": True,
        },
    )
    lines.append(f"share with Finance + Sales      -> {r.status_code} {r.text[:220]}")
    if r.status_code != 409:
        dc.die("expected 409 audience_exceeded when sharing to Sales", r)
    r = c.put(f"/api/artifacts/{art['id']}/visibility", json={"visibility": "public"})
    lines.append(f"make it public                  -> {r.status_code} {r.text[:220]}")
    if r.status_code != 409:
        dc.die("expected 409 audience_exceeded when making it public", r)
    return art, lines


_GUIDE_STUB = (
    "# Artifacts — life situations\n\n"
    "This first version holds only a title. The full step-by-step guide is version 2, "
    "so the guide itself has two versions to compare (section 2 of the guide).\n"
)


def seed_guide(c, state, rows: list[tuple[str, str, str, str]], links: dict[str, str]) -> dict:
    """Publish LIFE_SITUATIONS.md with the link table on top and every
    `{{PLACEHOLDER}}` filled with this stack's real links.

    Created as a one-line stub first: the guide's own links must be known
    before its text is rendered, and a stub v1 gives section 2 (compare
    versions) something to compare on a fresh stack."""
    art = find_artifact(c, T_GUIDE)
    if art is None:
        art = dc.expect(
            c.post(
                "/api/artifacts",
                json={
                    "title": T_GUIDE,
                    "markdown": _GUIDE_STUB,
                    "visibility": "instance",
                    "instance_audience": "everyone",
                    "comments_mode": "anyone",
                },
            ),
            200,
            201,
        )
    links = {**links, "GUIDE_PAGE": f"{dc.MAIN}/artifacts/{art['id']}", "GUIDE_READER": art["url"]}
    guide = (HERE / "LIFE_SITUATIONS.md").read_text()
    for key, value in links.items():
        guide = guide.replace("{{" + key + "}}", value)
    leftover = sorted(set(re.findall(r"\{\{([A-Z_]+)\}\}", guide)))
    if leftover:
        dc.die(f"LIFE_SITUATIONS.md uses placeholders the seed does not fill: {', '.join(leftover)}")
    table = [
        "## Your demo links",
        "",
        "| Situation | Artifact page | Reader link | Who opens it |",
        "|---|---|---|---|",
    ]
    for situation, page, reader, who in rows:
        table.append(f"| {situation} | [open]({page}) | [read]({reader}) | {who} |")
    markdown = "\n".join(table) + "\n\n" + guide
    # The `artifacts-guide` keyword is what the /artifacts landing's "Try it"
    # dialogs look for to link a walkthrough (app/web/router.py
    # `_ARTIFACTS_GUIDE_KEYWORD`).
    return upsert_artifact(
        c,
        state,
        T_GUIDE,
        {
            "markdown": markdown,
            "summary": "A step-by-step walkthrough of Artifacts on this demo stack, one life situation at a time.",
            "keywords": ["artifacts-guide", "demo", "walkthrough"],
        },
        {"visibility": "instance", "instance_audience": "everyone", "comments_mode": "anyone"},
    )


def main() -> None:
    c = dc.api()
    health = c.get("/api/health")
    if health.status_code != 200:
        dc.die(f"stack not reachable at {dc.MAIN} - is the Publications compose stack up?", health)
    state = load_state()

    print("Identity")
    groups = ensure_groups(c)
    ensure_users(c, groups)
    sa = ensure_service_account(c, groups)

    print("Data")
    ensure_data(c, groups)

    print("Artifacts")
    finance = seed_finance(c, state, groups, sa)
    step(f"a. {T_FINANCE}: shared mode under {SA_SLUG}, shared with Finance + Leadership, first refresh done")
    sales = seed_sales(c, state, groups)
    step(f"b. {T_SALES}: viewer mode, shared with Sales + Finance")
    public = seed_public(c, state, groups)
    step(f"c. {T_PUBLIC}: public link, viewer-mode panel")
    guest, guest_link = seed_guest(c, state, groups)
    step(f"d. {T_GUEST}: guest invitation with may_propose")
    analytics, hook_msg = seed_analytics(c, state)
    step(f"e. {T_ANALYTICS}: readership on; {hook_msg}")
    overshare, refusals = seed_overshare(c, state, groups, sa)
    step(f"f. {T_OVERSHARE}: board pack with live numbers (shared mode under {SA_SLUG}, first refresh done)")
    save_state(state)

    def page(a):
        return f"{dc.MAIN}/artifacts/{a['id']}"

    rows = [
        ("A. Finance dashboard", page(finance), finance["url"], "admin, alice (Finance); bob is kept out"),
        ("B. Sales rep view", page(sales), sales["url"], "bob, carol (own rows); alice (all)"),
        ("C. Public report", page(public), public["url"], "anonymous; bob (EU only); alice (all)"),
        ("D. Guest review", page(guest), guest_link or guest["review_url"], "a guest: the invitation link"),
        ("E. Access analytics + webhook", page(analytics), analytics["url"], "bob, carol; admin reads stats"),
        ("F. Over-sharing guard", page(overshare), overshare["url"], "admin, alice (Finance)"),
    ]
    links = {
        "A_PAGE": page(finance),
        "A_READER": finance["url"],
        "B_PAGE": page(sales),
        "B_READER": sales["url"],
        "C_PAGE": page(public),
        "C_READER": public["url"],
        "D_PAGE": page(guest),
        "D_GUEST_LINK": guest_link or guest["review_url"],
        "D_HEAD": str(guest.get("head_version") or 1),
        "D_SHARE": guest["url"].rstrip("/").rsplit("/", 1)[-1],
        "D_INVITE": (guest_link or "").split("#invite=", 1)[-1] or "<invitation>",
        "E_PAGE": page(analytics),
        "E_READER": analytics["url"],
        "F_PAGE": page(overshare),
        "F_READER": overshare["url"],
    }
    guide = seed_guide(c, state, rows, links)
    save_state(state)

    print("\nSituation F: the seed tried the two changes the audience rule must refuse (expected):")
    for line in refusals:
        print(f"  {line}")

    print("\nSummary")
    print(f"{'Situation':32} {'Who opens it':38} Links")
    for situation, pg, reader, who in rows + [
        ("Guide: life situations", page(guide), guide["url"], "anyone"),
    ]:
        print(f"{situation:32} {who:38} page:   {pg}")
        print(f"{'':32} {'':38} reader: {reader}")
    print(
        "\nReader links use https://hub.localhost (Caddy, self-signed: accept the certificate once)."
        "\nSign in as another user: README.md -> 'Signing in as a demo user'."
    )


if __name__ == "__main__":
    main()
