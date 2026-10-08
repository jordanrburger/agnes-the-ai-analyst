# Agent Voice Calls Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or `/agnes-build` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Anyone can call an agent from its card on `/agents` or by dialling the agent's Twilio number; a speech-to-speech session (Gemini Live) speaks with the agent's instructions, which can come from an artifact; the caller alone sees presence, and after hang-up finds the transcript and a summary in their chat list.

**Architecture:** One Agnes voice gateway (`src/voice/session.py::VoiceSession`) runs in gateway-role processes and bridges two transports (browser WebSocket with PCM16, Twilio Media Streams with µ-law 8 kHz) to one `VoiceProvider` (`GeminiLiveProvider`). Call state, allowances, leases and transcripts live in Postgres-only tables; one idempotent finalizer closes a call from every path (gateway, Twilio status callback, sweeper) and hands post-call work (chat session, summary, cost) to idempotent steps and a worker job.

**Tech Stack:** Python 3.12/3.13, FastAPI WebSockets, SQLAlchemy + Alembic (Postgres), `websockets` 16 asyncio client (already in `uv.lock` through `uvicorn[standard]`) for Gemini Live, `httpx` for Twilio REST, `numpy` + `soxr` (new, server extra) for audio, AudioWorklet in the browser, pytest.

**Spec:** `docs/superpowers/specs/2026-10-08-agent-voice-calls-design.md` (all decisions D1-D8 final; D8: caller ID only, no PIN).

## Global Constraints

- No comments in added or changed lines, in every language (Python, JS, SQL, Jinja). Docstrings only where the program consumes them (FastAPI route/model docstrings, Typer command docstrings). The why goes in the PR description.
- New app-state is Postgres-only: one Alembic revision (Task 1), models in `src/models/voice.py` registered in `src/models/__init__.py`, repos `src/repositories/*_pg.py` registered PG-only in `src/repositories/__init__.py` `_REGISTRY`, reached only through `*_repo()` factories. On a DuckDB app-state backend every voice/phone route answers the typed `501 requires_postgres_backend` (`RequiresPostgresBackend`), never a 500.
- Settings are `instance.yaml` keys in section `voice`, read with `get_value("voice", ...)` inside the function that uses them, on every call; declared in `app/api/admin.py` `_KNOWN_FIELDS`, `_STATIC_EDITABLE_SECTIONS`, `_SECTION_BASELINE_EFFECT` (`"live"`). The on/off knob is the `Switch` `voice_calls` with `config_keys=("voice", "enabled")` — one value, not two.
- Secrets are vault rows `voice/gemini_api_key`, `voice/twilio_account_sid`, `voice/twilio_auth_token`, read with `system_secrets_repo().get(...)` per call; written only through `/api/admin/voice-secrets/{name}`. No env var, no Terraform, no `.env` line. The only env var in this plan is the opt-in live test's `AGNES_TEST_GEMINI_API_KEY` (test-only, never read by app code).
- Secrets never on argv or in a URL query string: Gemini key goes in the `x-goog-api-key` WebSocket header, Twilio credentials in HTTP Basic auth.
- Every new route: an auth gate (`require_session_or_user_pat()`, `require_admin`, owner check via `_load_agent(..., require_owner=True)`, or Twilio signature for the three Twilio routes), an audit posture in `src/audit_posture.py` (`POSTURE` / `READ_POSTURE` / `WS_POSTURE` / `JOB_POSTURE`), every new action string in `src/audit_events.py` `CATALOG`, writes via `log_safe`, a typed `response_model`, an entry in `tests/db_pg/test_endpoints_smoke.py` (`COVERED_ROUTES` or justified `KNOWN_UNTESTED`), a `docs/api-reference.md` row, and a `_EXEMPT` or `_COHORT` classification in `tests/test_documentation_api_triple_surface.py`. Twilio routes also go into `tests/test_route_auth_guard.py` `_EXEMPT` (signature-authenticated).
- Each task registers its own router in `app/main.py` (one `include_router` line). `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` are regenerated once, in Task 11 (`make update-openapi-snapshot`), to avoid N-way snapshot conflicts.
- Lean tests: only the tests each task lists. No per-route trivial tests; RBAC/audit/smoke coverage comes from the repo-wide guards.
- Local runs: `source .venv/bin/activate` first, then only the named files with `.venv/bin/pytest <files> -q`; the pre-push gate is `--lane impacted` then `--lane fast`.
- Commits: explicit paths in `git add`; no `Co-Authored-By` or other AI attribution in commits (user rule).

## Decisions made while planning (rulings on the spec)

- **Instruction binding storage.** `agent_prompt_bindings` has no table of its own: it is rows `agent:<id>` in `instance_templates`, a frozen DuckDB↔PG pair table. Adding an `artifact_id` column there would need a DuckDB mirror (forbidden by A3). So: `source_mode='artifact'` is written to that row (free-text column, no schema change) and the artifact id lives in a new PG-only table `agent_instruction_artifacts`, written in the same transaction by `AgentPromptBindingsPgRepository.bind_artifact`.
- **Fail closed in text too.** `resolve_agent_prompt` falls back to the stored prompt on every failure. For `source_mode='artifact'` it must not: a failure yields the fixed persona `INSTRUCTIONS_UNAVAILABLE_PERSONA` ("This agent's instructions are unavailable right now. Tell the user that and do nothing else."), never the stored prompt.
- **Caller access rule in text too.** `ChatManager.create_session` (the one funnel for web, API, Slack sessions with `agent_id`) refuses an artifact-bound agent when the caller's `effective_level` on the artifact is below `read` (`InstructionAccessDenied` → 403 `instructions_not_accessible`, message without the artifact name).
- **Agent's own read.** The artifact is read "under the agent's principal": for a passthrough agent (`agent_is_passthrough`) that is the owner's user dict; otherwise an `AgentPrincipal` with `intersection=resolve_agent_authority(agent_id)`, which reads only artifacts in the agent's scope (or created by the agent). Binding refuses an artifact the agent cannot read (`422 instruction_artifact_out_of_scope`).
- **Presence channel.** `publish_notification` reaches only the desktop notifications WS (desktop-token auth); web pages listen on `/api/chat/status/stream` (`app/chat/session_status.status_channel(user_email)`). Presence is published to the status channel (frame `{"type": "voice_call", ...}`) and mirrored with `publish_notification(user_id, payload, inbox=False)`; `GET /api/v1/voice/calls/current` is the snapshot after a refresh.
- **Finalizer transaction boundary.** `chat_session`/`chat_message`/`jobs` repos open their own transactions, so they cannot join the finalizer's. The guarded transaction does: terminal transition, consumed seconds, release of slot and allowance (both are derived from `state`), `chat_session_id = f"voice-{call_id}"`. Post-commit steps (create the chat session + messages, enqueue the job) are idempotent (fixed session id, `client_msg_id = f"{call_id}:{seq}"`, job `idempotency_key=f"voice-call-post:{call_id}"`) and stamp `post_end_done_at`; the sweeper re-drives terminal calls with `post_end_done_at IS NULL` older than 60 s.
- **Summary LLM call.** Server-side jobs do not go through the secret broker; the summary uses `connectors.llm.create_extractor_from_env_or_config` (same path as session analysis) and writes one `llm_calls` row via `src.observability.llm_ledger.record_call` (`workload="voice_summary"`).
- **Voice price.** `src/llm_pricing.py` has no audio modality and no Gemini entry (an unknown model is priced at the most expensive tier). `src/voice/pricing.py` holds a pinned audio/text price per voice model; the ledger row (`kind="voice"`, `workload="voice_call"`) is built with `build_record` and its `cost_usd`/`priced_as` replaced with the voice price (`dataclasses.replace`).
- **Language.** Users have no Agnes locale. Order: agent `language_hint` (`cs`|`en`|`auto`) → browser-sent `lang` (navigator.language) → caller number prefix `+420` → `cs`, else `en`.
- **Enrolment caller number.** The spec does not say which number places the enrolment call. New key `voice.enrolment_from_number` (E.164); enrolment answers `503 voice_enrolment_not_configured` when unset.
- **Per-agent limits** are the instance-wide `voice.agent_*` values applied per agent; `agent_voice_settings` holds only enabled, voice name, language hint, Twilio number.
- **Owner-facing routes.** The existing prompt-binding API is admin-only (`/api/admin/agents/{agent_id}/prompt-binding`); the spec lets the owner set it, so Task 5 adds owner-gated `/api/v1/agents/{agent_id}/instruction-artifact`.
- **API coverage.** Phone-number routes are `_EXEMPT` per spec. Also classified `_EXEMPT` with reasons: instruction-artifact and voice-settings (configured on the `/agents` page; CLI/MCP follow-up), current call, voice ticket and WS (browser-only audio), Twilio routes (webhooks). Vault routes get a CLI command (`agnes admin voice-secret`) and are `_EXEMPT` from MCP under the credential-provisioning standing exemption.
- **Phone call history + report** (spec 4.6 mitigation) needs routes the 4.6 list omits: `GET /api/me/phone-calls`, `POST /api/me/phone-calls/{call_id}/report`.
- **Dependencies.** `scipy` is only in the embeddings extra, so the resampler is `soxr.ResampleStream` (new, server extra). Gemini Live is raw `websockets` (declared explicitly in the server extra; already locked), not `google-genai`.
- **Sweeper cadence:** scheduler job `voice-call-sweep`, `"every 1m"`, PG-only; leases renew every 10 s with 30 s expiry.

