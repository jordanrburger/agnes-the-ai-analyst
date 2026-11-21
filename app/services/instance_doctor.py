"""New-instance deployment doctor — the server-side half of the deploy gate.

Eight checks, each of which silently failed on a real new-instance deployment
and cost hours of debugging. They are deliberately independent of startup
logs: the failures they catch end in a single ``logger.warning`` (or in no
signal at all), so the doctor re-derives every answer from the database, the
environment and a real page render.

- ``login-door`` — at least one auth provider is actually usable, not merely
  configured: a password holder exists, an OAuth provider probes available,
  or magic-link email has a transport. (The seed-admin path in
  ``app/main.py`` swallows every failure into one warning, so an instance
  can boot with zero ways to sign in.)
- ``email-delivery`` — the send path can genuinely deliver: flags the
  SendGrid-key-without-package trap (the ``sendgrid`` SDK is not a
  dependency of this project), the default ``noreply@example.com`` sender
  that relays silently drop, and — given a recipient — sends a real test
  message through the same ``_send_mail`` the login flows use.
- ``chat-grant`` — ``chat.enabled`` needs an explicit ``(group, chat, chat)``
  resource grant to be visible to ANYONE, admins included; god-mode
  deliberately does not surface the entry point (``_compute_can_chat``).
- ``agent-scope`` — every table-scoped agent profile has a non-empty
  resolved table authority (``resolve_agent_authority``); an empty result
  means the agent answers every data question with 403 "not in your stack".
- ``app-state-backend`` — since A1, fresh installs run app-state on Postgres
  (``side_car``/``cloud``); DuckDB is legacy-only for new deploys. Graded:
  an existing instance that predates the Postgres default (or was
  deliberately migrated back) reports ``warning`` — supported, informative,
  and non-fatal to the post-deploy gate; ``error`` fires only for a
  day-zero fresh install that came up on DuckDB despite both install
  paths defaulting to Postgres.
- ``branding`` — when ``instance.brand`` is customized, the *rendered* login
  page no longer shows a default title (the title reads ``instance.name``, a
  different knob, so setting brand alone leaves the default visible).
- ``support-mirror`` — the outbound issue-report mirror is either fully
  configured or deliberately absent, never half-set. An instance with a
  tracker URL and a secret but no ``AGNES_SUPPORT_CUTOVER_AT`` accepts
  reports, forwards none of them, and tells the reporters nothing is wrong
  (#2655) — which is exactly the class this registry exists for. Graded:
  nothing set at all is ``info``, because mirroring nowhere is what most
  instances want and a louder verdict there would mark the post-deploy
  smoke test on every one of them; half-set is ``warning``, never
  ``error``, which would fail that gate outright.
- ``issue-triage`` — while an issue triage rubric is on, the coordinators
  group behind its default responder still has active members; otherwise
  every report triage cannot place reaches nobody. ``info`` while it is off.

Check rows reuse the ``agnes diagnose`` vocabulary — ``{name, status,
audience, detail}`` with ``status ∈ {ok, warning, error, info}`` — so the
platform keeps one verdict format, not two. Every check is isolated: one
crashing resolver reports itself as an error row instead of killing the
report (same contract as ``app/services/admin_dashboard.py``).

Consumed by ``POST /api/admin/doctor/new-instance`` (``app/api/admin_doctor.py``),
``agnes admin doctor --new-instance`` and ``scripts/ops/post-deploy-smoke-test.sh``.
"""

import importlib.util
import logging
import os
import re
from collections.abc import Callable

logger = logging.getLogger(__name__)

_DEFAULT_SENDER = "noreply@example.com"

CHECK_NAMES = (
    "login-door",
    "email-delivery",
    "chat-grant",
    "agent-scope",
    "app-state-backend",
    "support-mirror",
    "issue-triage",
    "branding",
)

# Generic words a login-page title could carry regardless of who operates the
# instance — stripped before check_branding() decides whether anything
# operator-specific is actually left in a customized instance.name.
_BRANDING_FILLER_WORDS = frozenset(
    {
        "login",
        "agnes",
        "portal",
        "analyst",
        "analytics",
        "ai",
        "data",
        "instance",
        "app",
        "dashboard",
        "prod",
        "production",
        "dev",
        "staging",
        "test",
        "workspace",
        "harness",
    }
)


