"""Cross-backend GET status-parity sweep.

Every parameter-free GET route is hit with a seeded admin token on DuckDB and on
Postgres (identical seed) and the HTTP status must match. A status that differs
between backends (e.g. 200 vs 302, or 200 vs 500) is the signature of a handler
that reads state off a raw ``Depends(_get_db)`` connection — the backend-split
class the static ``test_backend_split_guard.py`` ratchet can't see.

This found ``/first-time-setup`` returning 200 on PG vs 302 on DuckDB (the
wizard counted users off the always-DuckDB connection); that specific fix has a
dedicated regression test in ``test_first_time_setup_parity.py``.

Single test, both backends collected in-process — see ``_parity_sweep_util`` for
why (the older parametrized-fixture + module-dict pattern was dead under
``pytest -n auto``).
"""

from __future__ import annotations

import pytest

from ._parity_sweep_util import (
    assert_no_server_errors,
    assert_pg_only_exemptions_fail_clean,
    build_seeded_client,
    collect_statuses,
    diff_statuses,
)

_SKIP_SUBSTR = ("throw", "stream", "sse", "/events", "/openapi.json")

# A3 PG-first ratchet (CLAUDE.md -> "Dual-backend discipline"): GET routes
# backed by a Postgres-only repository are expected to diverge (DuckDB has no
# implementation) — list them here (route -> one-line reason) instead of
# letting the sweep flag them. `assert_pg_only_exemptions_fail_clean` below
# still requires each one to fail CLEAN (a typed 501) on DuckDB, not crash or
# merely return some unrelated 4xx. The mechanism itself is proven in
# `tests/db_pg/test_pg_only_route_exemption_mechanism.py`.
#
# The fact graph over Collections read surface (build order steps 2+3) has
# no GET entry here: its one GET route, `/api/graph/{subject_id}/claims`,
# carries a path param and is out of scope for THIS sweep by construction
# (`collect_statuses` skips any path containing "{") — same treatment as
# every other path-param endpoint in the codebase, none of which are
# exempted here either. `search`/`neighbors` are POST, so they live in the
# mutation sweep instead.
#
# Build order step 4 (write path) DOES add one: `GET /api/graph/corrections`
# (the producer export, spec §7.4) is genuinely parameter-free and reaches
# `graph_repo().list_wrong_corrections()` — DuckDB -> typed 501, Postgres ->
# 200 (empty list, nothing seeded). Requires the flag forced on below (this
# sweep leaves it off by default, unlike the mutation sweep) so the route
# is actually reached rather than 404ing identically on both backends.
#
# `GET /api/graph/ingest-runs` (spec §13.2 source card) is the same shape:
# parameter-free (its `limit` is a query param with a default, so the
# route matches with no path template), reaches
# `graph_ingest_runs_repo().list_recent(...)` — a SEPARATE PG-only repo
# from `graph_repo()` (see src/repositories/graph_ingest_runs_pg.py) so it
# needs its own exemption entry even though the reason reads similarly.
_PG_ONLY_ROUTE_EXEMPTIONS: dict[str, str] = {
    "GET /api/admin/session-analysis/snapshots": (
        "session_analysis_snapshots_repo() is Postgres-only (0586_session_analysis_snapshots, A3 ratchet); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/me/preferences/question-offers": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/memory/improvements": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/memory/owner-digest": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/memory/question-asks": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/memory/source-gaps": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/memory/use-report": (
        "corporate memory v2 is Postgres-only (memory_items, improvement_proposals); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/me/agent": (
        "the default agent's own setup (personal_agents, standing instructions, own schedules and settings) is Postgres-only; the chief_of_staff gate answers the typed 501 on DuckDB"
    ),
    "GET /api/me/agent/instructions": (
        "the default agent's own setup (personal_agents, standing instructions, own schedules and settings) is Postgres-only; the chief_of_staff gate answers the typed 501 on DuckDB"
    ),
    "GET /api/v1/own-schedules": (
        "the default agent's own setup (personal_agents, standing instructions, own schedules and settings) is Postgres-only; the chief_of_staff gate answers the typed 501 on DuckDB"
    ),
    "GET /api/v1/own-settings": (
        "the default agent's own setup (personal_agents, standing instructions, own schedules and settings) is Postgres-only; the chief_of_staff gate answers the typed 501 on DuckDB"
    ),
    "GET /api/admin/brain-score/summary": (
        "brain_score_repo() is Postgres-only (0726_brain_score, A3 ratchet); the route is refused with the "
        "typed 501 on DuckDB, before the body is validated"
    ),
    "GET /api/admin/brain-score/sets": (
        "brain_score_repo() is Postgres-only (0726_brain_score, A3 ratchet); the route is refused with the "
        "typed 501 on DuckDB, before the body is validated"
    ),
    "GET /api/admin/brain-score/people": (
        "brain_score_repo() is Postgres-only (0726_brain_score, A3 ratchet); the route is refused with the "
        "typed 501 on DuckDB, before the body is validated"
    ),
    "GET /api/admin/brain-score/definitions": (
        "brain_score_repo() is Postgres-only (0726_brain_score, A3 ratchet); the route is refused with the "
        "typed 501 on DuckDB, before the body is validated"
    ),
    "GET /api/admin/brain-score/compare": (
        "brain_score_repo() is Postgres-only (0726_brain_score, A3 ratchet); the route is refused with the "
        "typed 501 on DuckDB, before the required `run` query parameter is validated"
    ),
    "GET /api/v1/me/agent-exchange-policy": (
        "sharing_rules_repo() is Postgres-only (0463_agent_exchanges, A3 ratchet); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/admin/data-requests": (
        "cant_answer_reports_repo() is Postgres-only (0425_cant_answer_reports, A3 ratchet); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/cant-answer-reports": (
        "cant_answer_reports_repo() is Postgres-only (0425_cant_answer_reports, A3 ratchet); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/admin/unit-groups": (
        "unit_groups_repo() is Postgres-only (0624_unit_groups, A3 ratchet); the route is refused with the typed 501 on DuckDB"
    ),
    "GET /api/v1/monitoring/sets": "monitoring_repo() is Postgres-only; enabled monitoring fails with typed 501 on DuckDB",
    "GET /api/v1/monitoring/selection": "monitoring_repo() is Postgres-only; enabled monitoring fails with typed 501 on DuckDB",
    "GET /api/v1/monitoring/brief": "monitoring_repo() is Postgres-only; enabled monitoring fails with typed 501 on DuckDB",
    "GET /api/v1/monitoring/findings": "monitoring_repo() is Postgres-only; enabled monitoring fails with typed 501 on DuckDB",
    "GET /api/me/recent-artifacts/settings": (
        "artifact_recent_opens_repo() is PG-only (0535_artifact_recent_opens, A3 ratchet); see src/repositories/artifact_recent_opens_pg.py"
    ),
    "GET /api/admin/artifacts/deactivated-owners": (
        "artifacts_repo() is PG-only (A3 ratchet) and resolves as a route dependency, so DuckDB answers the typed 501"
    ),
    "GET /api/admin/knowledge-repositories": (
        "knowledge_repositories_repo() is PG-only (0370_knowledge_repositories, A3 ratchet); see "
        "src/repositories/knowledge_repositories_pg.py"
    ),
    "GET /api/admin/cards/report": (
        "chat_card_facts_repo() is PG-only (0641_chat_card_facts, A3 ratchet); see "
        "src/repositories/chat_card_facts_pg.py"
    ),
    "GET /api/v1/me/push-devices": (
        "push_devices_repo() is PG-only (0362_push_notifications, A3 ratchet); see src/repositories/push_devices_pg.py"
    ),
    "GET /api/me/phone-numbers": (
        "user_phone_numbers_repo() is PG-only (0224_agent_voice_calls, A3 ratchet); see "
        "src/repositories/user_phone_numbers_pg.py"
    ),
    "GET /api/me/preferences/language": (
        "user_preferences_repo() is PG-only (0240_user_preferences, A3 ratchet); see "
        "src/repositories/user_preferences_pg.py"
    ),
    "GET /api/me/phone-calls": (
        "voice_calls_repo() is PG-only (0224_agent_voice_calls, A3 ratchet); see src/repositories/voice_calls_pg.py"
    ),
    "GET /api/me/phone-pin": (
        "user_phone_pins_repo() is PG-only (0238_agent_switchboard, A3 ratchet); see "
        "src/repositories/user_phone_pins_pg.py"
    ),
    "GET /api/source-credentials": (
        "source_user_credentials_repo() is PG-only (0184_source_user_credentials, source-native "
        "permissions Phase 1, A3 ratchet) -- DuckDB has no implementation to resolve; see "
        "src/repositories/source_user_credentials_pg.py"
    ),
    "GET /api/source-credentials/callback": (
        "the Google connect callback consumes a source_oauth_flows row (PG-only, "
        "0184_source_user_credentials, A3 ratchet); the gate resolves before the missing "
        "code/state is reported, so DuckDB answers 501 where Postgres redirects to the banner"
    ),
    "GET /api/admin/graph/merges": (
        "graph_merge_repo() is Postgres-only (A3 ratchet); with graph_merge_tools on by default DuckDB answers the "
        "typed 501 where Postgres lists the merges"
    ),
    "GET /api/notifications": "reads `notifications`, a PG-only table (0210_notifications, A3 ratchet)",
    "GET /api/notifications/unread-count": "reads `notifications`, a PG-only table (0210_notifications, A3 ratchet)",
    "GET /api/admin/semantic-annotations": (
        "semantic_annotations_repo() is PG-only (0256_semantic_annotations, A3 ratchet); the repo resolves "
        "before the switch is checked, so DuckDB answers the typed 501 where Postgres answers 409 "
        "feature_disabled with the switch off"
    ),
    "GET /api/admin/telemetry/ingest": (
        "reads client_sessions / client_identities, PG-only tables (0197_client_sessions, A3 ratchet)"
    ),
    "GET /api/admin/telemetry/identities": (
        "reads client_sessions / client_identities, PG-only tables (0197_client_sessions, A3 ratchet)"
    ),
    "GET /api/admin/telemetry/required": "reads client_sessions, a PG-only table (0197_client_sessions, A3 ratchet)",
    "GET /api/admin/processes/restarts": (
        "process_restart_requests_repo() is PG-only (0174_process_restart_requests, spec "
        "2026-09-29, A3 ratchet) -- DuckDB has no implementation to resolve; see "
        "src/repositories/process_restart_requests_pg.py. A DuckDB instance is single-process "
        "by construction and is restarted from the host."
    ),
    "GET /api/admin/processes/restart-signal": (
        "same PG-only repo as /api/admin/processes/restarts above; the gate resolves before the "
        "required `target` query parameter is validated, so DuckDB answers 501 where Postgres "
        "answers 422 for the sweep's parameter-less call"
    ),
    "GET /api/admin/directory/sources": (
        "directory_repo() is PG-only (0377_directory_attributes, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory.py"
    ),
    "GET /api/admin/directory/differences": (
        "directory_repo() is PG-only (0606_directory_source_rows, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory.py"
    ),
    "GET /api/admin/directory/unmatched": (
        "directory_repo() is PG-only (0608_directory_identity_sync, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory.py"
    ),
    "GET /api/admin/directory/departed": (
        "directory_repo() is PG-only (0608_directory_identity_sync, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory.py"
    ),
    "GET /api/admin/directory/main-source": (
        "directory_repo() is PG-only (0617_directory_main_source, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory_sources.py and app/api/admin_directory_review.py"
    ),
    "GET /api/admin/directory/only-in-provider": (
        "directory_repo() is PG-only (0617_directory_main_source, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory_sources.py and app/api/admin_directory_review.py"
    ),
    "GET /api/admin/directory/provider-notices": (
        "directory_repo() is PG-only (0617_directory_main_source, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, see app/api/admin_directory_sources.py and app/api/admin_directory_review.py"
    ),
    "GET /api/directory/person": (
        "directory_repo() is PG-only (0377_directory_attributes, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB before the caller's own card is resolved, see app/api/directory.py"
    ),
    "GET /api/directory/unit": (
        "directory_repo() is PG-only (0377_directory_attributes, A3 ratchet); the gate dependency answers the "
        "typed 501 on DuckDB, and 409 directory_disabled on Postgres while the `directory` switch is at its "
        "default (off), both before the required `name` query parameter is validated; see app/api/directory.py"
    ),
    "GET /api/directory/people": (
        "job_descriptions_repo() and the directory are PG-only (0587_people_section, A3 ratchet); the gate "
        "dependency answers the typed 501 on DuckDB, and 409 people_disabled on Postgres while the `people` "
        "switch is at its default (off); see app/api/people.py"
    ),
    "GET /api/directory/units": (
        "job_descriptions_repo() and the directory are PG-only (0587_people_section, A3 ratchet); the gate "
        "dependency answers the typed 501 on DuckDB, and 409 people_disabled on Postgres while the `people` "
        "switch is at its default (off); see app/api/people.py"
    ),
    "GET /api/directory/reporting-lines": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/groups": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/groups/{group_id}": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/route": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/resolve": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/changes": (
        "the directory is PG-only (0587_people_section, A3 ratchet); the gate dependency answers the typed 501 "
        "on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its default (off); "
        "see app/api/people.py"
    ),
    "GET /api/directory/me/job-description": (
        "job_descriptions_repo() and the directory are PG-only (0587_people_section, A3 ratchet); the gate "
        "dependency answers the typed 501 on DuckDB, and 409 people_disabled on Postgres while the `people` "
        "switch is at its default (off); see app/api/people.py"
    ),
    "GET /api/admin/directory/corrections": (
        "directory_corrections_repo() is PG-only (0587_people_section, A3 ratchet); require_people answers the "
        "typed 501 on DuckDB and 409 people_disabled on Postgres while the `people` switch is off, see "
        "app/api/admin_people.py"
    ),
    "GET /api/admin/directory/orphans": (
        "agent_place_repo() is PG-only (0587_people_section, A3 ratchet); require_people answers the typed 501 "
        "on DuckDB and 409 people_disabled on Postgres while the `people` switch is off, see "
        "app/api/admin_people.py"
    ),
    "GET /api/admin/directory/sync": (
        "directory_repo() is PG-only (0589_directory_sync, A3 ratchet); the gate dependency answers the typed "
        "501 on DuckDB, and 409 people_disabled on Postgres while the `people` switch is at its "
        "default (off); see app/api/admin_directory_sync.py"
    ),
    "GET /api/admin/telemetry/web-journeys": (
        "web_journeys_repo() is PG-only (0172_web_journey_samples, #2951, A3 ratchet) -- DuckDB "
        "has no implementation to resolve; see src/repositories/web_journeys_pg.py. A DuckDB "
        "instance never collects a sample (the chat page does not enable the client there), so "
        "the 501 says so rather than reporting an empty distribution as if it were measured."
    ),
    "GET /api/admin/telemetry/web-events": (
        "web_journeys_repo() is PG-only and `web_events` is a PG-only table (261204_web_events, "
        "TEAG-3463, A3 ratchet) -- DuckDB has no implementation to resolve; see "
        "src/repositories/web_journeys_pg.py. A DuckDB instance stores no browser events (the "
        "ingest route only logs errors there), so the 501 says so rather than reporting empty lists."
    ),
    "GET /api/chat/uploads": (
        "chat_uploads_repo() is PG-only (0164_chat_upload_visibility, TEAG-212, A3 ratchet) -- "
        "DuckDB has no implementation to resolve; see src/repositories/chat_uploads_pg.py. The "
        "501 is deliberate rather than a graceful empty listing: the 'attach an existing upload' "
        "picker this backs cannot work at all on this backend, and an empty list would silently "
        "hide that from the caller."
    ),
    "GET /api/admin/agents/prompt-bindings": (
        "agent_prompt_bindings_repo() is PG-only (2026-09-21 git-bound-agent-prompts design, A3 "
        "ratchet) -- DuckDB has no implementation to resolve; see "
        "src/repositories/agent_prompt_bindings_pg.py. The three sibling routes carry {agent_id} "
        "and are out of this sweep by construction; this listing is parameter-free, so it needs "
        "the entry. The 501 is deliberate rather than a graceful empty listing: answering 200 "
        "with every agent in editor mode would fill the admin card with Bind buttons for a "
        "feature that cannot work on this backend."
    ),
    "GET /api/admin/session-analysis/sensitivity": (
        "session_classification_repo() is PG-only (0595_session_classification, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_classification_pg.py"
    ),
    "GET /api/admin/session-analysis/summary": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/status": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/audit": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/tools": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/facets": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/history": (
        "session_facets_repo() is PG-only (0122_session_facets, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_facets_pg.py"
    ),
    "GET /api/admin/session-analysis/taxonomy": (
        "session_taxonomy_repo() is PG-only (0346_session_taxonomy, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_taxonomy_pg.py"
    ),
    "GET /api/admin/session-analysis/taxonomy/events": (
        "session_taxonomy_repo() is PG-only (0346_session_taxonomy, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_taxonomy_pg.py"
    ),
    "GET /api/admin/session-analysis/taxonomy/findings": (
        "session_topic_findings_repo() is PG-only (0397_session_topic_findings, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_topic_findings_pg.py"
    ),
    "GET /api/admin/session-analysis/taxonomy/health": (
        "session_taxonomy_repo() is PG-only (0346_session_taxonomy, A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/session_taxonomy_pg.py"
    ),
    "GET /api/admin/sessions/views": (
        "session_saved_views_repo() is PG-only (0144_session_saved_views, A3 ratchet) -- DuckDB "
        "has no implementation to resolve; see src/repositories/session_saved_views_pg.py"
    ),
    "GET /api/admin/semantic-model/coverage": (
        "cross-domain coverage reads `resource_source_tags`, a PG-only table (F4.1)"
    ),
    "GET /api/admin/semantic-feedback": "the feedback queue reads `semantic_feedback`, a PG-only table (F4.5)",
    "GET /api/admin/semantic-layer/mutes": (
        "the muted-check list reads `semantic_health_mutes`, a PG-only table (F4.3)"
    ),
    "GET /api/admin/semantic-layer/health": (
        "the health roll-up resolves `semantic_health_mutes` (the mute overlay) as a "
        "gate dependency before any other check runs, a PG-only table (F4.2)"
    ),
    "GET /api/v1/agent-runs/attention": (
        "the attention feed reads `agent_runs`, a PG-only table (0121_agent_runs, agent-operations-surface wave 1)"
    ),
    "GET /api/facts/corrections": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "GET /api/admin/graph/organisations/review": (
        "source_anchors_repo() is PG-only (A3 ratchet) -- the Entity List review reads the graph's organisation "
        "nodes; see src/repositories/source_anchors_pg.py"
    ),
    "GET /api/graph/corrections": (
        "graph_repo() is PG-only (A3 ratchet) -- DuckDB has no implementation "
        "to resolve; see src/repositories/graph_pg.py"
    ),
    "GET /api/admin/issue-connectors": (
        "issue_connectors_repo() is PG-only (A3 ratchet) -- DuckDB answers the typed 501; see "
        "src/repositories/issue_connectors_pg.py"
    ),
    "GET /api/admin/service-accounts": (
        "list_service_accounts() reads users.kind, a PG-only column (issue "
        "#1534, A3 ratchet) -- DuckDB has no implementation; see "
        "src/repositories/users_pg.py"
    ),
    # Ontology builder draft persistence (spec §13.2) — genuinely
    # parameter-free and reaches ontology_drafts_repo() -- DuckDB -> typed
    # 501, Postgres -> 200 (empty list, nothing seeded).
    "GET /api/admin/ontology/drafts": (
        "ontology_drafts_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/ontology_drafts_pg.py"
    ),
    # Node-type counts for the Library's Knowledge tab (TCRD-250) —
    # parameter-free and reaches graph_repo() before anything else.
    "GET /api/facts/type-map": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "GET /api/graph/type-map": (
        "graph_repo() is PG-only (A3 ratchet) -- DuckDB has no implementation "
        "to resolve; see src/repositories/graph_pg.py"
    ),
    # Entity facets for the Library's filter menu (TCRD-250) — same shape as
    # its type-map sibling above: parameter-free (every query param has a
    # default) and reaches graph_repo() before anything else.
    "GET /api/facts/facets": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "GET /api/graph/facets": (
        "graph_repo() is PG-only (A3 ratchet) -- DuckDB has no implementation "
        "to resolve; see src/repositories/graph_pg.py"
    ),
    "GET /api/facts/ingest-runs": (
        "the retired `/api/facts/*` alias of the route above (app/api/graph.py::legacy_router, one release of grace) -- SAME handler, so it reaches the same PG-only graph_repo() and diverges identically. Remove with the legacy router."
    ),
    "GET /api/graph/ingest-runs": (
        "graph_ingest_runs_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/graph_ingest_runs_pg.py"
    ),
    "GET /api/admin/group-sources/okta": (
        "group_sync_state_repo() is PG-only (A3 ratchet); see src/repositories/group_sync_state_pg.py"
    ),
    "GET /api/admin/group-sources/okta/bindings": (
        "group_sync_state_repo() is PG-only (A3 ratchet); see src/repositories/group_sync_state_pg.py"
    ),
    "GET /api/admin/group-sources/entra": (
        "group_sync_state_repo() is PG-only (A3 ratchet); see src/repositories/group_sync_state_pg.py"
    ),
    "GET /api/admin/group-sources/entra/bindings": (
        "group_sync_state_repo() is PG-only (A3 ratchet); see src/repositories/group_sync_state_pg.py"
    ),
    # External SSO login config (design 2026-08-28) — both parameter-free
    # GETs reach a PG-only repo before any other validation.
    "GET /api/admin/sso/config": (
        "sso_config_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/sso_config_pg.py"
    ),
    "GET /api/admin/sso/identities": (
        "user_external_identities_repo() is PG-only (A3 ratchet) -- DuckDB has "
        "no implementation to resolve; see src/repositories/user_external_identities_pg.py"
    ),
    "GET /api/me/external-identity": (
        "user_external_identities_repo() is PG-only (A3 ratchet) -- DuckDB has "
        "no implementation to resolve; see src/repositories/user_external_identities_pg.py"
    ),
    # Agent-sharing approval queue (Track C6) — genuinely parameter-free
    # (`status`/`limit`/`skip` are query params with defaults) and reaches
    # share_requests_repo() -- DuckDB -> typed 501, Postgres -> 200 (empty
    # list, nothing seeded). This is the admin QUEUE surface only; sharing
    # ITSELF (`PUT /api/sharing/agent/{id}`) falls back to an instant grant
    # on DuckDB instead of a 501 — see app/services/library_sharing.py.
    "GET /api/admin/share-requests": (
        "share_requests_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/share_requests_pg.py"
    ),
    # Corporate-memory detection run logs (issue #1971 Part 3) —
    # parameter-free (page/per_page are query params with defaults) and
    # reaches memory_detection_runs_repo() -- DuckDB -> typed 501, Postgres
    # -> 200 (empty list, nothing recorded).
    "GET /api/memory/admin/detection-runs": (
        "memory_detection_runs_repo() is PG-only (A3 ratchet) -- DuckDB has no "
        "implementation to resolve; see src/repositories/memory_detection_runs_pg.py"
    ),
    "GET /api/memory/curated-questions": "reads Postgres-only open questions; DuckDB answers the typed 501",
    "GET /api/memory/signals": "memory_signals is a Postgres-only table; DuckDB answers the typed 501",
    "GET /api/memory/proposals": "improvement_proposals is a Postgres-only table; DuckDB answers the typed 501",
    "GET /api/memory/items": "memory_items is a Postgres-only table; DuckDB answers the typed 501",
    "GET /api/memory/checks": "memory_checks is a Postgres-only table; DuckDB answers the typed 501",
    "GET /api/memory/reach": (
        "the corporate memory review API is Postgres-only (delivery_enabled); DuckDB answers the typed 501"
    ),
    "GET /api/memory/open-questions": (
        "open questions group memory_signals, a Postgres-only table; DuckDB answers the typed 501"
    ),
    "GET /api/memory/pipeline": "loop health reads memory_signals, a Postgres-only table; DuckDB answers the typed 501",
    "GET /api/memory/impact": (
        "impact reads improvement_proposals, a Postgres-only table; DuckDB answers the typed 501"
    ),
    "GET /api/memory/received": "memory_items is a Postgres-only table; DuckDB answers the typed 501",
    # Issue reporting (step 1) — both parameter-free and reach
    # issue_reports_repo() before any other validation: DuckDB -> typed 501,
    # Postgres -> 200 (empty envelope, nothing filed).
    "GET /api/issues/mine": ("a reporter's own issues read `issue_reports`, a PG-only table (issue reporting step 1)"),
    "GET /api/admin/issues": ("the issue queue reads `issue_reports`, a PG-only table (issue reporting step 1)"),
    "GET /api/issues/assigned": (
        "the responder queue reads `issue_reports`, a PG-only table; Postgres answers 404 while triage or its rubric is off"
    ),
    "GET /api/issues/shared": ("the reports shared with the caller read `issue_participants`, a PG-only table"),
    # LLM observability read surfaces (design 2026-09-08 §3.4/§3.5) —
    # parameter-free (every query param has a default) and each resolves a
    # PG-only repo as a FastAPI dependency before its own body runs.
    "GET /api/admin/telemetry/llm-cost": (
        "cost_summary() reads `llm_calls`, a PG-only table (LLM observability design 2026-09-08)"
    ),
    "GET /api/admin/telemetry/llm-routes": (
        "route_stats() reads `llm_calls`, a PG-only table (per-task LLM model routing)"
    ),
    "GET /api/admin/telemetry/llm-calls": (
        "list_calls() reads `llm_calls`, a PG-only table (LLM observability design 2026-09-08)"
    ),
    "GET /api/admin/telemetry/feedback": (
        "list_feedback() reads `chat_message_feedback`, a PG-only table (LLM observability design 2026-09-08)"
    ),
    # Suggested-action telemetry (spec 2026-09-16 §1.4) — parameter-free
    # (`window` defaults) and raises the typed 501 before anything else.
    "GET /api/admin/telemetry/next-actions": (
        "next-action telemetry keys on the Postgres-only turn_id column "
        "(chat_messages, migration 0117); DuckDB answers the typed 501"
    ),
    # Conversation corpus export (design 2026-09-08 §3.12) -- genuinely
    # parameter-free (every query param has a default; a bare call is
    # missing `since` too, but the PG-only repo dependency resolves BEFORE
    # that check runs) -- DuckDB -> typed 501, Postgres -> 400
    # `since_required` (nothing seeded, and `since` is required regardless).
    "GET /api/admin/conversations/corpus": (
        "llm_calls_repo() / chat_message_feedback_repo() are PG-only (A3 ratchet) "
        "-- DuckDB has no implementation to resolve; see src/repositories/llm_calls_pg.py"
    ),
    "GET /api/admin/artifacts/usage": (
        "artifacts_repo() is PG-only (A3 ratchet); see src/repositories/artifacts_pg.py"
    ),
    "GET /api/admin/artifacts/overview": (
        "artifacts_overview_repo() is PG-only (A3 ratchet) and resolves as a route dependency, so DuckDB answers "
        "the typed 501; see src/repositories/artifacts_overview_pg.py"
    ),
    "GET /api/admin/artifacts/inventory": (
        "artifacts_overview_repo() is PG-only (A3 ratchet) and resolves as a route dependency, so DuckDB answers "
        "the typed 501; see src/repositories/artifacts_overview_pg.py"
    ),
    # Usage-telemetry delivery health reads `artifact_usage_events` and
    # `artifact_usage_telemetry_state` (0168/0169, PG-only). The sibling
    # `/headers` routes are the `system_secrets` vault row, a frozen pre-A3
    # pair, and answer the same on both backends -- no entry.
    "GET /api/admin/artifacts/usage-telemetry/status": (
        "artifacts_repo() is PG-only (0169_usage_telemetry_state, A3 ratchet); see src/repositories/artifacts_pg.py"
    ),
    "GET /api/admin/instance-mirror/status": (
        "instance_mirror_repo() is PG-only (261203_instance_mirror, A3 ratchet); see src/repositories/instance_mirror_pg.py"
    ),
    "GET /api/admin/instance-mirror/token": (
        "instance_mirror_repo() is PG-only (261203_instance_mirror, A3 ratchet); see src/repositories/instance_mirror_pg.py"
    ),
    "GET /api/admin/ops-export/status": (
        "ops_export_repo() is PG-only (0388_ops_export_state, A3 ratchet); see src/repositories/ops_export_pg.py"
    ),
    "GET /api/admin/ops-export/token": (
        "ops_export_repo() is PG-only (0388_ops_export_state, A3 ratchet); see src/repositories/ops_export_pg.py"
    ),
    "GET /api/admin/product-events/status": (
        "product_events_repo() is PG-only (0360_product_events, A3 ratchet); see src/repositories/product_events_pg.py"
    ),
    "GET /api/admin/product-events/export": (
        "product_events_repo() is PG-only (0360_product_events, A3 ratchet); see src/repositories/product_events_pg.py"
    ),
    "GET /api/admin/product-events/auth-header": (
        "product_events_repo() is PG-only (0360_product_events, A3 ratchet); see src/repositories/product_events_pg.py"
    ),
    "GET /api/admin/product-events/endpoint-secret": (
        "product_events_repo() is PG-only (0360_product_events, A3 ratchet); see src/repositories/product_events_pg.py"
    ),
    "GET /api/admin/wallet/secrets": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/services": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/admin/wallet/catalog": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/allowances": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/finance/purchases": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/mandates": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/merchants": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/merchants/{merchant_id}": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/notices": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/finance/funding-users": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/finance/agents": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/finance/trend": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/wallet/notice-settings": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/v1/voice/calls/current": (
        "voice_calls_repo() is PG-only (0224_agent_voice_calls, A3 ratchet); see src/repositories/voice_calls_pg.py"
    ),
    "GET /api/v1/wallet/finance/ledger": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/finance/mandates": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/finance/reconciliation": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/people": (
        "wallet_finance_repo() is PG-only (A3 ratchet); see src/repositories/wallet_finance_pg.py"
    ),
    "GET /api/v1/wallet/access": (
        "wallet_access_repo() is PG-only (0189_wallet_purchased_access, A3 ratchet); "
        "see src/repositories/wallet_access_pg.py"
    ),
    "GET /api/v1/wallet/finance/access": (
        "wallet_access_repo() is PG-only (0189_wallet_purchased_access, A3 ratchet); "
        "see src/repositories/wallet_access_pg.py"
    ),
    "GET /api/v1/wallet/finance/access/usage": (
        "wallet_access_repo() is PG-only (0189_wallet_purchased_access, A3 ratchet); "
        "see src/repositories/wallet_access_pg.py"
    ),
    "GET /api/v1/wallet/overview": (
        "wallet_repo() is PG-only (0185_agent_wallet, A3 ratchet); see src/repositories/wallet_pg.py"
    ),
    "GET /api/me/admin-changes": (
        "chat_admin_changes_repo() is PG-only (0663_chat_admin_changes, A3 ratchet); admin changes "
        "from a chat require Postgres, so DuckDB answers the typed 501; see "
        "src/repositories/chat_admin_changes_pg.py"
    ),
    "GET /api/v1/help-records": (
        "help_records_repo() is PG-only (0587_people_section, A3 ratchet); the require_people gate answers "
        "the typed 501 on DuckDB and 409 people_disabled on Postgres while the `people` switch is off; see "
        "app/api/help_records.py"
    ),
    "GET /api/directory/capabilities": (
        "capabilities_repo() is PG-only (0588_agent_units_capabilities, A3 ratchet); the require_people gate "
        "answers the typed 501 on DuckDB and 409 people_disabled on Postgres while the `people` switch is "
        "off; see app/api/capabilities.py"
    ),
    "GET /api/directory/me/capabilities": (
        "capabilities_repo() is PG-only (0588_agent_units_capabilities, A3 ratchet); the require_people gate "
        "answers the typed 501 on DuckDB and 409 people_disabled on Postgres while the `people` switch is "
        "off; see app/api/capabilities.py"
    ),
    "GET /api/v1/capability-evidence/{evidence_key}": (
        "capability_evidence_repo() is PG-only (0588_agent_units_capabilities, A3 ratchet); the require_people "
        "gate answers the typed 501 on DuckDB and 409 people_disabled on Postgres while the `people` "
        "switch is off; see app/api/capability_evidence.py"
    ),
}