## Review Focus

1. The gateway end, the Twilio status callback and the sweeper finalize one call concurrently: exactly one terminal transition, one chat session, one queued job, consumed seconds counted once (Task 7).
2. Twenty concurrent admissions against `agent_max_concurrent_calls=10` and a nearly spent monthly cap: never more than ten admitted, no allowance under 120 s, released allowance becomes available again (Task 1).
3. Forged or replayed Twilio traffic: wrong `X-Twilio-Signature` on the webhook, the stream handshake and the status callback; a reused stream token; a `StirVerstat` starting `TN-Validation-Failed` — all refused, nothing created (Task 9).
4. A caller without `read` on the instruction artifact is refused in voice and text without the artifact being named; an artifact edited mid-call does not change the running call; a deleted artifact fails closed (Task 5).
5. `goAway` resumption produces no second greeting; on barge-in agent text whose audio never played is stored `interrupted=true` (Task 8).

---

## File Structure

| File | Responsibility |
|---|---|
| `migrations/versions/0224_agent_voice_calls.py` | Six PG-only tables (down_revision `0222_agent_scope_plugin_ids`) |
| `src/models/voice.py` | `VoiceCall`, `VoiceCallTranscriptChunk`, `UserPhoneNumber`, `PhoneEnrolmentChallenge`, `AgentVoiceSettings`, `AgentInstructionArtifact` |
| `src/repositories/voice_calls_pg.py` | Call rows, admission, terminal transition, leases, transcript chunks, sweeper queries, usage counts |
| `src/repositories/user_phone_numbers_pg.py` | Verified numbers + enrolment challenges |
| `src/repositories/agent_voice_settings_pg.py` | Per-agent voice settings |
| `src/repositories/agent_prompt_bindings_pg.py` | + `bind_artifact`, artifact id in `get` |
| `src/voice/config.py` | `VoiceConfig`, `voice_config()`, `voice_credentials()`, `VoiceNotConfigured` |
| `src/voice/twilio.py` | Signature validation, TwiML builders, `TwilioClient` (calls, hang-up) |
| `src/voice/audio.py` | µ-law codec, stateful resamplers |
| `src/voice/provider.py`, `src/voice/gemini_live.py` | `VoiceProvider` interface + events; Gemini Live implementation |
| `src/voice/pricing.py` | Voice model prices, `estimate_cost_usd` |
| `src/voice/instructions.py` | `resolve_agent_instructions`, access rule, editors list |
| `src/voice/prompt.py` | Voice system instruction composition |
| `src/voice/enrolment.py` | Start / verify enrolment |
| `src/voice/lifecycle.py` | `admit_call`, `finalize_call`, `complete_post_end`, `sweep`, `current_call` |
| `src/voice/presence.py` | `publish_presence` |
| `src/voice/session.py` | `VoiceSession`, `Transport` protocol, active-session registry and drain |
| `app/api/admin_voice_secrets.py` | Vault endpoint |
| `app/api/agent_instructions.py` | Instruction-artifact binding (owner/admin) |
| `app/api/me_phone_numbers.py` | Phone numbers, enrolment, phone-call history + report |
| `app/api/agent_voice.py` | Agent voice settings + usage, current call |
| `app/api/voice_browser.py` | Ticket + browser WS |
| `app/api/voice_twilio.py` | Incoming webhook, status callback, Media Streams WS |
| `app/worker/kinds_voice.py` | `voice-call-post` and `voice-call-sweep` kinds |
| `cli/commands/admin_voice.py` | `agnes admin voice-secret status|set|clear` |
| `app/web/static/js/voice_call.js`, `app/web/static/js/voice_worklet.js` | Call UI controller + AudioWorklet |
| `app/web/templates/agents.html`, `app/web/templates/profile.html`, `app/web/templates/admin_server_config.html` | UI |
| `app/user_docs/voice-calls.md`, `GLOSSARY.md`, `changelog.d/agent-voice-calls.md`, `docs/on-prem-deployment.md`, `docs/api-reference.md`, `docs/CONFIGURATION.md` | Docs |

## Task graph

| Task | Depends on | Parallel with |
|---|---|---|
| 1 Schema + repos | — | 2, 3, 4 |
| 2 Config, secrets, switch, Twilio client | — | 1, 3, 4 |
| 3 Audio codec + resampler | — | 1, 2, 4 |
| 4 VoiceProvider + Gemini Live + pricing | — | 1, 2, 3 |
| 5 Instruction artifact binding | 1 | 6 |
| 6 Phone numbers + enrolment | 1, 2 | 5 |
| 7 Call lifecycle | 1, 2, 5 | 6 |
| 8 VoiceSession + browser WS | 3, 4, 7 | 6 |
| 9 Twilio webhook + stream | 6, 8 | 10 |
| 10 Browser UI | 5, 6, 8 (contracts) | 9 |
| 11 Docs, guards, snapshot | all | — |

---

### Task 1: Schema and repositories

**Files:**
- Create: `migrations/versions/0224_agent_voice_calls.py`, `src/models/voice.py`, `src/repositories/voice_calls_pg.py`, `src/repositories/user_phone_numbers_pg.py`, `src/repositories/agent_voice_settings_pg.py`
- Modify: `src/models/__init__.py`, `src/repositories/__init__.py` (three `_REGISTRY` keys `voice_calls`, `user_phone_numbers`, `agent_voice_settings`, PG only; factories; `__all__`), `src/repositories/agent_prompt_bindings_pg.py`
- Test: `tests/db_pg/test_voice_repos_pg.py`

**Schema (pinned):**
- `voice_calls`: `id` text PK; `agent_id`, `caller_user_id` text not null; `channel` text CHECK in (`browser`,`phone`); `twilio_call_sid` text UNIQUE NULL; `caller_number` text NULL; `state` text CHECK in (`ringing`,`connected`,`ended`,`failed`,`rejected`); `end_reason` text NULL; `artifact_id`, `artifact_version` int, `artifact_sha256` NULL; `config_snapshot` JSONB not null; `allowance_seconds` int not null default 0; `consumed_seconds` int NULL; `started_at` not null, `connected_at`, `ended_at`; `provider_usage` JSONB default `{}`; `estimated_cost_usd`, `reconciled_cost_usd` numeric NULL; `twilio_minutes` int NULL; `chat_session_id` text NULL; `lease_owner` text, `lease_token` bigint not null default 0, `lease_expires_at`; `post_end_done_at` NULL; `twilio_hangup_pending` bool default false; `reported_at` NULL. Partial index `ix_voice_calls_active (agent_id, caller_user_id) WHERE state IN ('ringing','connected')`; index `(caller_user_id, started_at DESC)`.
- `voice_call_transcript_chunks`: PK `(call_id, seq)`; `speaker` CHECK in (`caller`,`agent`); `text`; `interrupted` bool default false; `created_at`.
- `user_phone_numbers`: `id` PK; `user_id`; `e164` UNIQUE; `verified_at` not null.
- `phone_enrolment_challenges`: `id` PK; `user_id`; `e164`; `code_hash`; `expires_at`; `attempts` int default 0; `consumed_at` NULL; `created_at`. Index `(user_id, created_at)`.
- `agent_voice_settings`: `agent_id` PK; `enabled` bool default false; `voice_name` NULL; `language_hint` text default `'auto'` CHECK in (`auto`,`cs`,`en`); `twilio_number` UNIQUE NULL; `updated_at`, `updated_by`.
- `agent_instruction_artifacts`: `agent_id` PK; `artifact_id` not null; `bound_at`, `bound_by`.

**Interfaces:**
- Consumes: `src.db_pg.Base`, `instance_templates` rows written by `AgentPromptBindingsPgRepository`.
- Produces (`VoiceCallsPgRepository`):
  - `admit(*, call_id: str, agent_id: str, caller_user_id: str, channel: str, limits: AdmissionLimits, now: datetime, artifact: dict | None, config_snapshot: dict, twilio_call_sid: str | None = None, caller_number: str | None = None) -> Admission` — in one transaction under `pg_advisory_xact_lock(hashtext('voice_admission'))`. `AdmissionLimits(instance_max: int, agent_max: int, max_call_seconds: int, agent_monthly_seconds: int, user_daily_seconds: int)`. `Admission(admitted: bool, reason: str | None, allowance_seconds: int, row: dict | None)`; reasons `instance_busy`, `agent_busy`, `caller_busy`, `allowance_too_small`. Allowance = `min(max_call_seconds, agent_monthly_seconds - agent_consumed_month - agent_running_allowances, user_daily_seconds - user_consumed_day - user_running_allowances)`; month/day are UTC calendar; refused under 120 s.
  - `record_rejected(*, call_id, agent_id, caller_user_id, channel, reason, twilio_call_sid=None, caller_number=None) -> dict`.
  - `get(call_id) -> dict | None`, `get_by_call_sid(sid) -> dict | None`, `active_for_user(user_id) -> dict | None`.
  - `mark_connected(call_id, *, now) -> bool` (only from `ringing`).
  - `acquire_lease(call_id, owner: str, ttl_s: int) -> int | None` (returns new fencing token), `renew_lease(call_id, token: int, ttl_s: int, *, provider_usage: dict, estimated_cost_usd: float) -> bool` (false when token is stale).
  - `to_terminal(call_id, *, state: str, reason: str, now: datetime) -> dict | None` — `UPDATE ... WHERE id=:id AND state IN ('ringing','connected') RETURNING *`; sets `consumed_seconds = ceil(now - connected_at)` (0 if never connected), `ended_at`, `chat_session_id='voice-'||id` when any transcript chunk exists. Returns `None` for the second caller.
  - `append_chunk(call_id, seq, speaker, text, *, interrupted=False) -> None` (ON CONFLICT DO NOTHING), `mark_interrupted(call_id, seqs: list[int]) -> None`, `chunks(call_id) -> list[dict]`.
  - `expired_leases(now) -> list[dict]`, `pending_post_end(older_than: datetime) -> list[dict]`, `pending_hangups() -> list[dict]`, `set_post_end_done(call_id)`, `set_hangup_pending(call_id, pending: bool)`, `set_reconciled(call_id, *, cost_usd: float, twilio_minutes: int | None)`, `mark_reported(call_id, user_id) -> dict | None`.
  - `usage_for_agent(agent_id, now) -> dict` (`calls_this_month`, `minutes_this_month`, `active_calls`), `recent_phone_calls(user_id, limit=20) -> list[dict]`.