def _row(name: str, status: str, detail: str) -> dict:
    return {"name": name, "status": status, "audience": "operator", "detail": detail}


def check_login_door() -> dict:
    """At least one login door is genuinely usable — independent of logs."""
    from app.auth.provider_registry import probe_providers
    from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    offered = {p["name"] for p in probe_providers() if p["allowed"] and p["available"]}
    # The synthetic scheduler user is auto-added to Admin and may carry a
    # hash, but it cannot sign in interactively — mirror the /auth/bootstrap
    # lock and the C8 startup warning by excluding it.
    holders = [u for u in users_repo().list_all() if u.get("password_hash") and u.get("email") != SCHEDULER_USER_EMAIL]

    doors: list[str] = []
    if "password" in offered and holders:
        doors.append(f"password ({len(holders)} user(s) hold a password)")
    for oauth in ("google", "microsoft", "keboola", "sso"):
        if oauth in offered:
            doors.append(f"{oauth} OAuth")
    email_open = "email" in offered

    if doors:
        detail = "usable login door(s): " + ", ".join(doors)
        if email_open:
            detail += "; magic-link email is offered too (verify delivery via the email-delivery check)"
        return _row("login-door", "ok", detail)

    if email_open:
        return _row(
            "login-door",
            "warning",
            "the ONLY login door is magic-link email and its delivery is unverified — "
            "re-run with email_to to send a real test message before trusting it. "
            "Magic links are only minted for already-registered users.",
        )

    # No door at all. Say precisely how to open one: /auth/bootstrap is
    # reachable unauthenticated only while no (human) admin AND no password
    # holder exists; once the seed admin row exists, the fix is
    # SEED_ADMIN_PASSWORD or OAuth.
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    admin_members = user_group_members_repo().list_members_for_group(admin_group["id"]) if admin_group else []
    admin_exists = any(m.get("email") != SCHEDULER_USER_EMAIL for m in admin_members)
    if not admin_exists:
        hint = (
            "/auth/bootstrap is reachable UNAUTHENTICATED — claim the seed admin now "
            "(POST /auth/bootstrap with the seed email + a strong password) before exposing the URL."
        )
    else:
        hint = (
            "an admin row exists but holds no password, so /auth/bootstrap is already locked — "
            "set SEED_ADMIN_PASSWORD in the environment and recreate the app (it applies to a "
            "password-less seed admin on startup), or configure an OAuth provider "
            "(GOOGLE_CLIENT_ID/SECRET or MICROSOFT_*)."
        )
    extra = ""
    if "password" in offered and not holders:
        extra = "password sign-in is enabled but no user holds a password; "
    return _row("login-door", "error", f"NO usable login door — {extra}{hint}")


