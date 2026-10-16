# Native chat runtime as an opt-in, with cross-runtime conversation handoff

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Turn the 2026-10-15 "native agent runtime" working tree into a change
that one instance can enable while every other instance keeps the `kai-agent`
chat provider exactly as on `main`, and make an existing conversation continue
on whichever provider the instance is configured for after a switch, in both
directions, without losing its history or files. Then open the PR.

**Spec:** `docs/superpowers/specs/2026-10-15-native-agent-runtime-design.md`
(architecture of the native runtime). Binding decision on top of it, from the
user on 2026-10-15 23:26 and 23:29: Kai is NOT removed; the feature is
opt-in per instance; chats must stay compatible across the switch with no
data loss. Where the spec says "remove Kai", this decision wins.

**Feature flag:** the existing Switch `chat_provider` (`chat.provider`,
`AGNES_CHAT_PROVIDER`; default `kai-agent`, restart effect). `docker` is the
native runtime. The OpenAI Agents harness additionally needs
`features.native_agent_runtime` (registered as a Switch in Task 4) and
`chat.harness: openai-agents`.

**Baseline:** HEAD = `376c1c36b8` (origin/main 2026-10-15). Branch
`renatmagadiev/agnes-without-kai`, renamed to
`renatmagadiev/native-chat-runtime-opt-in` in Task 9.

## Global constraints

- A file that `git diff HEAD` shows changed but that the triage classified as
  Kai-path removal is restored from HEAD, not edited.
- Every Kai test that existed on HEAD exists after Task 1 and passes.
- Native-only code is reached only when `provider == "docker"` (or when the
  provider does not set `provides_own_credentials`); the one deliberate
  exception is the handoff code that runs on whichever provider is current.
- No new environment variable; no new DuckDB schema; no new column on the
  frozen `chat_sessions` pair. Session-runtime facts are derived from
  `sandbox_id` prefixes and a deterministic id alias.
- Shipped files name no customer or instance.

## Task 1 — Restore what the Kai removal broke

Files reverted to HEAD with `git checkout HEAD --`:
`app/middleware/gzip.py`, `tests/test_gzip_content_type.py`,
`tests/db_pg/_memory_delivery_util.py`, `tests/db_pg/test_agent_action_policy.py`,
`tests/db_pg/test_agent_graph_mode_pg.py`, `tests/db_pg/test_agent_memory_caller_scope_pg.py`,
`tests/db_pg/test_chat_user_memory_pg.py`, `tests/db_pg/test_memory_check_sessions_pg.py`,
`tests/db_pg/test_memory_delivery_slice_pg.py`, `tests/db_pg/test_memory_delivery_usage_pg.py`,
`tests/db_pg/test_wallet_purchases_api.py`, `tests/test_activity_frame_vocabulary.py`,
`tests/test_chat_approval_actions.py`, `tests/test_chat_approval_preview.py`,
`tests/test_chat_artifact_harvest.py`, `tests/test_chat_session_token_budget.py`,
`tests/test_chat_tool_call_audit.py`, `tests/test_chat_turn_paused_copy.py`,
`tests/test_chat_unattended_approvals.py`, `tests/test_transcript_parts.py`,
`tests/voice/test_native_handoff.py`, `app/agent_execution_policy.py` (docstring
only — re-apply the one behavioural hunk if any), `tests/snapshots/*`,
`web/src/api/schema.d.ts` (regenerated in Task 8).

Hand-merged (keep native additions, restore Kai coverage):
`tests/db_pg/test_wallet_access_transports_pg.py`,
`tests/test_artifacts_publish_from_files.py`, `tests/test_native_foundation_mcp.py`,
`app/chat/readiness.py` (docstrings), `app/chat/skills_catalog.py`
(`_FLATTENED_DELIVERY_PROVIDERS`, delivery docs).

- [ ] Revert the listed files; hand-merge the partial ones.
- [ ] Run: `pytest <every file above> -q -n 6 --tb=short` → Expected: all pass
      except what Tasks 2–3 fix (`test_chat_workdir`, `test_agent_profile_spawn`,
      `test_chat_manager` Kai cases are handled there).
- [ ] Commit: "Restore Kai provider coverage and shared middleware from main".

## Task 2 — Native session context only for the docker provider (R1)

`WorkdirManager.prepare_session_dir` (app/chat/workdir.py:821-893) must do on
`kai-agent` exactly what HEAD did: symlink `.claude`, CLAUDE.md,
CLAUDE.local.md; profile copy only. Native context (memory rules, data
overview, semantic cache, user memory, managed marketplace, `.claude` copy)
runs only for the docker provider.

- [ ] Test first (`tests/test_chat_workdir.py`): with `WorkdirManager(..., native_session_context=False)`
      an unprofiled session symlinks the whole workspace `.claude` and CLAUDE.md
      (the HEAD invariant); with `True` the existing native tests hold.
- [ ] Implement: ctor flag `native_session_context: bool = False`; `app/main.py`
      passes `provider == "docker"`; `prepare_session_dir` and
      `prepare_ephemeral_session_dir` branch on it.