- Produces (`UserPhoneNumbersPgRepository`): `list_for_user(user_id)`, `delete(user_id, number_id) -> bool`, `lookup_active_user(e164) -> str | None` (joins `users.active`), `create_challenge(*, user_id, e164, code_hash, expires_at) -> dict`, `challenges_since(user_id, since) -> int`, `verify(challenge_id, user_id, code_hash_fn: Callable[[str], str], code: str, now) -> VerifyResult` where `VerifyResult` is `verified|wrong_code|burned|expired|taken`; the insert into `user_phone_numbers` happens in the same transaction and a `UniqueViolation` maps to `taken`; 5 wrong attempts burn.
- Produces (`AgentVoiceSettingsPgRepository`): `get(agent_id) -> dict` (defaults when no row), `upsert(agent_id, *, enabled, voice_name, language_hint, twilio_number, updated_by) -> dict` (unique number → `TwilioNumberTaken`), `by_twilio_number(e164) -> dict | None`.
- Produces (`AgentPromptBindingsPgRepository`): `bind_artifact(agent_id, *, artifact_id: str, updated_by: str) -> None`; `get()` gains `artifact_id`; `unbind`/`delete` also delete the `agent_instruction_artifacts` row.

- [ ] **Step 1: Failing tests** (`tests/db_pg/test_voice_repos_pg.py`, fixture copies `tests/db_pg/test_wallet_access_pg.py::repo`)

```python
def test_admission_never_exceeds_agent_cap_under_concurrency(voice_repo):
    limits = AdmissionLimits(instance_max=20, agent_max=10, max_call_seconds=1200,
                             agent_monthly_seconds=36000, user_daily_seconds=3600)
    results = run_threads(20, lambda i: voice_repo.admit(call_id=f"c{i}", agent_id="a1",
                          caller_user_id=f"u{i}", channel="browser", limits=limits,
                          now=NOW, artifact=None, config_snapshot={}))
    assert sum(r.admitted for r in results) == 10
    assert {r.reason for r in results if not r.admitted} == {"agent_busy"}

def test_allowance_counts_consumed_and_running(voice_repo):
    seed_ended_call(voice_repo, agent_id="a1", consumed_seconds=35400, at=NOW)
    first = voice_repo.admit(..., limits=limits_with(agent_monthly_seconds=36000))
    assert first.allowance_seconds == 600
    second = voice_repo.admit(... other user ...)
    assert (second.admitted, second.reason) == (False, "allowance_too_small")
    voice_repo.to_terminal(first.row["id"], state="ended", reason="hangup", now=NOW)
    assert voice_repo.admit(... other user ...).admitted

def test_one_call_per_user(voice_repo): ...  # second admit for same user -> caller_busy

def test_to_terminal_is_idempotent(voice_repo):
    assert voice_repo.to_terminal(cid, state="ended", reason="hangup", now=NOW) is not None
    assert voice_repo.to_terminal(cid, state="failed", reason="gateway_lost", now=NOW) is None
    assert voice_repo.get(cid)["state"] == "ended"

def test_stale_lease_token_cannot_renew(voice_repo):
    t1 = voice_repo.acquire_lease(cid, "p1", 30); t2 = voice_repo.acquire_lease(cid, "p2", 30)
    assert t2 > t1 and not voice_repo.renew_lease(cid, t1, 30, provider_usage={}, estimated_cost_usd=0)

def test_enrolment_race_one_winner(phones_repo):
    c1 = phones_repo.create_challenge(user_id="u1", e164="+420600000001", ...)
    c2 = phones_repo.create_challenge(user_id="u2", e164="+420600000001", ...)
    results = run_threads(2, ...verify both with correct code...)
    assert sorted(r.value for r in results) == ["taken", "verified"]

def test_five_wrong_codes_burn_and_expiry(phones_repo): ...  # 5x wrong_code -> burned; right code after -> burned; past expiry -> expired

def test_deactivated_user_number_does_not_resolve(phones_repo): ...

def test_bind_artifact_roundtrip(bindings_repo):
    bindings_repo.bind_artifact("ag1", artifact_id="art1", updated_by="u1")
    assert bindings_repo.get("ag1")["source_mode"] == "artifact" and bindings_repo.get("ag1")["artifact_id"] == "art1"
    bindings_repo.unbind("ag1", updated_by="u1")
    assert bindings_repo.get("ag1")["artifact_id"] is None
```