def check_email_delivery(email_to: str | None = None) -> dict:
    """The send path can really deliver — optionally proven with a real message.

    A 200 from the send endpoints proves nothing: the magic-link flow hides
    ``send_error`` behind an anti-enumeration message, and an SMTP relay can
    accept mail from an unverified sender and then drop it without a trace.
    """
    sendgrid_key = os.environ.get("SENDGRID_API_KEY")
    smtp_host = os.environ.get("SMTP_HOST")

    if sendgrid_key and importlib.util.find_spec("sendgrid") is None:
        return _row(
            "email-delivery",
            "error",
            "SENDGRID_API_KEY is set but the sendgrid python package is not installed in this "
            "image — the login page offers magic links while every send raises "
            "ModuleNotFoundError. Use the SMTP relay instead: SMTP_HOST=smtp.sendgrid.net, "
            "SMTP_USER=apikey, SMTP_PASSWORD=<the key>, SMTP_FROM=<verified sender>.",
        )
    if not sendgrid_key and not smtp_host:
        return _row(
            "email-delivery",
            "info",
            "no email transport configured (neither SMTP_HOST nor SENDGRID_API_KEY) — "
            "magic-link login, password resets and invite emails cannot send",
        )

    if sendgrid_key:
        transport = "sendgrid"
        sender_knob = "EMAIL_FROM_ADDRESS"
        sender = os.environ.get("EMAIL_FROM_ADDRESS", _DEFAULT_SENDER)
    else:
        transport = f"smtp ({smtp_host})"
        sender_knob = "SMTP_FROM"
        sender = os.environ.get("SMTP_FROM", _DEFAULT_SENDER)

    default_sender_note = (
        f"the sender defaults to {_DEFAULT_SENDER} — set {sender_knob}; relays commonly "
        "accept and then silently drop mail from an unverified sender"
    )

    if not email_to:
        if sender == _DEFAULT_SENDER:
            return _row(
                "email-delivery",
                "warning",
                f"email transport configured ({transport}) but {default_sender_note}. "
                "Pass email_to to send a real test message.",
            )
        return _row(
            "email-delivery",
            "info",
            f"email transport configured ({transport}, sender {sender}); delivery unverified — "
            "pass email_to to send a real test message",
        )

    # Same sender the login flows use — a bool, exceptions already logged.
    from app.auth.providers import password as password_provider

    accepted = password_provider._send_mail(
        email_to,
        "Deployment doctor test email",
        "This is a test message sent by the new-instance deployment doctor.\n"
        "If you are reading it, outbound email works on this instance.",
    )
    if not accepted:
        return _row(
            "email-delivery",
            "error",
            f"test email to {email_to} FAILED to send (transport {transport}) — the exception "
            "was logged server-side; check the app container logs for the smtplib/sendgrid error",
        )
    detail = (
        f"test email accepted for delivery to {email_to} via {transport}, sender {sender} — "
        "now confirm it actually arrived; acceptance by the relay is not delivery"
    )
    if sender == _DEFAULT_SENDER:
        return _row("email-delivery", "warning", f"{detail}. Also: {default_sender_note}.")
    return _row("email-delivery", "ok", detail)


def check_chat_grant(app) -> dict:
    """``chat.enabled`` implies an explicit ``(group, chat, chat)`` grant."""
    chat_config = getattr(app.state, "chat_config", None)
    if chat_config is None or not getattr(chat_config, "enabled", False):
        return _row("chat-grant", "info", "chat is disabled (chat.enabled) — nothing to verify")

    from app.auth.group_sources import group_labels
    from src.repositories import resource_grants_repo

    grants = resource_grants_repo().list_all(resource_type="chat")
    holders = sorted(
        set(group_labels.labels_for(g["group_name"] for g in grants if g.get("resource_id") == "chat").values())
    )
    if holders:
        return _row("chat-grant", "ok", "chat is granted to group(s): " + ", ".join(holders))
    return _row(
        "chat-grant",
        "error",
        "chat.enabled is on but NO (group, chat, chat) resource grant exists — the chat entry "
        "point is invisible to every user INCLUDING admins (god-mode deliberately does not "
        "surface it). Fix: `agnes admin grant create <group> chat chat` or /admin/access.",
    )


def check_agent_scope() -> dict:
    """Every table-scoped agent has a non-empty resolved table authority."""
    from src.agent_scope_intersection import resolve_agent_authority
    from src.repositories import agents_repo

    repo = agents_repo()
    broken: list[str] = []
    checked = 0
    for agent in repo.list():
        if agent.get("tables_mode") != "selected":
            continue
        scoped = {i["item_id"] for i in repo.get_scope(agent["id"]) if i.get("item_type") == "table"}
        if not scoped:
            # An empty allowlist is a deliberate "no tables", not a misconfig.
            continue
        checked += 1
        intersection = resolve_agent_authority(agent["id"]).get("table", frozenset())
        if not intersection:
            label = agent.get("slug") or agent.get("name") or agent["id"]
            broken.append(f"{label} (owner {agent['owner_user_id']}, {len(scoped)} scoped table(s))")
    if broken:
        return _row(
            "agent-scope",
            "error",
            f"{len(broken)} agent(s) have an EMPTY resolved table authority and will answer every "
            f'data question with 403 "not in your stack": {"; ".join(broken)}. Fix: grant the '
            "scoped tables as per-table resource grants "
            "(`agnes admin grant create <group> table <table_id>`) to a group the granter belongs "
            "to — data-package membership alone does not satisfy the agent's resolved authority.",
        )
    if checked == 0:
        return _row("agent-scope", "info", "no table-scoped agent profiles to verify")
    return _row("agent-scope", "ok", f"{checked} table-scoped agent(s) verified — resolved table authority non-empty")


