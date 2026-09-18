"""Seed one agent per state the /chat landing can resolve.

The landing renders a different, deliberate composition for each way an agent
can succeed or fail to reach its data. Most of those states need a specific
shape of registry row to exist at all — a package holding nothing, a source
with no credential, a scope pointing at something deleted — so reviewing or
demoing them on a normal instance means hand-building eight fixtures first.
This does that in one command.

Everything it creates goes through the repository factories, so it seeds the
active backend (DuckDB or Postgres) rather than one of them, and everything is
named ``sm-*`` and deleted first, so re-running converges rather than
accumulating.

States produced, and what each one is built from:

    ready         a package with tables, a readable source, authored questions
    unauthored    the same, minus the authored questions
    scope_empty   a package holding no tables at all
    scope_gone    a scope naming an id that no longer resolves
    all_blocked   a package pinned to a source with no credential
    all_revoked   a package with no grant to any of the owner's groups, which
                  an admin can still see and their agent cannot inherit
    scope_opaque  an agent narrowed to raw tables, which this surface cannot name
    (scale)       25 packages, authored questions only on the last, which is
                  what the resolution cap has to be above

NOT a test fixture — the landing's own tests build their state over fakes
(`tests/test_chat_landing_states.py`). This is for looking at the real page.

Usage:
    python scripts/seed_chat_landing_states.py [--owner-email you@example.com] [--yes]

The owner defaults to the instance's first admin, because the agent switcher
only offers agents the caller owns.

REFUSES to run outside ``LOCAL_DEV_MODE`` unless ``--yes`` is passed: it writes
agents into whatever instance ``DATA_DIR`` points at, and a misfired run would
put "Pricing Lab" and "Archived Reporting" into a real admin's switcher.
"""

from __future__ import annotations

import argparse
import json
import uuid
from typing import Optional

from src.repositories import (
    agents_repo,
    data_packages_repo,
    resource_grants_repo,
    source_connections_repo,
    table_registry_repo,
    use_pg,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)

PREFIX = "sm-"
BLOCKED_CONN = "sm-conn-support"
BLOCKED_TABLE = "sm_support_tickets"
READY_TABLE = "sm_revenue_invoices"


def _owner_id(email: Optional[str]) -> str:
    if email:
        row = users_repo().get_by_email_ci(email)
        if row:
            return row["id"]
        raise SystemExit(f"no user with email {email!r}")
    grp = user_groups_repo().get_by_name("Admin")
    members = user_group_members_repo().list_members_for_group(grp["id"]) if grp else []
    if not members:
        raise SystemExit("no Admin member to own the agents — pass --owner-email")
    return members[0]["id"]


def _everyone_id() -> str:
    grp = user_groups_repo().get_by_name("Everyone")
    if not grp:
        raise SystemExit("no Everyone group — is this a seeded instance?")
    return grp["id"]


#: The wipe, as (statement, params) with named parameters. Raw SQL: deleting a
#: seed fixture by name prefix is not an operation any repository offers, and
#: should not be. HARD deletes on purpose — `agents.soft_delete` leaves a
#: tombstone that holds the (owner, slug) UNIQUE, so a re-run would collide.
_WIPE = (
    ("DELETE FROM agents WHERE slug LIKE :agents", {"agents": PREFIX + "%"}),
    (
        "DELETE FROM data_package_tables WHERE package_id IN (SELECT id FROM data_packages WHERE slug LIKE :pkgs)",
        {"pkgs": PREFIX + "%"},
    ),
    (
        (
            "DELETE FROM resource_grants WHERE resource_type = 'data_package' "
            "AND resource_id IN (SELECT id FROM data_packages WHERE slug LIKE :pkgs)"
        ),
        {"pkgs": PREFIX + "%"},
    ),
    ("DELETE FROM data_packages WHERE slug LIKE :pkgs", {"pkgs": PREFIX + "%"}),
    ("DELETE FROM table_registry WHERE id LIKE 'sm\\_%' ESCAPE '\\'", {}),
    ("DELETE FROM source_connections WHERE id LIKE :conns", {"conns": PREFIX + "conn-%"}),
)


def _wipe() -> None:
    """Drop whatever a previous run made, on whichever backend is active.

    `get_system_db()` RAISES on a Postgres instance (the system state lives in
    Postgres there, and opening the DuckDB file would create a stale one), so
    the statements go through the Postgres engine under `use_pg()` and through
    the system DuckDB otherwise. Same SQL, two drivers.
    """
    if use_pg():
        import sqlalchemy as sa

        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            for stmt, params in _WIPE:
                conn.execute(sa.text(stmt), params)
        return
    from src.db import get_system_db

    conn = get_system_db()
    for stmt, params in _WIPE:
        conn.execute(stmt.replace(":", "$"), params)  # DuckDB spells a named parameter `$name`