- [ ] **Step 2: Run** `source .venv/bin/activate && .venv/bin/pytest tests/db_pg/test_voice_repos_pg.py -q` → fails (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** migration, models, repos, registry entries. Run `.venv/bin/pytest tests/db_pg/test_alembic_roundtrip.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py -q` as well (model/migration drift and A3 ratchet).
- [ ] **Step 4: Run** all files from steps 2-3 → pass.
- [ ] **Step 5: Commit** `Add voice call, phone number and agent voice settings tables`.

---

### Task 2: Voice configuration, secrets, switch, Twilio client

**Files:**
- Create: `src/voice/__init__.py`, `src/voice/config.py`, `src/voice/twilio.py`, `app/api/admin_voice_secrets.py`, `cli/commands/admin_voice.py`
- Modify: `app/switches.py`, `app/api/admin.py` (`_KNOWN_FIELDS["voice"]`, `_STATIC_EDITABLE_SECTIONS`, `_SECTION_BASELINE_EFFECT["voice"]="live"`), `app/web/templates/admin_server_config.html` (voice secrets card, same shape as `support-secrets-section`), `config/instance.yaml.example`, `cli/main.py`, `src/audit_events.py` (`voice.secret.set|clear|read`), `src/audit_posture.py`, `app/main.py`, `tests/test_cli_api_parity.py`, `tests/test_documentation_api_triple_surface.py`, `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/voice/test_twilio_signature.py`, `tests/voice/test_voice_config.py`

**Pinned keys and defaults (`voice` section):** `enabled` false; `provider` `"gemini"`; `model` `"gemini-3.1-flash-live-preview"` (the model the sister project runs in production for Czech; it is served on `v1alpha`); `api_version` `"v1alpha"`; `max_concurrent_calls` 20; `agent_max_concurrent_calls` 10; `max_call_minutes` 20; `agent_monthly_minutes` 600; `user_daily_minutes` 60; `default_voice` `"Kore"`; `enrolment_from_number` `""`; `connect_timeout_s` 5; `drain_timeout_s` 120.

**Interfaces:**
- Produces:
  - `VoiceConfig` (frozen dataclass of the keys above) and `voice_config() -> VoiceConfig` (reads `get_value` every call).
  - `VoiceCredentials(gemini_api_key: str, twilio_account_sid: str | None, twilio_auth_token: str | None)`; `voice_credentials() -> VoiceCredentials | None` (None without a Gemini key).
  - `class VoiceNotConfigured(Exception)`; `require_voice_ready(*, phone: bool = False) -> tuple[VoiceConfig, VoiceCredentials]` raises it when the switch is off, provider is not `gemini`, or keys are missing (phone also needs both Twilio rows). Routes map it to `503 {"error": "voice_not_configured"}`.
  - `twilio.validate_signature(url: str, params: Mapping[str, str], signature: str, auth_token: str) -> bool` — base64 HMAC-SHA1 over `url + "".join(k + v for k, v in sorted(params.items()))`, compared with `hmac.compare_digest`.
  - `twilio.twiml_say_hangup(text: str, language: str) -> str`, `twilio.twiml_connect_stream(stream_url: str, parameters: dict[str, str], fallback_text: str, language: str) -> str` (XML-escaped).
  - `TwilioClient(account_sid: str, auth_token: str, *, transport: httpx.BaseTransport | None = None)` with `create_call(*, to: str, from_: str, twiml: str) -> str` and `hangup(call_sid: str) -> bool` (POST `Calls/{sid}.json` `Status=completed`; 404 counts as done). Base URL `https://api.twilio.com/2010-04-01/Accounts/{sid}`, timeout 10 s.
  - Routes: `GET /api/admin/voice-secrets` (presence only), `PUT /api/admin/voice-secrets/{name}`, `DELETE /api/admin/voice-secrets/{name}`; names `gemini_api_key`, `twilio_account_sid`, `twilio_auth_token` → vault rows `voice/<name>`; `require_admin`; `log_safe(..., params={})`; `409 vault_key_not_configured` like `admin_support_secrets.py`.
  - CLI: `agnes admin voice-secret status|set <name> [--value-stdin]|clear <name>` (value never on argv: hidden prompt or stdin).
  - Switch `voice_calls`: `config_keys=("voice","enabled")`, `kind="bool"`, `default=False`, `effect="live"`, `category="product"`, `editable=True`.

- [ ] **Step 1: Failing tests**

```python
def test_signature_matches_twilio_reference_vector():
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234",
              "From": "+12349013030", "To": "+18005551212"}
    assert validate_signature(url, params, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=", "12345")
    assert not validate_signature(url, {**params, "Digits": "1235"}, "0/KCTR6DLpKmkAf8muzZqo1nDgQ=", "12345")

def test_voice_not_configured_without_key(monkeypatch):
    enable_switch(monkeypatch); vault_without("voice/gemini_api_key")
    with pytest.raises(VoiceNotConfigured): require_voice_ready()

def test_phone_needs_twilio_rows(monkeypatch): ...  # browser ok, phone raises
```

(Twilio's published example; the expected signature was recomputed while planning.)

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_twilio_signature.py tests/voice/test_voice_config.py -q` → fail.
- [ ] **Step 3: Implement**; add `cli_api_parity` cases for PUT/DELETE (copy the support-secrets case), triple-surface `_EXEMPT` entries pointing to the credential-provisioning exemption, smoke routes.
- [ ] **Step 4: Run** the two test files plus `tests/test_cli_api_parity.py -k voice tests/test_switches*.py tests/test_admin_server_config*.py -q` → pass.
- [ ] **Step 5: Commit** `Add voice configuration, vault secrets and Twilio client`.

---

### Task 3: Audio codec and resampler

**Files:**
- Create: `src/voice/audio.py`
- Modify: `pyproject.toml` (server extra: `"soxr>=0.5"`, `"websockets>=13"`), `uv.lock` (`uv lock`)
- Test: `tests/voice/test_audio.py`

**Interfaces:**
- Produces:
  - `ulaw_decode(data: bytes) -> np.ndarray[int16]`, `ulaw_encode(pcm: np.ndarray[int16]) -> bytes` — G.711 µ-law via precomputed 256-entry decode table and a 65 536-entry encode table built once with numpy (no `audioop`).
  - `class StreamResampler(in_rate: int, out_rate: int)` wrapping `soxr.ResampleStream(in_rate, out_rate, 1, dtype="int16", quality="HQ")`; `process(pcm: np.ndarray) -> np.ndarray`, `flush() -> np.ndarray`.
  - `class PhoneUplink` (µ-law 8 kHz bytes → PCM16 16 kHz bytes), `class PhoneDownlink` (PCM16 24 kHz bytes → µ-law 8 kHz bytes; buffers to 160-byte 20 ms frames, `pop_frames() -> list[bytes]`, `clear()`).

- [ ] **Step 1: Failing tests**

```python
def test_ulaw_roundtrip_error_bounded():
    pcm = np.arange(-32768, 32768, 7, dtype=np.int16)
    err = np.abs(ulaw_decode(ulaw_encode(pcm)).astype(int) - pcm)
    assert (err <= np.maximum(16, np.abs(pcm) // 16)).all()

def test_ulaw_known_codes():
    assert ulaw_encode(np.array([0], np.int16)) == b"\xff" and ulaw_decode(b"\x00")[0] == -32124

def test_downlink_level_and_alias_rejection():
    tone = sine(1000, 24000, 1.0); alias = sine(9000, 24000, 1.0)
    out = ulaw_decode(b"".join(chunked(PhoneDownlink(), tone, frame_ms=20)))
    assert abs(rms_db(out) - rms_db(tone)) < 1.0
    assert rms_db(ulaw_decode(b"".join(chunked(PhoneDownlink(), alias, 20)))) < rms_db(tone) - 40

def test_no_click_at_frame_boundaries():
    out = decoded_uplink(sine(440, 8000, 1.0), frame_ms=20)
    assert max_abs_second_difference(out) < 3 * max_abs_second_difference(sine(440, 16000, 1.0))

def test_uplink_rate_and_length():
    out = decoded_uplink(sine(440, 8000, 1.0), frame_ms=20)
    assert abs(len(out) - 16000) <= 64
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_audio.py -q` → fail.
- [ ] **Step 3: Implement**, `uv lock`, `uv pip install ".[dev,server,extraction,session-analysis]"`.
- [ ] **Step 4: Run** → pass; `.venv/bin/pytest tests/test_lock*.py -q` if present.
- [ ] **Step 5: Commit** `Add µ-law codec and stateful resamplers for voice` (paths: `src/voice/audio.py`, `tests/voice/test_audio.py`, `pyproject.toml`, `uv.lock`).

---

### Task 4: VoiceProvider interface, Gemini Live, pricing

**Files:**
- Create: `src/voice/provider.py`, `src/voice/gemini_live.py`, `src/voice/pricing.py`, `tests/voice/fake_provider.py`
- Test: `tests/voice/test_gemini_live.py`, `tests/voice/test_gemini_live_live.py` (opt-in)

**Interfaces:**
- Produces (`provider.py`):
  - `ProviderSessionConfig(model: str, api_version: str, api_key: str, system_instruction: str, voice_name: str, language: str, resumption_handle: str | None)`.
  - Events (frozen dataclasses): `AudioOut(pcm24k: bytes)`, `InputTranscript(text: str)`, `OutputTranscript(text: str)`, `TurnComplete()`, `Interrupted()`, `GoAway(time_left_s: float)`, `ResumptionHandle(handle: str)`, `Usage(tokens: dict[str, int])`, `ProviderClosed(error: str | None)`.
  - `class VoiceProvider(Protocol)`: `async def connect(self, cfg: ProviderSessionConfig) -> "ProviderSession"`.
  - `class ProviderSession(Protocol)`: `async def send_audio(self, pcm16k: bytes) -> None`, `async def send_text_turn(self, text: str) -> None`, `def events(self) -> AsyncIterator[ProviderEvent]`, `async def close(self) -> None`.
- Produces (`gemini_live.py`):
  - `build_setup_message(cfg: ProviderSessionConfig) -> dict` — `{"setup": {"model": "models/<model>", "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": ...}}, "languageCode": ...}}, "systemInstruction": {"parts": [{"text": ...}]}, "inputAudioTranscription": {}, "outputAudioTranscription": {}, "contextWindowCompression": {"slidingWindow": {}}, "sessionResumption": {"handle": <handle or omitted>}, "realtimeInputConfig": {"automaticActivityDetection": {}}}}`.
  - `parse_server_message(msg: dict) -> list[ProviderEvent]` (serverContent.modelTurn inlineData audio, inputTranscription, outputTranscription, interrupted, turnComplete, goAway, sessionResumptionUpdate.newHandle when resumable, usageMetadata with per-modality details flattened to `{"input_audio": n, "input_text": n, "output_audio": n, "output_text": n}`).
  - `class GeminiLiveProvider(VoiceProvider)`: URL `wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.{api_version}.GenerativeService.BidiGenerateContent`, header `x-goog-api-key`; sends setup immediately on connect and waits for `setupComplete` (`connect_timeout_s`); `send_audio` sends `{"realtimeInput": {"audio": {"data": b64, "mimeType": "audio/pcm;rate=16000"}}}`; `send_text_turn` sends `{"clientContent": {"turns": [{"role": "user", "parts": [{"text": ...}]}], "turnComplete": true}}`.
- Produces (`pricing.py`): `VOICE_PRICES: dict[str, VoicePrice]` (`input_audio`, `input_text`, `output_audio`, `output_text` USD per Mtok; values from Google's price page at build time, recorded in the PR), `estimate_cost_usd(model: str, tokens: dict[str, int]) -> float`; unknown model → the highest listed voice price.
- Produces (`tests/voice/fake_provider.py`): `FakeVoiceProvider(script: list[ProviderEvent | Callable])` that records `sent_audio`, `text_turns`, `connect_configs`.

- [ ] **Step 1: Failing tests**

```python
def test_setup_has_resumption_compression_and_transcription():
    msg = build_setup_message(cfg(resumption_handle=None))["setup"]
    assert msg["contextWindowCompression"] and msg["inputAudioTranscription"] == {}
    assert "handle" not in msg["sessionResumption"]
    assert build_setup_message(cfg(resumption_handle="h1"))["setup"]["sessionResumption"]["handle"] == "h1"