async def check_branding(app) -> dict:
    """Renders the real ``/login`` page and flags a title that still reads as
    a generic default — the state that leaves an install agent with no
    operator identity to verify (#2329) and stalls the install outright.

    Previously gated on ``instance.brand`` being customized before checking
    at all, but the title this inspects reads ``instance.name`` — a
    different knob — so an instance that customized *neither* (precisely the
    state that produces the failure) was never checked. Runs unconditionally
    now; the title check itself is what decides ok/error.
    """
    # Render the REAL page through the full stack — the failure this catches
    # is precisely "the config is unset and the page shows the default".
    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/login")
    if resp.status_code != 200:
        return _row("branding", "error", f"could not render /login to verify branding (HTTP {resp.status_code})")

    match = re.search(r"<title>(.*?)</title>", resp.text, re.DOTALL)
    title = match.group(1).strip() if match else ""
    leaked = [d for d in ("AI Harness", "Data Analyst Portal") if d in title]
    # Beyond the two known defaults: strip the product word "Agnes" and a
    # short stoplist of generic filler words (the kind of word every
    # deployment's title could plausibly carry regardless of who operates
    # it), and see if anything operator-specific is left. Neither a bare
    # "Agnes" nor "Agnes Portal" leaves anything — both are the same
    # unattributed-impersonation-risk state as the two defaults above,
    # despite the second one technically being a "customized" instance.name.
    # "Acme Agnes Portal" leaves "Acme", which is exactly the identity this
    # check exists to require, so it passes.
    # [^\W_]+ (Unicode "letter/digit" without underscore) rather than
    # [A-Za-z0-9]+ — a non-Latin operator name (e.g. "Login - 日本語データ分析")
    # must not have every identifying character discarded before the
    # filler-word check runs. Plain \w+ would fix that but also treats a
    # run of underscores as an identifying "word", passing a name that is
    # really just punctuation.
    _, separator, operator_part = title.partition(" — ")
    identity = re.sub(r"(?i)\b(?:sign|log)[\s_-]*in\b", " ", operator_part if separator else title)
    remainder = [w for w in re.findall(r"[^\W_]+", identity) if w.lower() not in _BRANDING_FILLER_WORDS]
    if not remainder:
        leaked.append("Agnes")
    if leaked or not title:
        return _row(
            "branding",
            "error",
            f"the rendered login page title is {title!r} — still a generic default with no operator "
            "identity. Set instance.brand or instance.name (either now carries into the title) "
            "in instance.yaml: an install agent verifying this instance before trusting "
            "it treats an unattributed login page as impersonation risk and may refuse to proceed.",
        )
    return _row("branding", "ok", f"login page title renders as {title!r}")


def check_app_state_backend() -> dict:
    """Since A1, fresh installs run app-state on Postgres — DuckDB is
    legacy-only for NEW deploys. A DuckDB verdict is therefore graded, not
    flat: an instance that predates the Postgres default — or was
    deliberately migrated back (PG → DuckDB is a supported state-machine
    transition) — is a fully supported legacy state and reports ``warning``;
    ``error`` is reserved for the one state A1's contract genuinely forbids,
    a day-zero fresh install that somehow came up on DuckDB anyway (both
    install paths default to Postgres: the VM startup script seeds
    ``backend: side_car`` and ``config/.env.template`` composes
    ``docker-compose.postgres.yml``). The grading matters operationally:
    ``scripts/ops/post-deploy-smoke-test.sh`` maps any ``error`` row to a
    FAIL of the whole post-deploy gate, so a flat error here would fail
    every existing DuckDB instance's upgrade — a fleet-wide regression, not
    a doctor hint. Legacy detection: :func:`_duckdb_predates_pg_default`.

    Uses ``use_pg()`` (src/repositories/__init__.py) rather than reading
    ``instance.yaml::database.backend`` directly: ``use_pg()`` also honors
    the ``DATABASE_URL``/``AGNES_DB_URL`` env-var fallback, which is how
    self-hosted-managed-Postgres deployments and the local/CI
    ``docker-compose.postgres.yml`` overlay both activate Postgres WITHOUT
    ever writing an ``instance.yaml`` — reading the raw persisted enum alone
    would misreport those as legacy DuckDB.
    """
    from app.instance_config import get_database_config
    from src.repositories import use_pg

    if use_pg():
        backend = get_database_config()["backend"]
        return _row("app-state-backend", "ok", f"app-state backend is Postgres (persisted backend={backend!r})")
    if _duckdb_predates_pg_default():
        return _row(
            "app-state-backend",
            "warning",
            "app-state backend is DuckDB — a supported legacy state for instances that "
            "predate the Postgres default (or were deliberately migrated back). Fresh "
            "installs run Postgres since A1; see docs/DEPLOYMENT.md for the "
            "DuckDB → Postgres migration path.",
        )
    return _row(
        "app-state-backend",
        "error",
        "app-state backend is DuckDB on what looks like a day-zero fresh install "
        "(no persisted database state, no non-system users) — fresh installs must come "
        "up on Postgres (the VM startup script seeds backend=side_car; the Docker "
        "default composes docker-compose.postgres.yml — see docs/QUICKSTART.md). "
        "Something bypassed both defaults.",
    )