# `/me/issues` and `/admin/issues` used to be a different shape of the same
# A3 divergence (PG-only feature, redirects home on DuckDB instead of 501ing)
# and needed their own exemption here. TCRD-396 added the `issue_reports`
# switch (`app/switches.py`) to `_issue_reporting_available()`, requiring
# BOTH it and Postgres — neither this sweep nor its `build_seeded_client`
# fixture sets the switch, so it resolves to its OFF default on both the
# DuckDB and the Postgres client built below, and both pages redirect home
# identically for that reason, not because the predicate is unconditional.
# The purpose-built exemption mechanism that used to carry these two routes
# (`_PG_ONLY_PAGE_REDIRECT_EXEMPTIONS` / `_assert_page_redirect_exemptions_
# fail_clean`) was removed rather than left empty. If a future change makes
# this sweep exercise the switch ON, the PG/DuckDB divergence this comment
# describes reappears and needs its exemption back — `diff_statuses` below
# will say so plainly (a real, un-exempted mismatch), not fail silently.


_HARNESS_SERVER_ERRORS: dict[str, tuple[int, str]] = {
    "GET /api/chat/sessions": (
        -1,
        "reads app.state.chat_repo, which only the ASGI lifespan sets; the docker smoke run covers it",
    ),
    "GET /chat": (
        -1,
        "reads app.state.chat_config, which only the ASGI lifespan sets; the docker smoke run covers it",
    ),
    "GET /chats": (
        -1,
        "reads app.state.chat_config, which only the ASGI lifespan sets; the docker smoke run covers it",
    ),
}