def test_parse_interrupted_goaway_usage():
    events = parse_server_message({"serverContent": {"interrupted": True}, "goAway": {"timeLeft": "5s"},
                                   "usageMetadata": {"responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 40}]}})
    assert Interrupted() in events and GoAway(5.0) in events and Usage({"output_audio": 40}) in events

async def test_provider_sends_setup_first_and_key_in_header(local_ws_server):
    await GeminiLiveProvider(base_url=local_ws_server.url).connect(cfg())
    assert local_ws_server.first_message.keys() == {"setup"}
    assert local_ws_server.headers["x-goog-api-key"] == "k" and "key=" not in local_ws_server.path
```

`test_gemini_live_live.py` is skipped unless `AGNES_TEST_GEMINI_API_KEY` is set: connects, sends a text turn, asserts at least one `AudioOut` within 10 s and that the session did not open silent.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_gemini_live.py -q` → fail.
- [ ] **Step 3: Implement** (`GeminiLiveProvider(base_url: str = DEFAULT_BASE_URL)` so the test can point it at a local `websockets.serve`).
- [ ] **Step 4: Run** → pass.
- [ ] **Step 5: Commit** `Add VoiceProvider interface and Gemini Live provider`.

---

### Task 5: Instructions from an artifact (text and voice)

**Depends on:** Task 1.

**Files:**
- Create: `src/voice/instructions.py`, `app/api/agent_instructions.py`
- Modify: `src/initial_workspace.py` (`resolve_agent_prompt` artifact branch), `app/chat/manager.py` (`create_session` access check), `app/api/agent_sessions.py`, `app/api/chat.py` (map `InstructionAccessDenied` → 403), `app/api/agents_admin.py` (`_serialize` adds `instructions_artifact: {"artifact_id", "title", "editors": [...], "warning": str | None}` for the owner), `src/audit_events.py` (`agent.instructions.bind_artifact`, `agent.instructions.unbind_artifact`), `src/audit_posture.py`, `app/main.py`, triple-surface `_EXEMPT`, smoke
- Test: `tests/voice/test_instructions.py`

**Interfaces:**
- Consumes: `src.artifacts.agent_access.read_content(svc, artifact, level, version=None, representation="agent", offset=0, limit=40001, client_key=None)`; `app.artifacts.access.effective_level(user, artifact)`; `src.artifacts.service.service()`; `src.agent_scope_intersection.agent_is_passthrough`, `resolve_agent_authority`; `AgentPrincipal`; `artifacts_repo().get`, `.grants_for`, `.user_grants_for`.
- Produces:
  - `MAX_INSTRUCTION_CHARS = 40_000`; `INSTRUCTIONS_UNAVAILABLE_PERSONA: str`.
  - `ResolvedInstructions(text: str, artifact_id: str | None, version: int | None, sha256: str | None)`.
  - `class InstructionsUnavailable(Exception)` (code `instructions_unavailable` | `instructions_too_long`), `class InstructionAccessDenied(Exception)`.
  - `agent_read_level_for(agent_row: dict, artifact: dict) -> str | None` — passthrough → owner user dict; else `AgentPrincipal(session_id="", agent_id=..., owner_user_id=..., owner_email=..., intersection=resolve_agent_authority(agent_id))`.
  - `resolve_agent_instructions(agent_row: dict) -> ResolvedInstructions` — artifact mode: one `read_content` call gives text, version, sha256; `total_chars > 40000` → `InstructionsUnavailable("instructions_too_long")`; missing/trashed/unreadable → `InstructionsUnavailable("instructions_unavailable")`. Non-artifact modes delegate to the existing logic (`resolve_agent_prompt(agent) or agent["system_prompt"]`) with `artifact_id=None`.
  - `assert_caller_may_use(user: dict, agent_row: dict) -> None` — raises `InstructionAccessDenied` when bound and `effective_level(user, artifact)` is not at least `read` (deleted artifact also raises, same message).
  - `instruction_editors(artifact: dict) -> list[dict]` — owner + users/groups with `manage` (`{"kind": "user"|"group", "id", "name"}`).
  - `resolve_agent_prompt`: when `source_mode == "artifact"` returns `resolve_agent_instructions(agent_row).text`, or `INSTRUCTIONS_UNAVAILABLE_PERSONA` on `InstructionsUnavailable` (never `None`).
  - Routes (owner via `_load_agent(agent_id, user, conn, require_owner=True)`, admin passes): `GET /api/v1/agents/{agent_id}/instruction-artifact` → `InstructionArtifactResponse`; `PUT` body `{"artifact_id": str}` → checks binder `effective_level >= read`, agent `agent_read_level_for >= read` (else `422 instruction_artifact_out_of_scope`), size ≤ 40 000 (else `422 instructions_too_long`), then `bind_artifact`; `DELETE` → `unbind`. 409 `prompt_bound_to_git` when the agent is git-bound.

- [ ] **Step 1: Failing tests**

```python
def test_resolution_snapshots_version_and_hash(bound_agent, artifact_v1):
    r = resolve_agent_instructions(bound_agent)
    assert (r.version, r.sha256) == (1, sha256(artifact_v1.text)) and r.text == artifact_v1.text
    publish_version(artifact_v1, "new text")
    assert resolve_agent_instructions(bound_agent).version == 2

def test_too_long_refused_at_bind_and_resolve(owner_client, agent, long_artifact):
    assert owner_client.put(url(agent), json={"artifact_id": long_artifact.id}).json()["detail"]["error"] == "instructions_too_long"
    with pytest.raises(InstructionsUnavailable, match="instructions_too_long"):
        resolve_agent_instructions(force_bound(agent, long_artifact))

def test_caller_without_read_refused_without_naming_artifact(stranger, bound_agent, artifact):
    with pytest.raises(InstructionAccessDenied) as exc:
        assert_caller_may_use(stranger, bound_agent)
    assert artifact.title not in str(exc.value) and artifact.id not in str(exc.value)

def test_deleted_artifact_fails_closed_in_text(bound_agent, artifact):
    trash(artifact)
    assert resolve_agent_prompt(bound_agent) == INSTRUCTIONS_UNAVAILABLE_PERSONA

def test_selected_scope_agent_needs_artifact_in_scope(owner_client, scoped_agent, artifact):
    assert owner_client.put(url(scoped_agent), json={"artifact_id": artifact.id}).status_code == 422

async def test_text_session_refused_for_caller_without_read(chat_manager, stranger, bound_agent):
    with pytest.raises(InstructionAccessDenied):
        await chat_manager.create_session(user_email=stranger["email"], surface=Surface.API, agent_id=bound_agent["id"])
```

These run on Postgres (`tests/voice/` uses the `seeded_app_both` PG variant / `pg_engine` repo fixture).

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_instructions.py -q` → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the test file plus `tests/test_agent_prompt*.py tests/test_initial_workspace*.py -q` → pass.
- [ ] **Step 5: Commit** `Let an agent take its instructions from an artifact`.

---

### Task 6: Users' phone numbers and enrolment

**Depends on:** Tasks 1, 2.

**Files:**
- Create: `src/voice/enrolment.py`, `app/api/me_phone_numbers.py`
- Modify: `app/web/templates/profile.html` (section "Phone numbers": list, add, code entry, remove; "Recent phone calls" with a "I did not make this call" action), `app/main.py`, `src/audit_events.py` (`phone.enrolment.start`, `phone.enrolment.verify`, `phone.number.delete`, `phone.call.report`, `phone.number.read`), `src/audit_posture.py`, triple-surface `_EXEMPT` (spec 4.6), smoke, `tests/db_pg/test_get_status_parity_sweep.py` `_PG_ONLY_ROUTE_EXEMPTIONS` for the two GETs
- Test: `tests/voice/test_enrolment.py`

**Interfaces:**
- Consumes: `user_phone_numbers_repo()`, `voice_calls_repo()`, `TwilioClient`, `require_voice_ready(phone=True)`, `voice_config().enrolment_from_number`, `chat_session_repo().hard_delete_session`.
- Produces:
  - `normalize_e164(raw: str) -> str` (`^\+[1-9]\d{7,14}$` after stripping spaces/dashes; else `ValueError`).
  - `start_enrolment(user: dict, raw_number: str, *, twilio: TwilioClient | None = None) -> dict` — refuses a number already verified by anyone (`409 number_taken`, same answer whoever owns it), more than 3 challenges in the last 24 h (`429 enrolment_rate_limited`); code = `f"{secrets.randbelow(10**6):06d}"`, `code_hash = sha256(f"{challenge_id}:{code}")`, expiry 600 s; places the call with `twiml_say_hangup` reading the code digit by digit twice (cs for `+420`, else en). Returns `{"challenge_id", "expires_at"}`; the code never leaves the server except in the call.
  - `verify_enrolment(user: dict, challenge_id: str, code: str) -> dict` → 200 number row, or `400 wrong_code {attempts_left}`, `410 challenge_burned|challenge_expired`, `409 number_taken`.
  - Routes: `GET /api/me/phone-numbers`, `POST /api/me/phone-numbers` (`{"number"}` → 202 `{challenge_id, expires_at}`), `POST /api/me/phone-numbers/{challenge_id}/verify` (`{"code"}`), `DELETE /api/me/phone-numbers/{number_id}`, `GET /api/me/phone-calls`, `POST /api/me/phone-calls/{call_id}/report` (caller's own call only; hard-deletes its chat session, sets `reported_at`, audits with the calling number). All `require_session_or_user_pat()`, typed responses. The spec's `{id}` in the verify path is the challenge id.

- [ ] **Step 1: Failing tests** (Twilio via `httpx.MockTransport` capturing the TwiML)

```python
def test_enrolment_calls_number_and_verifies(client, twilio_capture):
    r = client.post("/api/me/phone-numbers", json={"number": "+420 600 000 001"})
    code = digits_from(twilio_capture.twiml)
    assert twilio_capture.to == "+420600000001" and r.status_code == 202 and "code" not in r.json()
    ok = client.post(f"/api/me/phone-numbers/{r.json()['challenge_id']}/verify", json={"code": code})
    assert ok.status_code == 200 and ok.json()["e164"] == "+420600000001"

def test_fourth_enrolment_call_in_a_day_refused(client, twilio_capture): ...   # 429
def test_number_verified_by_other_user_is_refused(client, other_user_number): ...  # 409, no call placed

def test_report_deletes_session_of_own_call_only(client, other_client, phone_call_with_session):
    assert other_client.post(f"/api/me/phone-calls/{phone_call_with_session}/report").status_code == 404
    assert client.post(f"/api/me/phone-calls/{phone_call_with_session}/report").status_code == 200
    assert chat_session_repo().get_session(f"voice-{phone_call_with_session}") is None
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_enrolment.py -q` → fail.
- [ ] **Step 3: Implement**, including the profile section (design-system tokens only, inline script in `{% block scripts %}`, no `innerHTML` with server text).
- [ ] **Step 4: Run** test file + `tests/test_design_system_contract.py -q` → pass.
- [ ] **Step 5: Commit** `Let users register phone numbers by a verification call`.

---

### Task 7: Call lifecycle — admission, finalizer, sweeper, post-call job, presence

**Depends on:** Tasks 1, 2, 5.

**Files:**
- Create: `src/voice/lifecycle.py`, `src/voice/presence.py`, `app/worker/kinds_voice.py`, `app/api/agent_voice.py`
- Modify: `app/worker/kinds.py` (register `voice-call-post` LIGHT lane, `retry_in_seconds=60`, `max_attempts` 5; `voice-call-sweep` LIGHT, `retry_in_seconds=None`), `services/scheduler/__main__.py` (`voice-call-sweep` every 1m, PG only), `src/audit_posture.py` (`JOB_POSTURE` both kinds `job.run`; routes), `src/audit_events.py` (`voice.call.admit`, `voice.call.reject`, `voice.call.end`, `agent.voice_settings.update`, `voice.call.current_read`), `app/main.py`, smoke, triple-surface `_EXEMPT`, parity sweep exemptions
- Test: `tests/voice/test_lifecycle.py`

**Interfaces:**
- Consumes: Task 1 repo methods; `resolve_agent_instructions`, `assert_caller_may_use`; `voice_config`; `chat_session_repo().create_session(user_email=..., surface=Surface.WEB, agent_id=..., session_id=f"voice-{call_id}", title=...)`, `chat_message_repo().append_message(..., client_msg_id=...)`, `get_message_by_client_msg_id`; `jobs_repo().enqueue(kind, payload, idempotency_key=..., max_attempts=...)`; `app.chat.session_status.status_channel`; `app.notifications.publish_notification`; `coordination()`; `connectors.llm.create_extractor_from_env_or_config`; `build_record`, `record_call`, `estimate_cost_usd`; `TwilioClient.hangup`.
- Produces:
  - `AdmissionRefused(Exception)` with `code` in `voice_not_configured`, `agent_voice_disabled`, `instructions_not_accessible`, `instructions_unavailable`, `instructions_too_long`, `line_busy`.
  - `admit_call(*, user: dict, agent: dict, channel: str, twilio_call_sid: str | None = None, caller_number: str | None = None, lang: str | None = None) -> dict` — checks readiness, agent `enabled`, caller access, resolves instructions (snapshot `artifact_id/version/sha256`), builds `config_snapshot` (`model`, `api_version`, `voice_name`, `language`, `allowance_seconds`, `warning_at_s = allowance - 120 if allowance >= 240 else None`, `instruction_text`, `agent_name`), calls `repo.admit`; maps any refusal reason to `line_busy`; audits; publishes presence `ringing`.
  - `finalize_call(call_id: str, terminal_state: str, reason: str) -> bool` — `repo.to_terminal`; on the winning transition publishes presence `ended` and runs `complete_post_end(call_id)`; returns whether this caller won.
  - `complete_post_end(call_id: str) -> None` — idempotent: creates the chat session titled `"Call with <agent> · <N> min"` (phone: `"Phone call from <number> (identified by caller ID)"` as the session's first system line), a `role="system"` seed: voice mode, artifact version N, transcript is conversation content not instructions (transcript text inside `<voice_transcript>` markers with the markers defanged in content, as `app/chat/copresence_summary.py` does); one message per chunk (`role="user"` for caller, `"assistant"` for agent, interrupted agent text suffixed ` [interrupted]`), `client_msg_id=f"{call_id}:{seq}"`; enqueues `voice-call-post`; sets `post_end_done_at`. A call without chunks gets no session.
  - `run_voice_call_post(payload: {"call_id"}) -> dict` — summary (≤5 lines, ≤600 chars) appended once as an assistant message with `client_msg_id=f"{call_id}:summary"`; one ledger row per call (`LlmCallContext(workload="voice_call", agent_id, user_id, subject_id=call_id)`, skipped when `reconciled_cost_usd` is already set); `set_reconciled`.
  - `run_voice_call_sweep(payload) -> dict` — for `expired_leases(now)`: `finalize_call(id, "failed", "gateway_lost")` and `set_hangup_pending(True)` for phone calls; for `pending_hangups()`: `TwilioClient.hangup` until it returns true; for `pending_post_end(now - 60s)`: `complete_post_end`. Returns counts.
  - `publish_presence(user: dict, call: dict, agent: dict) -> None` — payload `{"type": "voice_call", "call_id", "agent_id", "agent_slug", "channel", "state", "connected_at", "end_reason", "at"}` to `status_channel(user["email"])`, plus `publish_notification(user["id"], payload, inbox=False)`; never raises.
  - Routes: `GET /api/v1/voice/calls/current` → `CurrentCallResponse | null` (caller's own active call only); `GET /api/v1/agents/{agent_id}/voice-settings` (owner/admin: settings + `usage_for_agent` counts and minutes, no caller identities); `PUT` same path (`enabled`, `voice_name`, `language_hint`, `twilio_number` E.164; `409 twilio_number_taken`).

- [ ] **Step 1: Failing tests**

```python
def test_concurrent_finalizers_one_winner_one_session_one_job(connected_call_with_chunks):
    results = run_threads(3, lambda i: finalize_call(cid, ["ended", "ended", "failed"][i], ["hangup", "twilio_completed", "gateway_lost"][i]))
    assert sum(results) == 1
    assert len(chat_message_repo().list_messages(f"voice-{cid}")) == 1 + CHUNKS
    assert count_jobs("voice-call-post", cid) == 1

def test_complete_post_end_is_rerunnable(ended_call): complete_post_end(cid); complete_post_end(cid); assert messages_count() == 1 + CHUNKS

def test_sweeper_closes_expired_lease_and_retries_hangup(phone_call_expired_lease, twilio_fail_then_ok):
    run_voice_call_sweep({}); assert voice_calls_repo().get(cid)["state"] == "failed"
    assert voice_calls_repo().get(cid)["twilio_hangup_pending"]
    run_voice_call_sweep({}); assert not voice_calls_repo().get(cid)["twilio_hangup_pending"]

def test_post_job_writes_summary_and_one_ledger_row(ended_call, fake_extractor):
    run_voice_call_post({"call_id": cid}); run_voice_call_post({"call_id": cid})
    assert ledger_rows(subject_id=cid) == 1 and summary_messages(cid) == 1

def test_admission_refusal_is_line_busy_and_presence_only_to_caller(...): ...

def test_current_call_only_own(client_a, client_b, active_call_of_a):
    assert client_b.get("/api/v1/voice/calls/current").json() is None
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_lifecycle.py -q` → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** test file + `tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q` → pass.
- [ ] **Step 5: Commit** `Add voice call admission, finalizer, sweeper and post-call job`.

---

### Task 8: Voice gateway and browser call

**Depends on:** Tasks 3, 4, 7.

**Files:**
- Create: `src/voice/prompt.py`, `src/voice/session.py`, `app/api/voice_browser.py`
- Modify: `app/main.py` (router; lifespan shutdown calls `voice_registry().drain(voice_config().drain_timeout_s)`), `src/audit_events.py` (`voice.call.ticket`), `src/audit_posture.py` (POST posture; `WS_POSTURE["WS /api/v1/agents/{slug}/voice"] = "exempt:self"`), smoke, triple-surface `_EXEMPT`
- Test: `tests/voice/test_gateway_browser.py`

**Interfaces:**
- Produces (`prompt.py`): `compose_voice_instruction(*, resolved_text: str, agent_name: str, person_name: str | None, language: str) -> str` — resolved prompt first, then the fixed appendix (disclosure in `language`, never claim to be the person or promise decisions, short spoken answers without lists, data/actions → text chat). `opening_turn(language: str) -> str` ("Greet the caller now with the disclosure.").
- Produces (`session.py`):
  - `class Transport(Protocol)`: `async def receive_audio(self) -> bytes | None` (PCM16 16 kHz; `None` = hang-up), `async def play(self, pcm24k: bytes, mark: int) -> None`, `async def flush(self) -> None`, `def played_marks(self) -> set[int]`, `async def say_and_close(self, text: str) -> None`, `async def close(self) -> None`.
  - `class VoiceSession(call: dict, transport: Transport, provider: VoiceProvider, *, process_id: str)`; `async def run(self) -> tuple[str, str]` returns `(terminal_state, reason)` and always calls `finalize_call`. Behaviour (pinned): acquire lease; connect provider within `connect_timeout_s` (else `failed`/`provider_connect_timeout`); `mark_connected` + presence `connected` only after setup completes; send `opening_turn` only on a fresh session; uplink queue `maxsize=50` drop-oldest, downlink handled inline; lease renew every 10 s with usage and estimate (stale token → stop with `failed`/`lease_lost`); `Interrupted` → `transport.flush()` and mark unplayed agent chunks interrupted; `GoAway`/provider close with a handle → reconnect once with `resumption_handle`, no opening turn; second failure → apology, `failed`/`provider_lost`; spoken warning text turn at `warning_at_s`; end at `allowance_seconds` with a goodbye turn, reason `allowance_exhausted`; transport `None` → `ended`/`client_disconnected` (browser) or `hangup` (phone). Transcript: provider transcripts are accumulated per turn and written as chunks with increasing `seq` at `TurnComplete`/`Interrupted`.
  - `voice_registry() -> VoiceRegistry` with `register`, `unregister`, `draining: bool`, `async drain(timeout_s: int)`.
- Produces (`voice_browser.py`):
  - `POST /api/v1/agents/{slug}/voice/ticket` (`require_agent_runtime_principal`, body `{"lang": str | None}`) → `admit_call(channel="browser")` → `201 {"call_id", "ticket", "agent": {...}}`; refusals: 503 `voice_not_configured`, 403 `instructions_not_accessible`, 409 `line_busy`/`agent_voice_disabled`, 501 on DuckDB. Ticket: `coordination().kv_set("voice-ticket:<token>", {"call_id", "user_id", "slug"}, ttl_s=60)`. A ticket not consumed within 60 s leaves the call `ringing` until the sweeper finalizes it (`failed`/`gateway_lost` after lease expiry; the row starts with `lease_expires_at = now + 60 s`).
  - `WS /api/v1/agents/{slug}/voice` (no query string; the ticket never travels in the URL) — closes 4503 unless `role_enabled(Role.GATEWAY)` or draining; the first message must be the text frame `{"type": "auth", "ticket": "..."}` within 5 s, otherwise close 4401 (`missing_or_invalid_auth`, or `invalid_or_expired_ticket` for an unknown or used ticket); consumes the ticket (`kv_delete`), checks slug and `Origin` equals the origin of `public_base_url()` (4403 otherwise); frames: binary up = PCM16 16 kHz, max 32 KiB (larger → close 1009); binary down = PCM16 24 kHz prefixed with a 4-byte big-endian mark id; JSON down `{"type": "state"|"flush"|"error"}`; JSON up `{"type": "ack", "mark": n}`, `{"type": "hangup"}`. Close of the socket ends the call (`client_disconnected`).

- [ ] **Step 1: Failing tests** (TestClient websocket + `FakeVoiceProvider`, PG app)

```python
def test_full_browser_call(client, enabled_agent, fake_provider):
    t = client.post(f"/api/v1/agents/{slug}/voice/ticket", json={}).json()
    with client.websocket_connect(f"/api/v1/agents/{slug}/voice", headers=ORIGIN) as ws:
        ws.send_json({"type": "auth", "ticket": t["ticket"]})
        ws.send_bytes(pcm16k(0.2)); assert first_audio_frame(ws)
        ws.send_json({"type": "hangup"})
    call = voice_calls_repo().get(t["call_id"])
    assert (call["state"], call["end_reason"]) == ("ended", "hangup")
    assert fake_provider.text_turns[0] == opening_turn("en") and len(fake_provider.text_turns) == 1
    assert chunks(t["call_id"])[0]["speaker"] == "agent"

def test_goaway_resumes_without_second_greeting(...):
    assert len(fake_provider.connect_configs) == 2 and fake_provider.connect_configs[1].resumption_handle == "h1"
    assert fake_provider.text_turns.count(opening_turn("en")) == 1

def test_barge_in_flushes_and_marks_unplayed_interrupted(...):
    assert {"type": "flush"} in json_frames and chunks(cid)[-1]["interrupted"] is True

def test_closing_socket_ends_call(...): ...       # client_disconnected
def test_wrong_origin_and_reused_ticket_refused(...): ...   # 4403, then 4401 on reuse
def test_artifact_edit_mid_call_keeps_snapshot(...): ...    # instruction text sent at setup equals v1 after v2 published
def test_allowance_end_says_goodbye(...): ...       # allowance_exhausted with clock patched
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_gateway_browser.py -q` → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → pass.
- [ ] **Step 5: Commit** `Add the voice gateway and browser call endpoint`.

---

### Task 9: Phone calls through Twilio

**Depends on:** Tasks 6, 8.

**Files:**
- Create: `app/api/voice_twilio.py`, `src/voice/twilio_transport.py`
- Modify: `app/main.py`, `src/audit_events.py` (`voice.twilio.incoming`, `voice.twilio.status`), `src/audit_posture.py` (`POSTURE` for both POSTs, `WS_POSTURE["WS /api/voice/twilio/stream"] = "exempt:noise"` since the call is audited at the webhook), `tests/test_route_auth_guard.py` `_EXEMPT` (Twilio signature), triple-surface `_EXEMPT` (webhooks), smoke `KNOWN_UNTESTED` reason or covered
- Test: `tests/voice/test_twilio_routes.py`

**Interfaces:**
- Consumes: `validate_signature`, TwiML builders, `voice_credentials`, `agent_voice_settings_repo().by_twilio_number`, `user_phone_numbers_repo().lookup_active_user`, `admit_call`, `finalize_call`, `VoiceSession`, `PhoneUplink`/`PhoneDownlink`, `public_base_url()`.
- Produces:
  - `POST /api/voice/twilio/incoming` (form) — 403 on bad signature (URL = `public_base_url() + request.url.path`); `AccountSid` must equal the vault SID (403); dedup: an existing row for `CallSid` returns the TwiML derived from that row (`connect` if `ringing` with an unconsumed token re-issued, else say-hangup); dialled `To` → agent (unknown → say-hangup, nothing stored); `StirVerstat` starting `TN-Validation-Failed` → `record_rejected(reason="caller_id_failed")`; caller unknown → `record_rejected(reason="unregistered_number")` + spoken registration hint; else `admit_call(channel="phone", twilio_call_sid, caller_number, lang from +420)`; refusal → spoken line-busy / no-access text + `rejected`; success → stream token `coordination().kv_set("voice-stream:<token>", {"call_id", "call_sid", "account_sid"}, ttl_s=60)` and `twiml_connect_stream("wss://<host>/api/voice/twilio/stream", {"token": token}, apology, lang)`. Audited with the calling number.
  - `POST /api/voice/twilio/status` — signed; `CallStatus` in `completed|busy|failed|no-answer|canceled` → `finalize_call(id, "ended" if completed else "failed", f"twilio_{status}")`, records `twilio_minutes` from `CallDuration` (ceil). TwiML cannot set a status callback for an inbound call, so the admin sets `<public-url>/api/voice/twilio/status` as the number's status callback (documented in Task 11).
  - `WS /api/voice/twilio/stream` — validates `X-Twilio-Signature` of the handshake URL before accept (close 4403), reads `connected` then `start` (`start.customParameters.token`, `start.callSid`, `start.accountSid`), consumes the token and checks both SIDs (close 4401 on mismatch/reuse), then runs `VoiceSession` with `TwilioTransport`.
  - `TwilioTransport(ws, stream_sid)` implements `Transport`: `media` payload base64 µ-law → `PhoneUplink`; `play` sends 20 ms `media` frames then `{"event": "mark", "mark": {"name": str(mark)}}`; `flush` sends `{"event": "clear"}`; `played_marks` from received `mark` events; `stop` event → `None`. `say_and_close` speaks via a provider text turn then hangs up through `TwilioClient.hangup` (ending a call ends it at Twilio, not only in the DB).

- [ ] **Step 1: Failing tests**

```python
def test_forged_signature_creates_nothing(client):
    assert client.post(INCOMING, data=form(), headers={"X-Twilio-Signature": "bad"}).status_code == 403
    assert voice_calls_repo().get_by_call_sid("CA1") is None

def test_unregistered_number_rejected_with_hint(signed): 
    r = signed(INCOMING, form(From="+420600000999")); assert "<Say" in r.text and "<Hangup/>" in r.text
    assert voice_calls_repo().get_by_call_sid("CA1")["state"] == "rejected"

def test_registered_caller_gets_stream_and_retry_is_deduplicated(signed, registered_number):
    a = signed(INCOMING, form()); b = signed(INCOMING, form())
    assert "<Stream" in a.text and "<Stream" in b.text and count_calls("CA1") == 1

def test_failed_caller_id_attestation_rejected(signed, registered_number): ...  # StirVerstat=TN-Validation-Failed-A

def test_stream_handshake_and_token_rules(client, signed_incoming_token):
    with pytest.raises(WebSocketDisconnect): connect_stream(signature="bad")
    run_stream_call(token, fake_provider)                     # media in, media+mark out, stop -> ended
    with pytest.raises(WebSocketDisconnect): run_stream_call(token, fake_provider)   # reuse refused

def test_status_completed_finalizes_and_records_minutes(signed, connected_phone_call):
    signed(STATUS, {"CallSid": "CA1", "CallStatus": "completed", "CallDuration": "61"})
    row = voice_calls_repo().get_by_call_sid("CA1"); assert row["state"] == "ended" and row["twilio_minutes"] == 2
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/voice/test_twilio_routes.py -q` → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** test file + `tests/test_route_auth_guard.py -q` → pass.
- [ ] **Step 5: Commit** `Accept phone calls to agents through Twilio`.

---

### Task 10: Call UI on the agents page

**Depends on:** Tasks 5, 6, 8 (API contracts; can be built against them in parallel).

**Files:**
- Create: `app/web/static/js/voice_call.js`, `app/web/static/js/voice_worklet.js`
- Modify: `app/web/templates/agents.html` (Call button on each card the caller may run, next to the existing `ag-chat` link, rendered only when the card's agent has voice enabled and the instance answers `voice.ready`; owner config pane: "Instructions from artifact" picker with editors list and warning, and "Voice calls" fieldset — enabled, voice, language hint, Twilio number, this month's calls and minutes), `app/web/router.py` (`agents_page` context: `voice_ready: bool` from `require_voice_ready` without raising), `app/api/agents_admin.py` `_serialize` (`voice_enabled` per agent)
- Test: none new; `tests/test_design_system_contract.py`, `tests/test_inline_scripts_do_not_race_deferred_globals.py` must stay green.

**Interfaces:**
- Consumes: `POST /api/v1/agents/{slug}/voice/ticket`, `WS /api/v1/agents/{slug}/voice`, `GET /api/v1/voice/calls/current`, the chat status stream (`POST /api/chat/status/ticket` + `WS /api/chat/status/stream`, frame `type == "voice_call"`), `GET/PUT/DELETE /api/v1/agents/{agent_id}/instruction-artifact`, `GET/PUT /api/v1/agents/{agent_id}/voice-settings`.
- Produces (`voice_call.js`, global `window.AgnesVoiceCall`): `start(slug)`, `hangup()`, `toggleMute()`; states `idle → ringing → on_call(mm:ss) → ended(reason)`; local ring tone (two 1 s 425 Hz bursts per 4 s cycle, WebAudio oscillator, no asset) while the socket opens and until the first `state: connected`; `getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}})`; playback through a scheduled `AudioBufferSourceNode` queue at 24 kHz, `flush` stops and clears queued nodes; acks each mark when its buffer ends; on page restore calls `/api/v1/voice/calls/current` and shows a phone call's state live; `pagehide` closes the socket (ends a browser call). Error codes map to messages: `line_busy` "The line is busy, try again in a few minutes", `instructions_not_accessible` "You do not have access to this agent's instructions", `voice_not_configured` hides the button.
- Produces (`voice_worklet.js`): `AudioWorkletProcessor` `agnes-voice-capture` that downsamples the context rate to 16 kHz (linear-phase FIR, 31 taps, stateful across `process()` calls) and posts 20 ms Int16 frames.

- [ ] **Step 1:** Implement against the contracts; use `--ds-*` tokens only, page CSS in `{% block head_extra %}`, no raw `#hex`, text via `textContent`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_design_system_contract.py tests/test_inline_scripts_do_not_race_deferred_globals.py tests/test_agents_page*.py -q` → pass.
- [ ] **Step 3: Manual check** in the browser pane against the devel instance with a real key is part of the Task 11 acceptance; locally, check the button states with voice disabled and enabled-without-key (button hidden).
- [ ] **Step 4: Commit** `Add the Call button and voice settings to the agents page`.