- [ ] Restore the `is_symlink()` assertions in `tests/test_agent_profile_spawn.py`
      for the non-native fixture.
- [ ] Run: `pytest tests/test_chat_workdir.py tests/test_agent_profile_spawn.py tests/test_copresence_workspace.py -q -n 4`
- [ ] Commit.

## Task 3 — ChatManager stays Kai-neutral (R2, R3)

- [ ] Test first (`tests/test_chat_manager.py`): a provider with
      `verifies_termination=False` and `verify_terminated() -> None` (the Kai
      shape) gets the HEAD `release_allocated_sandbox` path (evict paused,
      return True once the ref is gone); a live session is not left DEAD.
- [ ] Test: `_resume_from_row` on a `provides_own_credentials=True` provider
      resolves no persona/override and prepares the co-session dir AFTER a
      successful resume (HEAD order).
- [ ] Implement both gates in `app/chat/manager.py`.
- [ ] Restore the deleted approval-preview comment near line 6135.
- [ ] Run: `pytest tests/test_chat_manager.py tests/test_chat_manager_native_limits.py tests/test_kai_engine_provider.py tests/test_chat_pause_resume.py -q -n 6`
- [ ] Commit.

## Task 4 — Flags and boot gates

- [ ] Test (`tests/test_startup_chat_provider_toggle.py` or the existing boot-gate
      test file): `chat.harness=openai-agents` with `chat.provider=kai-agent`
      is refused by `_chat_harness_ok`; `_chat_anthropic_key_ok` is skipped only
      for docker + openai-agents.
- [ ] Register `native_agent_runtime` in `app/switches.py` (`features.native_agent_runtime`,
      kind bool, default False, effect live) and document it in
      `docs/feature-flags.md`; `app/api/broker_openai.py::require_native_agent_runtime`
      reads it through the Switch resolver.
- [ ] Run: the touched test files + `tests/test_feature_flags*.py` + `tests/test_switches*.py`.
- [ ] Commit.

## Task 5 — Handoff kai-agent → docker

New module `app/chat/runtime_handoff.py`:
- `runtime_of_ref(sandbox_id) -> Literal["kai-agent","docker"] | None` from the
  `kai-engine:` / `agnes-chatsbx-` prefixes.
- `restore_harvested_outputs(session_id, session_dir, *, store, rows) -> list[str]`:
  for each `agent_artifacts` row of the session whose `outputs/<name>` is
  missing (or differs by md5) in the host session dir, write the object-store
  bytes there. Never raises; returns the names restored.
- `build_full_history(messages) -> str` bounded at 2 MiB, newest kept.

Manager wiring:
- In `_resume_live` (legacy branch), `_resume_from_row` (protocol/resume
  failure branches) and `_spawn_live`: when `runtime_of_ref(session.sandbox_id)`
  is `kai-agent` and the current provider is not, call
  `_handoff_from_engine(session)` BEFORE `clear_sandbox_ref`: best-effort
  harvest through `EngineFilesHandle` when `kai_agent_url` is configured and
  the engine token mints; log + `log_safe("chat.runtime_handoff", ...)`.
- `_spawn_live`: after `prepare_session_dir`, `restore_harvested_outputs` for
  the docker provider when the session has artifact rows.
- `_stage_boot_files`: when `_build_restore_context` truncated, also stage
  `SANDBOX_CONTEXT_HISTORY = "/tmp/agnes-history.md"` and say so in the header.
- Audit action `chat.runtime_handoff` in `src/audit_events.py`.

- [ ] Tests first: `tests/test_chat_runtime_handoff.py` (prefix detection,
      restore writes missing files only, history bound) and manager tests
      (kai ref + docker provider → harvest attempted, ref cleared, fresh spawn
      with outputs restored; engine unreachable → still continues).
- [ ] Replace `tests/test_chat_api.py::test_retired_runtime_history_remains_readable_but_continuation_refuses`
      and `tests/test_agent_sessions_api.py::test_retired_runtime_message_refuses_and_releases_turn_lease`
      with tests asserting the conversation continues (prepare 200 / message accepted).
- [ ] Implement; run the touched files.
- [ ] Commit.

## Task 6 — Handoff docker → kai-agent

- `app/chat/kai_engine_provider.py`: `engine_chat_key(chat_id)` returns the
  id when it is a uuid, else `uuid5(_AGNES_ENGINE_NS, chat_id)`. Used for
  `body.id`, every `/api/chat/{key}/…` URL, `prepare`, `_close_if_api_session`
  and `EngineFilesHandle`; the sandbox ref stays `kai-engine:<agnes chat id>`.
  The dead-handle branch for non-uuid ids goes away (and so does the
  `prepare`/`_close_unattended_sandbox` uuid short-circuit).
- History seed: `ChatManager` passes `history_seed` to the provider through a
  composer that returns `_build_restore_context(session)` for a session whose
  previous runtime was not kai (prefix docker or no ref with messages), else
  the voice default. The seed is consumed once (`_with_history_seed` already
  prepends on the first turn).