def _duckdb_predates_pg_default() -> bool:
    """Does this DuckDB verdict belong to a legacy (pre-A1) instance?

    Mirrors the install path's own fresh-install marker: the VM startup
    script seeds day-zero state only when ``instance.yaml`` does not exist,
    so a persisted overlay means the state predates A1's ``side_car`` seed
    (the pre-A1 script wrote ``backend: duckdb``) or was operator-chosen via
    the state machine. With no persisted state at all (the zero-config
    fallback), fall back to evidence of prior service: a non-system user in
    the users table means the instance was already running before this check
    — it did not just materialize on the wrong backend. (The synthetic
    scheduler user is excluded because it is auto-seeded at boot, same as in
    ``check_login_door``.)
    """
    import src.db_state_machine as _sm
    from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
    from src.repositories import users_repo

    if _sm._overlay_path().exists():
        # use_pg() returned False, so an existing overlay necessarily reads
        # as DuckDB — a persisted legacy or deliberately-migrated state.
        return True
    return any(u.get("email") != SCHEDULER_USER_EMAIL for u in users_repo().list_all())


def check_support_mirror() -> dict:
    """The outbound issue-report mirror is whole, or deliberately absent.

    The verdict is ``support_config.outbound_status()`` — shared with the
    support bundle rather than graded again here, so a bundle and a deploy
    gate reading one instance cannot disagree. Only the wording is this
    check's own.

    Three states, and the middle one is the whole point. An instance with
    every ``AGNES_SUPPORT_*`` outbound setting in place mirrors; an instance
    with none of them set has chosen not to and is reported ``info``, the
    same vocabulary ``chat-grant`` and ``email-delivery`` use for a feature
    nobody turned on. Between them sits the state from #2655: part of the
    configuration present, nothing sent, and every surface silent about it.

    ``warning``, never ``error``, for that middle state.
    ``scripts/ops/post-deploy-smoke-test.sh`` maps an ``error`` row to a FAIL
    of the whole post-deploy gate, and a half-configured mirror does not stop
    an instance serving anybody — it loses reports, which is worth a mark on
    the deploy and not a red one.

    The inbound half is reported alongside rather than graded: a push secret
    without an outbound mirror is a legitimate receive-only instance
    (:func:`support_config.configured`), so it cannot decide this verdict —
    but an operator reading a half-set outbound gap wants to know whether
    the other direction is live.
    """
    from app import support_config

    gap = support_config.outbound_gap()
    status = support_config.outbound_status(gap)
    inbound = "inbound changes ARE accepted" if support_config.configured() else "inbound changes are not accepted"
    if support_config.pull_can_run():
        inbound = "inbound changes are pulled from the tracker"
    if status == "ok":
        return _row("support-mirror", "ok", f"the outbound issue-report mirror is fully configured; {inbound}")
    if status == "info":
        return _row(
            "support-mirror",
            "info",
            "no outbound issue-report mirror configured "
            f"(none of {', '.join(support_config.OUTBOUND_ENV_NAMES)}) — reports stay on this "
            f"instance and nothing is forwarded, which is the default; {inbound}",
        )
    missing = "; ".join(f"{name} ({why})" for name, why in gap)
    return _row(
        "support-mirror",
        status,
        "the outbound issue-report mirror is PART configured, so reports are accepted, none of "
        "them reaches a tracker, and the reporters are told nothing is wrong. Not set, or set to "
        f"something unusable: {missing}. Set the rest, or unset the others to mirror nowhere "
        f"deliberately; {inbound}.",
    )


