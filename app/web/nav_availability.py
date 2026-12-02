from __future__ import annotations

import logging
from typing import Any

from app.instance_config import get_company_decisions_enabled, get_onboarding_enabled

logger = logging.getLogger(__name__)


def notifications_nav_enabled(user: dict | None) -> bool:
    if not user:
        return False
    from src.repositories import use_pg

    return use_pg()


def personal_agent_nav_enabled(user: dict | None) -> bool:
    from src.personal_agent.audience import personal_agent_eligible
    from src.repositories import use_pg

    if not isinstance(user, dict) or not (artifacts_nav_enabled() and use_pg()):
        return False
    try:
        return personal_agent_eligible(str(user["id"]))
    except Exception:
        logger.warning("personal agent nav visibility could not be resolved", exc_info=True)
        return False


def agent_conversations_nav_enabled(user: dict | None) -> bool:
    from app.chat.agent_conversations import conversations_enabled
    from app.instance_config import get_agent_profiles_enabled
    from src.repositories import use_pg

    if not isinstance(user, dict) or not (get_agent_profiles_enabled() and use_pg()):
        return False
    try:
        return conversations_enabled()
    except Exception:
        logger.warning("agent conversations visibility could not be resolved", exc_info=True)
        return False


def agent_topics_nav_enabled(user: dict | None) -> bool:
    from app.chat.agent_conversations import topics_enabled

    if not agent_conversations_nav_enabled(user):
        return False
    try:
        return topics_enabled()
    except Exception:
        logger.warning("agent topics visibility could not be resolved", exc_info=True)
        return False


def chat_channels_nav_enabled(user: dict | None) -> bool:
    from src.chat_channels.config import channels_enabled

    if not agent_conversations_nav_enabled(user):
        return False
    try:
        return channels_enabled()
    except Exception:
        logger.warning("chat channels visibility could not be resolved", exc_info=True)
        return False


def personal_agent_conversation_agent_id(user: dict | None) -> str | None:
    from src.repositories import personal_agents_repo

    if not agent_conversations_nav_enabled(user) or not personal_agent_nav_enabled(user):
        return None
    try:
        binding = personal_agents_repo().get(str(user["id"]))
    except Exception:
        logger.warning("personal agent conversation target could not be resolved", exc_info=True)
        return None
    if binding is None or binding.get("state") != "active":
        return None
    return str(binding["agent_id"])


def artifacts_nav_enabled() -> bool:
    """Whether the "Artifacts" rail entry should render (plan Task 11).

    Same read-live-not-cached rule as `app.library_page.data_apps_nav_enabled`: an
    admin flipping `artifacts.enabled` via /admin/server-config or the
    env var takes effect without a process restart, and the three
    `/artifacts*` page routes redirect to `/` on the same condition —
    this only decides whether the ENTRY POINT is drawn.
    """
    try:
        from app.instance_config import artifacts_config

        return bool(artifacts_config().get("enabled"))
    except Exception:
        return False


def chat_user_memory_nav_enabled(user: dict | None) -> bool:
    from app.chat.user_memory import user_memory_page_visible

    return user_memory_page_visible(user, resync=False)


def issue_reporting_available() -> bool:
    """Whether the "Report a problem" rail/user-menu entry and dialog should
    render.

    Off by default (TCRD-396): the feature shipped ahead of an agreed support
    channel and was never finished, so it went out to every instance with no
    way to withhold it. `issue_reports` (the switch, `app/switches.py`)
    follows the same shape as `news` /
    `store_moderation` / the other admin-cleanup switches: OFF everywhere
    until an admin opts an instance in via `/admin/server-config`, live, no
    restart. Issue reports (``issue_reports``/``issue_comments``, the TABLES)
    remain a Postgres-only pair (A3 PG-first ratchet) underneath — both
    conditions must hold, so a DuckDB-backed instance still shows no button
    even if it opts in."""
    from app.switches import switch_value
    from src.repositories import use_pg

    try:
        pg = bool(use_pg())
    except Exception:
        pg = False
    return bool(switch_value("issue_reports")) and pg


def company_decisions_available() -> bool:
    from src.repositories import use_pg

    try:
        pg = bool(use_pg())
    except Exception:
        pg = False
    return get_company_decisions_enabled() and pg


def workflows_available(user: Any) -> bool:
    from src.workflows import exposure

    return exposure.surfaces_on_for(user) and artifacts_enabled() and app_state_is_pg()


def workflow_authoring_available() -> bool:
    from src.workflows import exposure

    return exposure.visible() and artifacts_enabled() and app_state_is_pg()


def instance_workflow_authoring_available(user: Any) -> bool:
    from src.workflows import exposure

    return exposure.authoring_on_for(user, instance=True) and artifacts_enabled() and app_state_is_pg()


def app_state_is_pg() -> bool:
    from src.repositories import use_pg

    try:
        return bool(use_pg())
    except Exception:
        return False


def artifacts_enabled() -> bool:
    from app.instance_config import artifacts_config

    return bool(artifacts_config().get("enabled"))


def onboarding_enabled() -> bool:
    """Whether the unattended onboarding layer renders at all
    (``features.onboarding_enabled``, the ``onboarding`` switch).

    A Jinja global (registered in `app/web/router.py`) because the three
    surfaces it gates live in `_app_rail.html` and `_app_scripts.html`, shared
    by both context builders (`_build_context` for `base.html`, `_chrome_ctx`
    for `base_ds.html`/`base_page.html`), so threading it per-route would gate
    one layout and miss the other.

    Off hides the checklist card, its popover, the profile menu's "Start over
    onboarding" entry, and stamps `window._agOnboardingEnabled = false` — which
    is what stops `tour.js` launching or resuming a tour and
    `chat_onboarding.js` painting the checklist. Nothing server-side is
    disabled: `/api/chat/journey` keeps recording steps, so flipping the switch
    back on resumes each user where they were.

    Delegates to `instance_config.get_onboarding_enabled` rather than reading
    the switch itself: `/api/admin/config-surface` resolves the same knob
    through that function, and a second read path here is how the pages and
    the operator-facing inventory come to disagree.

    Re-read per call (not cached at import) so an admin flipping it in
    /admin/server-config takes effect without a process restart — and so the
    env-var override the tests set applies immediately.

    True on any failure: onboarding is the pre-switch behaviour, and a config
    read that throws must not silently retire a surface every instance has.
    """
    try:
        return get_onboarding_enabled()
    except Exception:
        logger.warning("rail: onboarding switch unreadable — leaving onboarding on", exc_info=True)
        return True