@pytest.mark.timeout(180)
def test_get_status_is_identical_across_backends(tmp_path, monkeypatch, pg_engine):
    # graph.enabled defaults OFF (the router-level 404 gate would otherwise
    # make BOTH backends answer 404 identically, hiding the PG-only
    # divergence the exemption above is supposed to prove) — force it on for
    # the duration of this sweep, mirroring test_mutation_status_parity_sweep.py.
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    monkeypatch.setattr("app.api.admin_session_taxonomy_health.hierarchy_enabled", lambda: True)
    monkeypatch.setattr("app.chat.user_memory.chat_user_memory_available", lambda: False)

    from app.instance_config import reset_cache

    for backend in ("duck", "pg"):
        state = tmp_path / backend / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "instance.yaml").write_text(
            "features:\n  monitored_indicators: true\n  agent_chat_setup: false\n  agent_conversations_enabled: false\n  simple_agents_list: false\n"
            "  telemetry_health: false\n  quiet_telemetry: false\n"
        )
    reset_cache()

    duck_client, duck_token = build_seeded_client("duckdb", tmp_path / "duck", monkeypatch, pg_engine)
    duck = collect_statuses(duck_client, duck_token, methods={"GET"}, skip_substr=_SKIP_SUBSTR)
    assert_no_server_errors(duck, backend="duckdb", known=_HARNESS_SERVER_ERRORS)

    # The fail-clean check MUST run before the pg client is built:
    # build_seeded_client("pg", ...) sets AGNES_DB_URL, and use_pg() reads it
    # live on every *_repo() call, so after that point requests through the
    # "DuckDB" client resolve repos on Postgres and the typed-501-on-DuckDB
    # check would exercise the wrong backend. Ordering pinned by
    # test_pg_only_route_exemption_mechanism.py::
    # test_sweeps_run_fail_clean_check_before_pg_client_build.
    assert_pg_only_exemptions_fail_clean(duck_client, duck_token, _PG_ONLY_ROUTE_EXEMPTIONS)

    pg_client, pg_token = build_seeded_client("pg", tmp_path / "pg", monkeypatch, pg_engine)
    pg = collect_statuses(pg_client, pg_token, methods={"GET"}, skip_substr=_SKIP_SUBSTR)
    assert_no_server_errors(pg, backend="postgres", known=_HARNESS_SERVER_ERRORS)

    divergences = diff_statuses(duck, pg, exempt=_PG_ONLY_ROUTE_EXEMPTIONS)
    assert not divergences, "GET status diverges between DuckDB and Postgres (backend-split):\n" + "\n".join(
        f"  {k}: duck={d} pg={g}" for k, (d, g) in sorted(divergences.items())
    )