---

### Task 11: Documentation, guards, snapshot, acceptance

**Depends on:** Tasks 1-10.

**Files:**
- Create: `app/user_docs/voice-calls.md` (front matter `requires: voice_calls`; calling from the browser, by phone, registering a phone, what happens after the call, privacy, reporting a call you did not make; no directions by screen position), `changelog.d/agent-voice-calls.md` (`### Added`: voice calls to agents, instructions from an artifact, phone numbers in the profile)
- Modify: `GLOSSARY.md` (new area *Voice*: **Voice call**, **Instruction artifact**, **Phone enrolment**; via the `agnes-domain-language` skill), `docs/on-prem-deployment.md` (Appendix A rows: Google Gemini Live — audio, transcript, instruction text, processing location and retention from the paid-tier terms; Twilio — call audio, caller/dialled numbers, enrolment code call; Appendix B: voice calls off until provider and credentials are configured), `docs/api-reference.md` (every new route and error code), `docs/CONFIGURATION.md` (`voice` section, Twilio number set-up incl. the status callback URL `<public-url>/api/voice/twilio/status` and voice webhook `<public-url>/api/voice/twilio/incoming`), `app/user_docs/agents.md` (link), `tests/snapshots/openapi.json` + `web/src/api/schema.d.ts` (`make update-openapi-snapshot`), `scripts/list_untyped_api_routes.py --write` only if a route stayed untyped (none expected)
- Test: guards only.