- `app/api/kai.py::_build_workspace_archive_once`: add the host session dir's
  `outputs/` (and harvested object-store artifacts missing from it) as
  `outputs/<name>` members, within the existing size budget, after uploads.
- Best-effort destroy of the stale docker container: when the current
  provider is kai and the ref is `agnes-chatsbx-…`, call
  `SandboxRunnerClient.destroy` if `APPS_RUNNER_URL` is configured; never raise.

- [ ] Tests first: alias determinism and uuid passthrough; handle uses the alias
      in URLs and `body.id` (`tests/test_kai_engine_provider.py`); tarball
      contains `outputs/report.csv` from the host session dir
      (`tests/test_kai_host.py` or the workspace archive tests); seed composed
      for a docker-ref session and not for a kai-ref one.
- [ ] Implement; run `tests/test_kai_*.py tests/test_chat_kai_engine_files.py tests/test_kai_engine_stub*.py tests/test_chat_manager.py`.
- [ ] Commit.

## Task 7 — Remove the dead retirement machinery, fix the ratchets

- [ ] Delete `SessionMigrationRequired`, `_retired_sandbox_ref`,
      `require_native_session` and their call sites (chat.py 4409 close,
      agent_sessions.py, headless.py, slack bot, cli). Keep
      `SessionRuntimeUnavailable` / `SessionPluginsChanged` and the JS
      read-only state for it; drop the `session_runtime_migration_required`
      copy in `chat_errors.js` and the JS test
      `test_migration_refusal_survives_close_and_send_without_replacing_the_conversation`
      (this also satisfies `test_test_value_ratchet` for `test_chat_reconnect_lifecycle.py`).
- [ ] `tests/test_chat_runner.py::test_real_sdk_bash_timeout_stops_only_expired_foreground_children`:
      replace the fixed wait with a deadline poll.
- [ ] Run: `pytest tests/test_test_value_ratchet.py tests/test_chat_api.py tests/test_agent_sessions_api.py tests/test_chat_runner.py tests/test_chat_reconnect_lifecycle.py services/slack_bot -q -n 6`
- [ ] Commit.

## Task 8 — Docs, metadata, generated files

- [ ] `changelog.d/native-agent-runtime.md`: rewrite — Added (opt-in native
      runtime improvements, OpenAI harness behind flag, cross-runtime
      handoff), Changed/Fixed for the docker provider only; no BREAKING, no
      Removed.
- [ ] `CLAUDE.md` "Native chat runtime" section: opt-in wording, handoff
      contract, no removal claim.
- [ ] `app/user_docs/chats.md` + `skills-and-plugins.md`: Kai-accurate; the
      "switch keeps your conversation" paragraph replaces the retirement one.
- [ ] `docs/api-reference.md`: inventory + section for `/api/admin/chat/openai-key`;
      `docs/cloud-chat.md`: harness section, OpenAI key, handoff; `docs/feature-flags.md`.
- [ ] Spec + Codex plan: prepend a dated "Decision update" paragraph.
- [ ] `pyproject.toml`: `claude-agent-sdk>=0.2.163,<0.3.0`; `uv lock`.
- [ ] Regenerate `tests/snapshots/openapi.json`, `untyped_api_routes.txt`,
      `web/src/api/schema.d.ts` with the repo's scripts (see
      `tests/test_openapi_snapshot.py` for the command).
- [ ] Run: `python3 scripts/verify_syncmap.py`; `pytest tests/test_openapi_snapshot.py tests/test_api_docs_coverage.py tests/test_changelog_integrity.py tests/test_document_links.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_cli_api_parity.py -q`
- [ ] Commit.

## Task 9 — Verify, branch, PR

- [ ] `pytest tests/ connectors/ --lane smoke -n 6 -q` → green.
- [ ] `pytest tests/ connectors/ --lane fast -n 6 -q` → green, or unrelated
      failures reproduced on a clean `origin/main` worktree and noted.
- [ ] `git branch -m renatmagadiev/native-chat-runtime-opt-in`; push; open the
      PR ready (not draft) with: what the flag is, how an instance enables it
      (per-VM `chat_provider = "docker"` in its infra root; the module
      provisions apps-runner, `AGNES_INTERNAL_URL`, sandbox image), the
      handoff contract and its limits (engine-only files that were never in
      `outputs/` cannot be recovered once the engine sandbox is gone), the
      measured results from the 2026-10-15 comparison (descriptive, not the
      50 % claim), and the Codex-session provenance. Arm the CI monitor.
      Auto-merge is left to the user (ruling: a 90-file chat change for every
      customer; the user asked for a PR, not a merge).

## Review focus

- Any code path a `kai-agent` instance executes that differs from HEAD.
- The handoff never deletes: `clear_sandbox_ref` only after harvest attempt;
  object-store rows untouched; host session dir only gains files.
- The id alias: nothing on the host resolves an engine-sent chat id back to a
  session by equality (host routes key off the ticket's `scope_id`).
