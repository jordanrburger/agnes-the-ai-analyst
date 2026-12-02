# Switch cleanup: Zdeněk's switches, batches A–D

**Goal.** Cut the switches attributed to Zdeněk in the fleet audit (70) to the ones that
are real per-instance settings or kill switches, without changing what any instance
does except where a batch says so.

**Source of truth for "what instances run".** The fleet audit of 38 instances (resolved
value per switch, yaml + overlay + env). Every task re-reads the audit row of each switch
it touches before deleting; a switch whose audit row changed moves back to batch C.

**Rules that apply to every task.**

- Removing a switch follows [`docs/feature-flags.md`](../../feature-flags.md#lifecycle-of-a-feature-switch):
  delete the `Switch` entry in `app/switches.py`, its row in `docs/feature-flags.md`
  *Current flags*, the switch-off code path (keep the on path at each read site), its
  admin field in `app/api/server_config_layout.py` / `app/api/admin.py`, its bootstrap
  key in `app/web/spa.py` + `web/src/bootstrap.ts`, and any doc text naming it.
- A leftover `features.<key>` in an instance's yaml is ignored; no migration.
- An env var that goes away is also removed from `config/instance.yaml.example`.
- Tests: delete the tests that only pin the off path (`test_*_switch.py`); keep tests
  of the feature. Drop the name from `ROLLOUT_WITHOUT_ISSUE_GRANDFATHERED` in
  `tests/test_switches.py` when the switch leaves that set.
- One `changelog.d/` fragment per PR, written for admins ("setting X is gone, the
  feature is always on").
- Local gate per PR (CLAUDE.local.md combined mode): `scripts/verify_syncmap.py`,
  `tests/test_switches.py`, the test files of each touched area, ruff; `pnpm --dir web check`
  only when `web/` changed. Full suite in CI on the draft PR.

## Velocity log check

Last entries (2026-11-24 to 26): the costliest steps were exploring a large module
before choosing where to cut, and live checks bound to real timers. For this build:
every task below names its read sites up front (mapped 2026-11-26), and no task needs a
live timer. The one live check left (batch C, `okta_groups_upfront`) runs in parallel
with coding.

---

## Batch A — delete now, no instance changes (PR 1)

### A1. Kill switches (decided 2026-11-26)

Delete (switch and its off path; the capability is always on, only a release can undo it):

| Switch | Config key / env | Read sites besides the registry |
|---|---|---|
| `mcp_source_url_runtime_enforce` | `mcp.source_url_runtime_enforce`, `AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE` | read via `switch_value`; tests set the env in `test_mcp_passthrough_api.py`, `test_mcp_source_health_chokepoint.py`, `test_mcp_source_url_dial_floor.py`, `test_mcp_transport_gates.py`, `test_mcp_upstream_error_disclosure.py` |
| `chat_foundation_mcp_enabled` | `chat.foundation_mcp_enabled` | read via `switch_value` in the chat manager and `app/api/broker.py` (`foundation_mcp_disabled` 404 goes) |

The off path of `mcp_source_url_runtime_enforce` only weakens enforcement, so deleting
it is strictly safer. Tests that set an env var to `0` to exercise the off path are
deleted with that path; tests that set it to `1` drop the setter.

Keep, reclassify `kill` → `config` in this PR (same behaviour, one sentence in
`description` on the per-instance reason):

- `mcp_session_pool` — the escape hatch for an upstream stdio MCP server that cannot
  survive reuse, and the debugging shape.
- `onboarding` — an instance whose people know the product, or whose operator
  introduces it their own way, turns the analyst tours off.

### A2. Settings nobody turns on (2)

| Switch | Config key / env | What goes |
|---|---|---|
| `mcp_query_param_token` | `mcp.allow_query_param_token`, `AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN` | the **on** path: `?token=` auth in `app/api/mcp_http.py:139`; admin field `app/api/admin.py:13364`; pin in `tests/test_switches.py::TestPortedFlagsAreUnchanged`; `tests/test_mcp_http.py` cases for the query token; `config/instance.yaml.example` |
| `library_auto_share_admin_uploads` | `library.auto_share_admin_uploads`, `AGNES_LIBRARY_AUTO_SHARE_ADMIN_UPLOADS` | the **on** path in `app/api/collections.py`; admin field in `app/api/admin.py`; cases in `tests/test_api_collections.py`; `config/instance.yaml.example` |

These remove a capability (off is what everyone runs), so the changelog says so.

### A3. Fold the Computers sub-switches into `computers` / `computer_browser` (5)

`computer_logins`, `computer_screens`, `computer_snapshots`, `computer_teach` →
gated by `computer_browser` alone; `computer_site_link` → gated by `computers`.

Read sites: `src/computers/config.py` (one helper per sub-switch, e.g. line 36
`browser_enabled() and switch_value("computer_logins")` becomes `browser_enabled()`),
`app/api/computers.py`, `app/main.py`, `cli/commands/computer.py`,
`src/computers/teach.py`, `app/api/server_config_layout.py`, `app/web/spa.py`,
`web/src/bootstrap.ts`, `web/src/features/computers/siteLink.ts`, `docs/computers.md`,
`app/computer/README.md`, `docs/api-reference.md`, `scripts/dev/lab/computer-browser-e2e.py`.
Tests: `tests/test_computer_logins.py`, `tests/test_computer_teach.py`,
`tests/remote/test_admin_config.py`, `tests/db_pg/test_endpoints_smoke.py`,
`tests/test_chat_runner.py`, `tests/test_documentation_api_triple_surface.py`,
`tests/snapshots/openapi.json` (regenerate), and the three
`tests/suite_cpu_exceptions/computers-onto-main-computer-*.json` entries.

Instances that change: only those with `computer_browser` on and a sub-switch off
(the audit names them; expected: test instances only). List them in the PR.

### Moved out of A

`mcp_connector_ui` stays. It is the documented way to hide the "connect your AI client"
instructions on a VPN-only instance (`infra/examples/vpn-agent-tunnel/README.md:132`),
so it is a real per-instance setting even though every instance has it on today.

**Batch A total: 9 deletions (2 + 2 + 5) and 2 reclassified.**

---

## Batch B — flip to default on now, delete after one release (PR 2, then PR 3)

| Switch | Config key | Read sites (beside registry, `server_config_layout.py`, `admin.py`) |
|---|---|---|
| `quiet_telemetry` | `features.quiet_telemetry` | `app/api/admin_telemetry_ingest.py`, `src/session_telemetry/quiet.py`, `app/web/spa.py`, `web/src/bootstrap.ts`, `app/user_docs/admin-guide.md` |
| `telemetry_health` | `features.telemetry_health` | `app/api/admin_telemetry_health.py`, `app/web/feature_off.py`, `app/web/spa.py`, `cli/commands/admin_usage.py`, `app/user_docs/session-telemetry.md` |
| `activity_skills` | `features.activity_skills` | `app/services/activity_summary.py`, `docs/CONFIGURATION.md`, both `agnes-web-guide/references/user-pages.md` copies |
| `diagram_full_screen` | `features.diagram_full_screen` | `app/web/spa.py`, `web/src/bootstrap.ts`, `web/src/patterns/diagramFullScreen.ts`, `web/src/patterns/README.md` |
| `agnes_private_everywhere` | `features.agnes_private_everywhere` | `app/version.py`, `docs/ecosystem-map.md`, `docs/initial-workspace-override.md` |
| `admin_server_resources` | `features.admin_server_resources` | `app/api/admin_dashboard.py`, `app/web/admin_signals.py`, `app/user_docs/admin-guide.md` |
| `telemetry_session_download` | `features.telemetry_session_download` | `app/api/me_stats.py`, `app/web/server_routes.py`; grandfathered set |
| ~~`semantic_source_vault_token`~~ **removed by TEAG-3324, skip in PR 3** | `features.semantic_source_vault_token_enabled` | `app/instance_config.py`, `src/semantic/git_token.py`, `app/web/spa.py`, `web/src/bootstrap.ts`, `web/src/routes/admin/semantic-sources.tsx` (+ test), `docs/semantic-layer.md` |
| `access_policy_native_preview` | `access_policies.native_preview_enabled` | `app/api/access_policy_native_preview.py`, `docs/table-access-policies.md` |
| `otlp_store_first` | `features.otlp_store_first` | `src/session_telemetry/inbox.py`, `docs/c4/MODEL.md`, `docs/c4/l3/api/components.dsl`, `app/agnes_features/pages/technical.md` |
| `otlp_grouped_drain` | `features.otlp_grouped_drain` | `src/session_telemetry/inbox.py` |
| `mcp_fast_start_windows` | `features.mcp_fast_start_windows`, `AGNES_MCP_FAST_START_WINDOWS` | `app/version.py`, `docs/clients.md`, `tests/test_upload_api.py`; grandfathered set |
| `chat_admin_reads` | `features.chat_admin_reads` | `app/auth/admin_gate.py`, `docs/RBAC.md`, `docs/adr/0012-native-sandbox-foundation-mcp.md` |
| `open_counts` | `features.open_counts` | `app/api/admin_data_apps.py`, `app/api/artifacts.py`, `app/api/data_apps_usage.py`, `app/api/mcp/foundation_tools.py`, `app/web/feature_off.py`, `app/web/router.py` |

Plus `chat_user_memory`, already flipped in PR #8356 (merge that first).

`semantic_source_vault_token` and `chat_user_memory` were removed by TEAG-3324 (Brain domain
clean-up, with `memory_check_early_stop`, `memory_defined_term_guard` and `memory_proposal_merge`).
The PR 3 delete skips both.

**Evidence that lets them flip** (goes in the PR description):

- the 9 original: additive (admin pages, UI touches, optional fields); the audit shows
  them on where tried with no reported problem;
- `otlp_store_first`, `otlp_grouped_drain`: GRPN prod, 1 058 160 batches through the
  queue in 24 h, 4 waiting, oldest 0.09 s; the drain worker runs by default with the
  app and no deployment in this repo or our infra repos overrides it;
- `mcp_fast_start_windows`: Windows CI runner with cp1252, both paths return the same
  90 tools and valid UTF-8 incl. diacritics; fast path 7.8 s vs 9.6 s;
- `open_counts`: product decision 2026-11-26, everyone sees open counts;
- `chat_admin_reads` (approved 2026-11-26): Keboola dev web chat, off → "acts without your admin rights",
  on → "Admin: yes — read-only", a write attempt → 403. Web chat only, by design.

**PR 2 (flip).** Each entry: `default=True`, `default_on_since="<merge date>"`.
Update `docs/feature-flags.md` rows and user docs that say "if your admin turned it
on". Instances with an explicit `false` in yaml stay off — list them from the audit in
the PR so their admins are asked.

**PR 3 (delete), one release after PR 2 and within 30 days.** Remove each switch per
the rules above. `switch_lifecycle.yml` flags it overdue on day 31 if PR 3 slips.

**Batch B total: 14 (15 if `okta_groups_upfront` passes), plus `chat_user_memory`.**

---

## Batch C — what is left after the checks

| Switch | State | Next step |
|---|---|---|
| `chat_data_overview` | failed one A/B pair (on: skipped the metric definition, answered 0 USD; off: used it) | stays off; measure 10 questions with known answers before reconsidering. Not in this build. |
| `google_group_source` | code reviewed, not tried live (no reachable instance uses Google groups) | needs an instance with Google groups; ask Ondřej which one. Not in this build. |
| `okta_groups_upfront` | GRPN dev baseline saved: 38 groups, 6 of the 7 from the ticket missing | Zdeněk turns it on on GRPN dev; I diff: +6 empty groups, nothing else. Passes → joins PR 2. |

---

## Batch D — keep, reclassify `rollout` → `config` (PR 4)

`claude_http_mcp`, `usage_visible_to_everyone`, `super_admin`, `mcp_edge_identity`,
`computers`, `computer_browser`, `people`, `directory`, `unit_groups`,
`channel_shared_context`.

Per entry: `purpose="config"`, drop `introduced` and `issue`, add one sentence to
`description` on why it is per-instance (infrastructure dependency or a choice the
admin makes). `tests/test_switches.py`: drop `claude_http_mcp` from the grandfathered
set. `docs/feature-flags.md`: move the rows to the config section. No behaviour change,
no changelog fragment (not user-visible) unless the admin panel groups by purpose —
check `app/api/server_config_layout.py` before deciding.

Depends on A3 only for `computers` / `computer_browser` descriptions (they now cover
the folded sub-switches), so PR 4 stacks on PR 1.

---

## Order and PRs

| PR | Content | Base | Wait for |
|---|---|---|---|
| #8356 | `chat_user_memory` flip | `main` | already open |
| 1 | Batch A (9 deletions, 2 reclassified) | `main` | — |
| 2 | Batch B flip (14) | `main` | — (`okta_groups_upfront` joins if it passes before merge) |
| 4 | Batch D reclassify (10) | PR 1 | PR 1 |
| 3 | Batch B delete | `main` | PR 2 in one release |

PR 1 and PR 2 touch the same files (`app/switches.py`, `server_config_layout.py`,
`admin.py`, `spa.py`, `bootstrap.ts`, `docs/feature-flags.md`) but different entries;
build them in parallel worktrees, rebase the second once.

**Result.** 70 → 70 − 9 (A) − 14…15 (B, after PR 3) = 46–47 switches, of which the
10 in D and the 2 reclassified in A stop aging as rollout switches. Batch C leftovers and the 11 "later" switches
(`nav_style`, `news`, `contribute_skill`, `studio`, `keboola_token_header`,
`keboola_multi_project_mode`, `microsoft_group_sync`, `mcp_source_url_strict`,
`rail_library_bands`, `data_apps_allow_same_origin`, `activity_leaderboard_teams`) are
a separate decision.

## Verification per PR

- `python3 scripts/dev/switch_lifecycle.py --overdue-days 30 --stale-days 60` lists
  none of the removed switches and none of D as rollout.
- `git grep -w <name>` returns nothing outside `CHANGELOG.md` and `changelog.d/` for
  every deleted switch.
- PR 1: verify-agnes-app with Computers on: logins, screens, snapshots, teach and the
  site link all present with only `computer_browser` / `computers` on.
- PR 2: verify-agnes-app from an empty data dir: each flipped feature visible with no
  `features:` keys set.