def _package(owner: str, everyone: str, slug: str, name: str, *, tables=(), questions=None, grant=True) -> str:
    repo = data_packages_repo()
    pkg_id = repo.create(
        name=name,
        slug=slug,
        description=f"{name} — chat-landing state fixture",
        icon=None,
        color=None,
        created_by=owner,
        example_questions=list(questions or []) or None,
    )
    for t in tables:
        repo.add_table(pkg_id, t, added_by=owner)
    if grant:
        resource_grants_repo().create(everyone, "data_package", pkg_id, assigned_by=owner)
    return pkg_id


def _agent(owner: str, slug: str, name: str, role: str, knowledge, *, tables_mode="all") -> None:
    agents_repo().create(
        id="agt_sm" + uuid.uuid4().hex[:10],
        owner_user_id=owner,
        name=name,
        slug=slug,
        description=role,
        role=role,
        tables_mode=tables_mode,
        knowledge=json.dumps(list(knowledge)),
        # The switcher only offers agents whose status is `ready` — a draft is
        # unfinished by its author's own say-so.
        status="ready",
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--owner-email", default=None, help="who owns the seeded agents (default: the first Admin)")
    ap.add_argument("--yes", action="store_true", help="seed even though LOCAL_DEV_MODE is not set")
    args = ap.parse_args()

    from app.auth.dependencies import is_local_dev_mode

    if not is_local_dev_mode() and not args.yes:
        raise SystemExit(
            "refusing: LOCAL_DEV_MODE is not set and this writes agents into the active instance — "
            "pass --yes if you really mean this one"
        )

    owner = _owner_id(args.owner_email)
    everyone = _everyone_id()
    _wipe()

    tables = table_registry_repo()
    # A source with NEITHER a vault secret nor a token_env holding a value
    # cannot authenticate, which is exactly what `all_blocked` reports.
    source_connections_repo().create(
        id=BLOCKED_CONN, name="Support Ops", source_type="keboola", config={}, created_by=owner
    )
    tables.register(
        id=BLOCKED_TABLE,
        name="support_tickets",
        source_type="keboola",
        bucket="in.c-support",
        source_table="support_tickets",
        registered_by=owner,
        connection_id=BLOCKED_CONN,
        description="Support tickets — fixture for the degraded-source state.",
    )
    # No connection_id: nothing to authenticate against, so readiness passes.
    tables.register(
        id=READY_TABLE,
        name="sm_revenue_invoices",
        source_type="keboola",
        bucket="in.c-revenue",
        source_table="revenue_invoices",
        registered_by=owner,
        description="Invoices — fixture for the readable states.",
    )

    good = _package(
        owner,
        everyone,
        PREFIX + "revenue",
        "Revenue Core (fixture)",
        tables=[READY_TABLE],
        questions=["What was net revenue retention last quarter?", "Which accounts churned last quarter?"],
    )
    bare = _package(owner, everyone, PREFIX + "evals", "Benchmark Results", tables=[READY_TABLE])
    empty = _package(owner, everyone, PREFIX + "pricing", "Pricing Experiments")
    blocked = _package(
        owner,
        everyone,
        PREFIX + "support-ops",
        "Support Ops",
        tables=[BLOCKED_TABLE],
        questions=["How many tickets were reopened last month?"],
    )
    # NO grant: an admin still sees it through god mode, and their agent cannot
    # inherit it, which is the "can't reach X though you can" sentence.
    uninheritable = _package(
        owner,
        everyone,
        PREFIX + "usage",
        "Usage Analytics",
        tables=[READY_TABLE],
        questions=["How many sessions ran last week?"],
        grant=False,
    )

    _agent(owner, PREFIX + "revenue-desk", "Revenue Desk", "Revenue reporting", [good])
    _agent(owner, PREFIX + "eval-explorer", "Eval Explorer", "Benchmark results", [bare])
    _agent(owner, PREFIX + "pricing-lab", "Pricing Lab", "Pricing analysis", [empty])
    _agent(owner, PREFIX + "archived-reporting", "Archived Reporting", "Retired reports", ["pkg_thisdoesnotexist"])
    _agent(owner, PREFIX + "support-insights", "Support Insights", "Support analytics", [blocked])
    _agent(owner, PREFIX + "inherit-gap", "Inherit Gap", "Usage analytics", [uninheritable])
    _agent(owner, PREFIX + "narrow-bench", "Narrow Bench", "Narrowed to raw tables", [], tables_mode="selected")

    scale = [
        _package(
            owner,
            everyone,
            f"{PREFIX}scale-{i:02d}",
            f"Scale Bucket {i:02d}",
            tables=[READY_TABLE],
            questions=["The only authored question, on the last bucket"] if i == 25 else None,
        )
        for i in range(1, 26)
    ]
    _agent(owner, PREFIX + "scale-lab", "Scale Lab", "Twenty-five packages", scale)

    print("seeded 8 chat-landing state agents (owner=%s); open /chat and use the switcher" % owner)


if __name__ == "__main__":
    main()