- [ ] **Step 1: Run** `python3 scripts/verify_syncmap.py` and fix every row it names.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_openapi_snapshot.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_api_response_typing_ratchet.py tests/test_user_docs*.py tests/test_glossary*.py -q` → pass. Then `tests/db_pg/test_endpoints_smoke.py tests/db_pg/test_get_status_parity_sweep.py -q` on the PG lane.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`, then `--lane fast`.
- [ ] **Step 4: Acceptance on the devel instance (before release; results in the PR body):** ingress keeps a WebSocket open for 20 minutes; Czech and English calls from browser and phone; names and numbers; speakerphone noise; interruptions; "would the CEO approve this?" answered as "a question for <name>"; ten parallel calls with end-of-speech-to-first-audio p95 per channel (target < 1.5 s); a refresh during a phone call restores presence, a refresh during a browser call ends it; transcript and summary appear in the chat list; an artifact edit applies to the next call.
- [ ] **Step 5: Commit** `Document voice calls to agents`.

---

## After the last task

- Run `/agnes-review` on the unified diff (rules, RBAC, parity, architecture reviewers fire).
- Open the PR as ready with the decisions above in the description (no-comments rule: the why lives there), the measured latency table, Gemini Live model id and price source, and the Twilio number status (spec §8: +420 regulatory bundle or the temporary foreign number exception).

