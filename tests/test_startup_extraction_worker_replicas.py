"""``extraction_worker_replicas`` (TCRD-296 gap #76): the customer-instance
module's Terraform → startup-script plumbing for running more than one
``extraction-worker`` compose replica, and the Postgres side-car sizing that
has to grow with it.

Live finding: an operator ran ``docker compose up -d --scale
extraction-worker=6`` by hand on a 64-vCPU/252 GiB VM to keep up with a
facts-extraction backlog. Nothing in Terraform remembered that scale — the
next recreate silently dropped back to one — and six replicas each sizing a
Postgres connection pool from the SAME per-process runtime hint
(``src/db_pg.py::_extraction_worker_pool_size_hint``, designed for ONE
replica) exhausted the side-car's stock 100-connection cap ("FATAL: sorry,
too many clients already").

``tests/test_startup_vm_sizing.py`` covers the pure-bash sizing arithmetic
(``agnes_pg_max_connections`` and friends) and ``tests/test_infra_vm_sizing_
plumbing.py`` covers the compose overlay's ``max_connections`` flag;
``tests/test_extraction_overlay_compose_merge.py`` covers the merged
compose config's pool-env shape. This file pins the Terraform variable
declarations, the ``main.tf`` forwarding, and — the part a static grep on
one call site would miss — that EVERY ``docker compose up`` that could
recreate the extraction-worker service threads the same ``--scale``, so a
routine recreate (boot sequence, agnes-auto-upgrade tick) cannot silently
collapse a multi-replica lane back to one container.
"""

import re
from pathlib import Path

MODULE = Path("infra/modules/customer-instance")
TPL = MODULE / "startup-script.sh.tpl"
AUTO_UPGRADE = Path("scripts/ops/agnes-auto-upgrade.sh")


def test_tolerant_bring_up_carries_the_scale_flag():
    tpl = TPL.read_text()
    assert (
        "docker compose $COMPOSE_PROFILES_ARG up -d --scale "
        '"extraction-worker=$RESOLVED_EXTRACTION_WORKER_REPLICAS" extraction-worker'
    ) in tpl


def test_startup_script_has_exactly_one_unscaled_bare_up():
    """The startup script's boot-sequence bare `up -d` (the strict phase, in
    the retry loop) deliberately runs with BOTH the kai and extraction
    overlays stripped from COMPOSE_FILE (see the `%{ if kai_agent_enabled ~}`
    / `%{ if extraction_worker_enabled ~}` suffix-strips right above it —
    covered by test_startup_extraction_lane_toggle.py::
    test_kai_overlay_stays_the_compose_file_suffix), so extraction-worker is
    not part of that resolved compose config at all and --scale would error
    "no such service" if it carried one. The ONLY site that (re)creates
    extraction-worker itself is the targeted tolerant-phase bring-up,
    asserted separately above — and it must be the SOLE occurrence of a bare
    `up -d` that touches the extraction overlay."""
    tpl = TPL.read_text()
    # A TRULY bare `docker compose $COMPOSE_PROFILES_ARG up -d` — nothing
    # (no service name, no --scale) between it and the next `;`/line-
    # continuation/end of line. Every OTHER `up -d $COMPOSE_PROFILES_ARG`
    # occurrence in this file names a specific service (redis,
    # extraction-worker, kai-agent), so this pattern matches only the
    # strict-phase retry loop.
    matches = re.findall(r"docker compose \$COMPOSE_PROFILES_ARG up -d[ \t]*(?=;|\\|$)", tpl, re.M)
    assert len(matches) == 1, (
        f"expected exactly one unscaled bare `up -d` (the strict-phase retry loop, overlays "
        f"already stripped before it — see test_kai_overlay_stays_the_compose_file_suffix), "
        f"found {len(matches)}"
    )


def test_auto_upgrade_every_bare_up_carries_the_scale():
    """agnes-auto-upgrade.sh's recreate path (drift-gated, runs on the
    recurring 5-min tick) has THREE bare `up -d` call sites (base stack /
    kai-restored / non-kai else-branch) — unlike the startup script's strict
    phase, none of these strip the extraction overlay out of COMPOSE_FILE,
    so all three would otherwise silently collapse a multi-replica
    extraction lane back to one container on the very next tick after a
    routine image or config drift recreate."""
    body = AUTO_UPGRADE.read_text()
    scaled = 'up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"}'
    assert body.count(scaled) == 3, (
        f"expected 3 bare `up -d` sites carrying --scale threading, found {body.count(scaled)}"
    )
    # No OTHER bare (no trailing service name) `up -d ...` site lacking it.
    unscaled_bare = re.findall(
        r"docker compose \$\{PROFILE_ARGS\[@\]\+\"\$\{PROFILE_ARGS\[@\]\}\"\} up -d(?!\s*\$\{SCALE_ARGS)[ \t]*(?:\\)?\s*$",
        body,
        re.M,
    )
    assert not unscaled_bare, f"bare up -d missing --scale threading: {unscaled_bare!r}"


def test_auto_upgrade_reads_the_replica_count_and_gates_on_the_overlay():
    body = AUTO_UPGRADE.read_text()
    assert 'EXTRACTION_WORKER_REPLICAS="$(_env_get AGNES_EXTRACTION_WORKER_REPLICAS)"' in body
    assert "SCALE_ARGS=()" in body
    assert (
        'if [[ ":$COMPOSE_FILE:" == *":docker-compose.extraction.yml:"* ]]; then\n'
        '    SCALE_ARGS=( --scale "extraction-worker=${EXTRACTION_WORKER_REPLICAS:-1}" )'
    ) in body