TRIAGE_HEALTH_WINDOW_DAYS = 7
TRIAGE_HEALTH_MIN_REPORTS = 10
TRIAGE_HEALTH_MAX_MISSED_RATE = 0.5


def check_issue_triage() -> dict:
    from src.issue_triage import (
        MOVE_FAILED,
        MOVE_UNSURE,
        active_member_count,
        default_group_id,
        load_rubric,
        triage_on,
    )
    from src.repositories import RequiresPostgresBackend, issue_triage_repo

    if not triage_on():
        return _row("issue-triage", "info", "issue triage is switched off; reports go to the support tracker as before")
    try:
        rubric = load_rubric()
    except RequiresPostgresBackend:
        return _row("issue-triage", "info", "issue triage needs the Postgres app-state backend")
    if not rubric.enabled:
        return _row("issue-triage", "info", "no issue triage rubric is on; reports go to the support tracker as before")
    group_id = default_group_id(rubric)
    if rubric.coordinators_group_id and group_id != rubric.coordinators_group_id:
        return _row(
            "issue-triage",
            "warning",
            "the coordinators group named in the issue triage rubric is gone, so the default responder is the "
            "Admin group. Name another group with `agnes admin issue rubric set`.",
        )
    if active_member_count(group_id) == 0:
        return _row(
            "issue-triage",
            "warning",
            "the coordinators group behind the default responder has no active members, so issue reports that "
            "triage cannot place, and reports withheld from outside services, reach nobody. Add a member, or name "
            "another group with `agnes admin issue rubric set`.",
        )
    if not rubric.responders:
        return _row(
            "issue-triage",
            "warning",
            "the issue triage rubric names no responder, so every report goes to the coordinators without being "
            "triaged. Add responders with `agnes admin issue rubric set`.",
        )
    moves = issue_triage_repo().count_triage_moves(within_seconds=TRIAGE_HEALTH_WINDOW_DAYS * 86400)
    total = sum(moves.values())
    missed = moves.get(MOVE_UNSURE, 0) + moves.get(MOVE_FAILED, 0)
    if total >= TRIAGE_HEALTH_MIN_REPORTS and missed / total > TRIAGE_HEALTH_MAX_MISSED_RATE:
        return _row(
            "issue-triage",
            "warning",
            f"issue triage was unsure of or failed on {missed} of the {total} reports it triaged in the last "
            f"{TRIAGE_HEALTH_WINDOW_DAYS} days, so they went to the coordinators. Check the worker log for failures, "
            "the rubric's responder descriptions, and `issue_triage.confidence_threshold`.",
        )
    return _row("issue-triage", "ok", "issue triage is on and its coordinators group has active members")


def _isolated(name: str, fn: Callable[[], dict]) -> dict:
    """Run one check; a crashing resolver reports itself instead of dying."""
    try:
        return fn()
    except Exception as e:
        logger.exception("new-instance doctor check %s crashed", name)
        return _row(name, "error", f"check crashed: {e}")


def aggregate_status(checks: list[dict]) -> str:
    statuses = {c["status"] for c in checks}
    if "error" in statuses:
        return "error"
    if "warning" in statuses:
        return "warning"
    return "ok"


async def run_new_instance_doctor(app, email_to: str | None = None) -> dict:
    """All eight checks, blocking work off the event loop, one report."""
    from anyio import to_thread

    checks: list[dict] = []
    sync_checks: list[tuple[str, Callable[[], dict]]] = [
        ("login-door", check_login_door),
        ("email-delivery", lambda: check_email_delivery(email_to)),
        ("chat-grant", lambda: check_chat_grant(app)),
        ("agent-scope", check_agent_scope),
        ("app-state-backend", check_app_state_backend),
        ("support-mirror", check_support_mirror),
        ("issue-triage", check_issue_triage),
    ]
    for name, fn in sync_checks:
        checks.append(await to_thread.run_sync(_isolated, name, fn))
    try:
        checks.append(await check_branding(app))
    except Exception as e:
        logger.exception("new-instance doctor check branding crashed")
        checks.append(_row("branding", "error", f"check crashed: {e}"))
    return {"status": aggregate_status(checks), "checks": checks}