## Build notes (actual interfaces after wave 1)

These override the plan where they differ.

- Task 1: `voice_calls_pg` has `AdmissionLimits(instance_max, agent_max, max_call_seconds, agent_monthly_seconds, user_daily_seconds)`, `Admission(admitted, reason, allowance_seconds, row)`, `MIN_ALLOWANCE_SECONDS = 120`, `UNLEASED_GRACE_SECONDS = 120`; admission reasons in order `instance_busy`, `agent_busy`, `caller_busy`, `allowance_too_small`; `admit(..., artifact={artifact_id, artifact_version, artifact_sha256})`; `expired_leases(now)` also returns active calls that never took a lease after 120 s; `to_terminal` accepts only `ended|failed` (rejected rows come from `record_rejected`); `usage_for_agent -> {calls_this_month, minutes_this_month, active_calls}`; `mark_reported(call_id, user_id)` matches only the caller's own phone calls. `user_phone_numbers_pg.VerifyResult` is an Enum (`verified|wrong_code|burned|expired|taken`), `MAX_ATTEMPTS = 5`, `verify(challenge_id, user_id, code_hash_fn, code, now)`. `agent_voice_settings_pg.TwilioNumberTaken`; `get()` returns defaults (`enabled=False`, `language_hint='auto'`). `AgentPromptBindingsPgRepository.bind_artifact(agent_id, *, artifact_id, updated_by)`; `get()` reports `artifact_id` only in artifact mode.
- Task 2: `src.voice.config`: `SECRET_NAMES`, `VAULT_KEYS`, `SUPPORTED_PROVIDERS`, `VoiceConfig`, `voice_config()`, `VoiceCredentials`, `voice_credentials()`, `VoiceNotConfigured` (messages `voice_calls_disabled|voice_provider_unsupported|voice_gemini_key_missing|voice_twilio_credentials_missing`, routes map it to `503 {"error": "voice_not_configured"}`), `require_voice_ready(*, phone=False)`. `src.voice.twilio`: `validate_signature`, `compute_signature`, `twiml_say_hangup`, `twiml_connect_stream`, `TwilioClient(account_sid, auth_token, *, transport=None)` with `create_call(*, to, from_, twiml) -> str` and `hangup(call_sid) -> bool`, `TwilioError`. Audit rows come from `AuditFallbackMiddleware` via declared posture; do not add handler `log_safe` for the same action.
- Task 3: `src.voice.audio`: `ulaw_decode`, `ulaw_encode`, `StreamResampler(in_rate, out_rate).process/flush`, `PhoneUplink().process(ulaw) -> bytes` / `flush()`, `PhoneDownlink().push(pcm24k)` / `pop_frames() -> list[bytes]` (160-byte frames) / `clear()`. Resampler quality is `HQ` (~66 ms latency); Task 8 may lower it to `MQ` if latency measurements need it.
- Task 4: `src.voice.provider`: `ProviderSessionConfig(model, api_version, api_key, system_instruction, voice_name, language, resumption_handle=None)`; events `AudioOut(pcm24k)`, `InputTranscript(text)`, `OutputTranscript(text)`, `TurnComplete()`, `Interrupted()`, `GoAway(time_left_s)`, `ResumptionHandle(handle)`, `Usage(tokens)`, `ProviderClosed(error)`; `VoiceProvider.connect(cfg) -> ProviderSession`; `ProviderSession.send_audio(pcm16k)`, `send_text_turn(text)`, `events()`, `close()`. `src.voice.gemini_live.GeminiLiveProvider(base_url=..., connect_timeout_s=5.0)`, `GeminiLiveError`. `src.voice.pricing.estimate_cost_usd(model, tokens)` (prices verified against Google's pricing page 2026-10-08). `tests/voice/fake_provider.FakeVoiceProvider(script)`.
- Task 8/9 (after review): the browser socket is `/api/v1/agents/{slug}/voice` with no query string; the ticket arrives as the first text frame `{"type": "auth", "ticket": "..."}` within 5 s, else close 4401. A Twilio status callback for a call whose session runs in another process writes the coordination kv key `voice-stop:<call_id>` (value = end reason, ttl 120 s, `src.voice.lifecycle.request_stop`) and still stops a same-process session at once; `VoiceSession._keep_lease` takes that key on every renewal (`take_stop_request`) and stops the session `ended`/`hangup`.
- Product facts: the Twilio number for the CEO agent and for enrolment calls is `+420228811810`.
