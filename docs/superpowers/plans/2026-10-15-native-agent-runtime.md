# Native Agent Runtime Implementation Plan

> **Decision update (2026-10-16).** Kai is **not** removed. The native runtime
> ships as the existing opt-in `chat.provider: docker` with the default left at
> `kai-agent`, every native code path gated on the provider shape, and existing
> conversations handed over across a provider switch in both directions. Where
> this document says "remove Kai" or describes a retired-runtime refusal, the
> plan in `docs/superpowers/plans/2026-10-16-native-chat-runtime-opt-in.md`
> supersedes it; the architecture of the native runtime itself stands.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Remove Kai from the live Agnes stack and deliver a verified local SDK-driven application with reproducible comparison evidence.

**Architecture:** Retain the Docker execution boundary and Agnes broker, permission and event contracts. Add an OpenAI Agents SDK loop beside the existing Claude SDK loop, then choose the default from measured results. Remove Kai integrations after shared behavior has a native home.

**Tech Stack:** Python, FastAPI, Postgres, Docker/apps-runner, Claude Agent SDK, OpenAI Agents SDK, existing React/Jinja UI and Playwright.

**Spec:** `docs/superpowers/specs/2026-10-15-native-agent-runtime-design.md`

## Finalization scope

The latest instruction is to finish the best candidate available so far. The selected candidate is native Docker with Claude Agent SDK as the default; retain the implemented OpenAI alternative without expanding the experiment. Finish the identified lifecycle and execution-limit fixes, verify the local application and leave the Claude demo open. Further SDK/compaction experiments are deferred. This delivery decision does not establish the original 50% feature, speed or stability thresholds.

## Current delivery and acceptance result

The local implementation removes the active Kai engine dependency and runs both SDK paths in native Docker sandboxes. Claude remains the default for existing plugin compatibility. OpenAI Agents SDK works with Gemini through Vertex; the two model configurations are functional alternatives, not a controlled SDK speed comparison. The requested improvement of at least 50% in features, speed and stability is **not demonstrated**, so the overall acceptance target remains open.

The measured production image is `sha256:cfb805918b70a71818958b5a6f8e702e0b4deb21fe87247a4086612becc44a29`; its wheel SHA-256 is `f8523017b7f455f33b1afd5cfd9731b1332ff19facafd2574d28c58e5eba8c73`. All 223 applicable production requirements and 18 captured runtime source files were verified in both running native applications. This measured image remains unchanged. The final Claude demo uses the later lifecycle-fix image described below.

Five original conversation slots per side were retained. Native completed all 15 tasks; genuine Kai completed 12 tasks in four conversations. Its fifth attempt was refused before model/sandbox admission by its additional three-messages-per-30-seconds limit. That attempt was not replaced. The seven unexecuted slots then used an explicitly recorded, equal 31-second pause before each conversation, outside timing. All seven passed. There are four complete matched pairs, of which three have equal added pacing.

| Metric | Kai median, four matched pairs | Native median, four matched pairs | Reduction |
|---|---:|---:|---:|
| First submitted answer, terminal frame | 4.576 s | 4.574 s | 0.04% |
| Follow-up answer, terminal frame | 1.296 s | 0.775 s | 40.17% |
| CSV task, terminal frame | 6.556 s | 5.399 s | 17.65% |
| CSV task, observed successful download | 6.679 s | 5.475 s | 18.03% |

For the three equally paced pairs, the corresponding reductions are 13.66%, 40.81%, 26.76% and 26.71%. These percentages compare cohort medians; separate paired-percentage distributions are retained in the evidence. Cold excludes page-open time and permits UI prewarming; download observation occurs after terminal completion. All 27 successful turns were individually matched by turn ID to 45 settled ledger rows with requested and returned Opus 5.5, Vertex, HTTP 200 and complete streams. SDK/CLI, prompt construction and cache use differ, so this is a small local product-stack comparison. The roughly 80% paired ledger-estimate cost reduction is influenced by context/cache differences and is not a verified provider-billing saving.

Final live checks passed for natural-language builder proposal/save/preview, private Claude plugin command/hook/subagent delivery, excluded agent scope, the corrected warm plugin refusal and readable old Kai history. The final plugin refusal has no tool frames, no newly created marker file and no post-revocation model row. The raw error includes a client message ID, but the observer did not retain the outgoing envelope for an independent echo comparison. Its exact readOnly DOM property was also not captured before archive; that shared UI behavior was directly observed in the migration clone. The earlier failed probes and observer corrections remain separate evidence.

Actual Chrome now contains fresh completed Czech CSV journeys at `http://127.0.0.1:19103/chat?session=chat_0399e8afc1db` (Claude) and `http://127.0.0.1:19101/chat?session=chat_738e44265473` (OpenAI Agents/Gemini). Both display A=350, B=50 and C=75, a file card and an available composer; both local API downloads returned the exact 42 bytes and both sessions are idle. The browser download-event observer itself timed out, so it is not claimed as download-completion evidence. These two journeys occurred after, and outside, the benchmark.

Sanitized raw samples, per-turn ledgers, both pacing strata, failed attempts, screenshots and source hashes are preserved in `/Users/renatmagadiev/.codex/tmp/agnes-native-runtime-evidence`, with the final comparison under `genuine-kai-comparison/`. The capability matrix explicitly retains untested and partial contracts. Complete feature parity, long-duration/fleet reliability and all three 50% targets remain unproven. Known old Kai conversations remain readable but require a new native conversation; remote-only files must be exported from the old deployment.

## Post-measurement lifecycle finding

A later inventory found replacement native sandboxes for archived samples `chat_ed5179e6e8ad` and `chat_f5f311b4eb47`. The original cleanup checks proved only that the measured container IDs disappeared; they did not prove no replacement or zero resource carryover. Preserve the historical timing data, but treat this as an additional limitation of that comparison.

A live no-inference probe also reproduced it: archive returned HTTP 204, the original container disappeared immediately, and a replacement was running at both +1 and +5 seconds. The source regression reproduces the defect without an LLM: `release_allocated_sandbox` destroyed an ACTIVE session through paused eviction while its crash watchdog still ran, producing a second sandbox. The fix serializes release with activation/resume, ends the watchdog before destroying the sandbox, and requires positive termination verification before removing its stored reference. An unsuccessful teardown retains that reference for a retry. The targeted lifecycle checks passed (8), and the manager, takeover and Chats page regression lane passed (309). The final image subsequently passed the same live probe: no replacement immediately, at +1 second or at +5 seconds while the socket remained open. The three recorded leaked fixtures were archived through the normal API and had no remaining containers after five seconds. This does not establish that all archive/concurrent-restore races are resolved. Evidence: `archive-lifecycle-followup/` in the local evidence directory.

## Final local candidate delivered

The final Claude application uses `sha256:b6e6012806fe81b14c59a18ee9d71f552ebd2322bae45dcc90a44289c0bb8b17` (tag `lifecycle-fix`) and wheel SHA-256 `1e02afc4fadfb700e14ca8e5e16516f2eeb9bbe64b11d90632893f4d8d0337e1`. Its complete canonical Dockerfile build passed. All 223 applicable locked production requirements matched; all 18 frozen runtime source hashes matched the running application. The new sandbox's installed runner hash independently matched the final source.

The foreground Bash deadline correction passed 145 related tests, including three tests using the actual pinned Claude SDK and real subprocesses. Timeout-auto-backgrounded commands are stopped through the public SDK API; explicit background work and approval waits remain distinct. MCP per-server overrides and other native tools are not certified under a universal hard execution limit. A failed stop is surfaced as uncertain. Raw probes, the earlier failed approaches and the precise limitations are retained under `tool-deadline-finalization/`.

Actual Chrome completed a fresh Python CSV task on the final image at `http://127.0.0.1:19103/chat?session=chat_9a87631ae2b8`. A=350, B=50 and C=75 appeared in the UI; the authenticated application download returned the exact expected 42 bytes. REST state was idle, and a normal page reload retained the completed transcript and file card. This tab is left open. The existing OpenAI/Gemini demo and previous histories remain available; their earlier running sessions are not claimed to have hot-loaded the new runner.

The first local startup after this build failed because the private Docker disk filled. Only identified build-cache records and unused superseded test images were removed; databases, chat histories, current demo sandboxes and the measured images were preserved. Startup then succeeded. This environmental failure is retained in the finalization record and is not a product benchmark failure.

This completes the latest request to finish the best current candidate. No deployment, commit, push or PR was performed. The original 50% targets remain unproven, and the small benchmark retains its archive-replacement/resource-carryover qualification. No additional timing samples were collected after these final lifecycle fixes.

## Global constraints

- Baseline `376c1c36b85dc500cf3de7ddfb813bb71c9eb7dc`; local work only.
- No new configuration environment variables; runtime settings and vault secrets.
- No comments or explanatory docstrings in new/changed product code.
- Preserve authorization, audit, budgets, model pins and frontend event contracts.
- Tests only for basic new behavior, real regressions, security or concurrency.
- Measure rather than assume the requested 50% improvement in all three dimensions.
- No credential values in logs, reports, process arguments, source or browser artifacts.

## Review focus

1. Stopping during a pending approval or upstream stream cannot continue an action.
2. Reconnecting or retrying an acknowledged turn cannot duplicate external effects.
3. OpenAI request fields cannot bypass scoped tools, model pins or usage accounting.
4. A native resumed workspace cannot reveal another user's files or lose filtered memory.
5. Legacy Kai configuration cannot silently keep or recreate the removed services.

### Task 1: Baseline and isolated local test environment

**Files:** Evidence under the local task directory; `scripts/dev/` only if a reusable harness is warranted.
**Consumes:** Reference commit and the existing E2E/UI fixtures.
**Produces:** Private baseline checkout, isolated Postgres/apps-runner/application, raw baseline JSON and capability matrix.

- [x] Preserve reference source before edits and record SDK/CLI/image versions.
- [x] Start an isolated stack with loopback ports and unique networks; confirm no production data or credentials enter fixtures.
- [x] Run reference smoke and selected existing chat/broker tests, one heavy lane at a time.
- [x] Establish live-provider readiness and a live Kai reference if available; label any unavailable comparison.
- [ ] Record baseline cold/warm, tool, cancellation, reconnect and builder journeys without changing their definitions after results.

### Task 2: Shared foundation MCP and native-only runtime

**Files:** `app/api/kai.py`, new `app/api/sandbox_foundation.py`, `app/api/broker.py`, `app/chat/config.py`, `provider.py`, `manager.py`, `kai_engine_files.py`, `kai_engine_provider.py`, `workdir.py`, `readiness.py`, `app/main.py`, corresponding existing tests.
**Consumes:** Current native provider and authorization helpers.
**Produces:** A Docker-native runtime with the same `SandboxHandle` protocol and shared foundation token/forwarding helpers, no imports of Kai modules.

- [x] Move `_mint_mcp_access_token` and `_forward_mcp_request` plus required shared authorization code into `sandbox_foundation.py`, preserving signatures and native fail-closed behavior; redirect the existing broker caller.
- [x] Exercise existing foundation authorization tests and a missing/expired-ticket refusal.
- [x] Remove Kai provider/file/manager branches; retain independent external `kai-memory` semantics.
- [x] Bring data overview, filtered memory and relevant workspace restore into native preparation where missing.
- [ ] Test native files/uploads, profile scope, stop/approval/question and restart paths. Preserve regression assertions that describe user contracts.

### Task 3: OpenAI broker and SDK loop

**Files:** New `app/api/broker_openai.py`, `app/chat/openai_runner.py`, `app/api/admin_chat_openai_key.py`; `app/api/broker.py`, `app/chat/relay.py`, `runner.py`, `harness.py`, `app/main.py`, admin/config/CLI/audit registries; `pyproject.toml`, `uv.lock`, sandbox Dockerfile.
**Consumes:** Existing broker ticket identity, agent policy and budget helpers, ApprovalGate/QuestionGate/TurnStopSignal, native workspace and event sink.
**Produces:** `/api/broker/openai/v1/responses`, loopback `/openai/v1/responses`, and `openai-agents` harness with the same inbound/outbound runner frames.

- [ ] Add a genuine new-feature/security test for a valid response, missing credential, rejected model/tool and an interrupted stream; observe the pre-implementation failure.
- [x] Implement vault-backed OpenAI secret administration and a fixed-upstream streaming broker with existing policy/usage/audit rules.
- [x] Extend relay routing with the existing main ticket and no real key in the sandbox.
- [x] Implement `openai_agent_loop(queue, workdir, *, tool_calls_per_turn=50, gate=None, question_gate=None, stop_signal=None)` using OpenAI Agents SDK, the shared gates and exact existing frame contract.
- [x] Register the harness, install the pinned SDK in the sandbox and update the lock deliberately.
- [ ] Verify real SDK calls, scoped MCP, file/shell tools, approvals/questions, stop, continuation, structured outputs and cost/latency accounting; do not silently downgrade unsupported behavior.
- [ ] Compare against the Claude runner and select a default only from evidence.

### Task 4: Remove operational Kai wiring and synchronize surfaces

**Files:** Active compose/Terraform/upgrader files, `services/apps_runner/kai_sandbox_gateway.py`, E2B key API/CLI/sync script, admin React/Jinja mirrors, active docs and C4 DSL.
**Consumes:** Native runtime behavior from Task 2 and selected harness from Task 3.
**Produces:** Installation and upgrade paths that cannot start Kai/E2B engine components; clear migration diagnostics and native configuration.

- [x] Remove engine/database/migrator/gateway/host-JWT/E2B-key runtime dependencies from install, upgrade and admin surfaces.
- [x] Exercise config/migration diagnostics against a legacy Kai configuration and preserve unrelated external contracts.
- [x] Update both frontend heads where the page manifest declares a mirror, audit/API/CLI registries, on-prem destinations and C4 relationships.
- [x] Add the changelog fragment; generate and check the C4 model and verify the change sync-map.

### Task 5: Integrated verification, performance and Chrome delivery

**Files:** Reproducible measurement runner and raw evidence; final result document.
**Consumes:** Complete candidate and unchanged reference.
**Produces:** Verified app URL, actual Chrome tab and candid metric report.

- [x] Run the repository smoke lane and relevant targeted integration/security/concurrency tests; run frontend checks/build.
- [ ] Run the fixed live and synthetic experiment suites separately, alternating candidates and reporting all samples/failures.
- [ ] Verify actual Chrome chat, artifact download, approvals, cancellation, reconnect and agent-builder preview.
- [x] Independent review of authorization, cancellation/replay and removal coverage; fix observed defects and rerun affected checks.
- [ ] Reconcile each requested acceptance criterion, including the 50% thresholds, with evidence. Missing thresholds remain open, not converted into success.
- [x] Open the live local app in Chrome and leave its isolated services available for the user.

## Verification checkpoint

Implementation checkboxes record source changes and their focused checks, not a completed acceptance result. The Claude harness remains the default; no evidence-based switch of the product default has been made.

The initial reference ran the native Docker fake runner before a local Kai fixture was available. Synthetic UI timing therefore cannot establish an SDK or Kai improvement. The image dependencies also differ from the local lock; raw evidence records those versions.

Vertex ADC authentication and an actual OpenAI Agents SDK function-tool roundtrip with Gemini 3.8 Flash succeeded. GPT-OSS first exposed provider 429/500 errors, then a real UI exact-answer mismatch. The Claude SDK separately completed a synthetic MCP tool and history follow-up using the existing local CLI login. These different models, endpoints and tasks are readiness evidence, not a matched benchmark. No production credentials were copied into the fixture or sandbox; the development ADC file is mounted read-only only in the candidate application.

The first live UI run exposed a broken prompt symlink after session-private context materialization. Exact-source copies fixed that layout without relaxing the instruction-loader boundary. Linux process supervision passed detached-child, double-fork/setsid and unrelated-process preservation checks; these scoped cancellation checks do not certify every Stop path in the product.

The final smoke lane passed 742 tests with six skips. A subsequent focused lane passed 17 authority, model-policy and budget-ledger tests. The final private-workspace filtering change passed 113 session-file and feature-flag tests, and the broker disconnect change passed 22 broker tests. These overlapping suites are separate evidence, not an additive test total.

The live Gemini UI exercised exact-answer recall, native Python, the governed CLI, exact-byte CSV downloads, denial of a mutating command, a pending question surviving reload, and Stop during a real process. Process disappearance and a stopped heartbeat support the last claim. A completed CSV was read again after an application restart. The latest package also hides and denies direct access to private SDK history. These are bounded journeys, not blanket coverage of every contract in the 30-item matrix.

A disposable agent with a USD 0.01 run cap completed its first call and rejected the next dispatch with `run_budget_exhausted`; no new ledger row appeared. The first call's USD 0.12111 is an estimate using fallback rates, not verified Vertex billing. The cap prevents a subsequent dispatch after observed spend and does not bound the cost of an already admitted call.

Chrome contains the live local app at `http://127.0.0.1:19101/chat`. Cold Stop completed without a tool call or delayed marker file; the sandbox stayed idle for reuse. The agent builder saved edited instructions before Preview, returned the exact instructed marker, created a new session on Restart, returned to idle after Stop, and answered a follow-up. These observations do not cover natural-language builder edits or every reconnect/retry path.

An independent authentication-enforcing fixture ran the actual SDK with two non-admin actors. Owner and reader saw their different catalog grants; removing the reader's data grant removed both test markers from the next raw tool result in the same warm session. Foreign-session access and new-session creation after removal of an agent grant returned 404.

The separate fixtures exposed a pre-existing shared-daemon problem: orphan discovery listed all labelled sandboxes, so a gateway with a different database could destroy another instance's sandbox. A baseline gateway log proves that it removed the authority fixture's container after the three scoped catalog results had completed. Later lifecycle observations are inconclusive, and concurrent-fixture timing and long-lived stability cannot be used as acceptance evidence. Network-scoped discovery/capacity and isolated scheduling of the unchanged reference are required before rerunning affected journeys.

The controlled budget refusal also exposed a terminal-frame defect: the broker blocked the upstream call, but the SDK runner exited without closing the UI turn. A focused correction keeps the runner available and emits the refusal plus terminal completion; four SDK/manager regression cases passed. On the final pinned runtime, the live refusal and `done` arrived in 234 ms, REST state returned to idle, and no new ledger entry appeared.

Network-scoped discovery, capacity accounting and same-name container replacement passed 144 focused provider, client and sidecar tests. The upgraded application and sidecar then preserved a foreign instance's idle sandbox through 148 seconds and observed cleanup ticks. The authority journey also passed again on the shipping SDK pins: three scoped catalog calls, foreign-session 404, new-session 404 after runnable-grant revocation, and existing-session 403 after all CHAT access paths were removed. These bounded checks resolve the observed fixture interference; they do not establish a fleet-wide reliability percentage.

The pinned image overlays use Claude Agent SDK 0.2.163, Claude CLI 2.1.286, Node 22.23.3, OpenAI Agents SDK 0.24.0 and OpenAI 3.19.2. Other E2E image dependencies are not a full production lock verification. Claude Opus 5.5 is reachable through Vertex using development ADC. The candidate completed an exact-answer, history-recall and byte-exact CSV sequence in 7.443, 0.719 and 6.527 seconds. Those are single functional trials, with substantial prompt-cache use, not benchmark medians.

The unchanged native reference timed out after 120 seconds without a first token. Its ledger confirms eight Opus requests with HTTP 200 and incomplete streams; secondary Sonnet requests returned 429. A provider-free probe in the actual reference image (Starlette 1.8.0) reproduced two ASGI response-start messages for one SSE response, for both identity and gzip requests. Mounting only the candidate gzip middleware changed that to one response-start. The failed reference remains unchanged, with its timeout treated as censored. A separately labelled reference-plus-gzip control is required for any completed-latency comparison; neither reference is a live Kai service.

That control completed the three-turn sequence. Five subsequent alternating control/candidate sessions each ran the same exact-answer and recall tasks using Opus 5.5 and matched SDK/CLI pins: all 20 turns passed. Cold completion medians were 6.324 seconds for the control and 5.910 seconds for the candidate, an observed 6.56% decrease. Warm completion medians were 0.822 and 0.823 seconds. Cold first-token medians were 6.082 and 5.763 seconds; warm first-token medians were 0.698 and 0.720 seconds. The sample is small, order was not randomized and provider caches were warm. Empirical p95 values are the observed maxima with only five samples; they are not reliable production-tail estimates.

The control recorded ten completed Opus requests and nine failed auxiliary Sonnet requests. The candidate recorded fifteen completed Opus requests; auxiliary calls may share that model, so these are not all labelled primary completions. Cache creation differed materially, and the ledger estimates do not establish a cost saving. Raw samples and cache/usage fields are retained in `/tmp/agnes-runtime-baseline-37d272f2/matched-claude-summary.json`; descriptive medians, ranges and percentile method are in `matched-claude-statistics.json` beside it. This comparison measures native-stack changes, not OpenAI versus Claude or Kai versus native.

Both SDK paths completed a real question/reload/answer journey and a real process Stop check. The Claude shipping-pin check verified an exact answer-file download, disappearance of the running Python process and a stopped heartbeat. Stopping a server with a retained idle sandbox also exposed an existing unbounded Uvicorn request-drain wait before lifespan cleanup. Production launch commands now allow ten seconds for active requests and Compose grants ninety seconds for the full shutdown. A real Uvicorn process with an intentionally unfinished response required a safety kill before the change; afterward both production command forms executed response cleanup followed by lifespan cleanup in about 10.23 seconds without a safety kill. Twenty existing affected tests passed. This is a manual process-boundary regression proof, not new CI coverage, and it is not credited to the SDK timing results.

The final Claude application shutdown with a retained idle session completed in 11.47 seconds: the ten-second request deadline cancelled two remaining tasks, application lifespan cleanup ran, and the process exited without SIGKILL or OOM. The same owned sandbox was paused, not manually removed. After restart the original CSV download returned the exact 42 bytes. A preceding real tool reread verified A=350, B=50 and C=75; its strict output-format assertion failed because the response also included sources and suggested actions. Retained-file correctness and exact-output compliance are separate results.

The shipping OpenAI/Gemini runtime also passed a bounded mid-tool browser reload: the side-effect counter remained one, the completion file appeared after reload, and replayed socket frames shared one tool-call ID. The original broad bubble-text assertion included file controls and failed; the evidence preserves that result alongside a subsequent read-only check finding exactly one visible final marker. No additional model call or command retry was used to obtain the corrected observation.

Both final chat pages were verified in actual Chrome with history, generated-file references and an available composer. Claude is left at `http://127.0.0.1:19103/chat?session=chat_4a35154502ec`; OpenAI Agents SDK with Gemini is left at `http://127.0.0.1:19101/chat?session=chat_628043d7cdc5`. The original reference application is stopped. Sanitized metrics, authority, budget, transport, shutdown and final-page evidence are preserved under `/Users/renatmagadiev/.codex/tmp/agnes-native-runtime-evidence` with a SHA-256 manifest.

Remaining acceptance work includes complete plugin and builder parity, the unexercised reconnect/retry combinations, a live Kai comparison, production-image lock verification and evidence for the requested capability and stability targets. The measured matched-Claude latency improvement falls below 50%; all three requested 50% acceptance thresholds remain unmet or unproven.

## Follow-up: measured startup overhead and migration preservation

A fresh no-network container probe identified the per-spawn CLI wheel installation as a dominant cold-start cost. Three paired default/no-compile installations used the same wheel digest, sandbox image, UID and resource limits. Installation medians were 2.330 and 0.423 seconds. The broader probe, including actual relay startup, SDK import, CLI help and Claude SDK initialization without a model query, took 3.569 and 1.819 seconds. CLI help output hashes and package versions matched in all six containers; all six SDK initializations succeeded. The first CLI invocation was slower without eager compilation, and its cost is included in the broader measurement. These are bootstrap measurements, not live reply timings or proof of the 50% acceptance targets.

The implementation adds only pip's `--no-compile` argument. The existing installer checks failed before the change and passed afterward (three cases). No custom installer, shared package cache, new dependency or new configuration was added. Evidence is retained in `/tmp/agnes-bootstrap-measurement/paired-no-compile.json`; updated live comparisons must use a fresh runner and record the new source revision.

The retired Compose-overlay refusal is now retained as an executed manual probe, `retired-compose-refusal.json` in the persistent evidence directory. The previously proposed new process-spawning test and its added frozen allowance were removed before delivery, so the repository's frozen test counts only decrease.

Known `kai-engine:` session references now refuse native continuation before ownership takeover, message persistence, sandbox allocation or cleanup. Real temporary migrated repositories reproduced the previous reference loss; the guards preserve the row and expose a typed refusal through the web/API, headless and CLI paths. The final focused migration checks passed 35 cases, and the complete headless/documentation files passed 131 overlapping cases. Independent review found and closed thin-producer, foreign-owner waiting, CLI retry guidance and Slack pre-attach gaps.

Slack now refuses known old sessions before scheduling attach and surfaces the refusal on direct-message, mention and command paths. Its existing two test files passed 94 cases; an isolated sender-boundary probe recorded three migration replies, no command success acknowledgement and propagation of unknown errors, without contacting Slack. The web error formatter displays authored migration guidance instead of generic retry guidance. These source-level and local boundary checks still require the updated image's browser acceptance check.

The guard does not import a remote workspace, replay old tools or recover remote-only files. Previously cleared NULL references cannot reliably identify the retired runtime. Operator export from the old deployment remains necessary, and existing workload ownership must be reconciled separately.

## Measurement qualification: locked application dependencies

The integration fixture used FastAPI 0.136.3 and Starlette 1.8.0, whereas both the immutable baseline and candidate locks specify FastAPI 0.135.3, Starlette 1.3.1 and Uvicorn 0.44.0. A direct ASGI reproduction using those locked local versions emitted exactly one response-start event for both the original and candidate middleware, under identity and gzip. Evidence: `gzip-locked-dependencies-probe.json` in the persistent evidence directory. The earlier duplicate-header failures therefore establish compatibility with the newer fixture dependency, not a failure of the locked baseline product. They must not count toward a Kai-removal stability improvement or supply a failed-baseline latency denominator.

Prior native timing samples remain descriptive observations of the recorded fixtures; they are not final production-lock acceptance results. A separately built baseline from its own unchanged lock and a candidate build from its current lock are required before the final comparison. The genuine local Kai setup also needs a supported SDK/CLI and matching processor architecture; its pre-model initialization timeouts are setup failures, not measured task completions.

The final active-code sweep removed retired engine approval branches, Kai upload warnings, the legacy ticket-revocation exemption, obsolete doctor output and the memory-benchmark provider configuration. Both ticket backends reproduced the exemption failure before the fix. Existing focused lanes passed 230 cases, 234 cases with two skips, and 130 cases; these are separate overlapping coverage, not feature or stability percentages. OpenAI advertises skills-only delivery and no Claude plugin commands while still receiving its filtered skill tree. Historical provenance and independent external `kai-memory` remain. The architecture poster was regenerated from its corrected Docker-only label. Runtime source is frozen for production-lock image verification.

## Production images and final replacement regressions

Both applications were subsequently built through their complete production Dockerfiles, including frontend, ADBC and model prewarm. The unchanged reference matches all 221 applicable locked production requirements; the candidate matches all 223. Native demos restaged from the candidate image retained their histories and exact CSV downloads. An already-open Chrome tab showed reconnect guidance after the restart; a normal reload restored it. Automatic reconnect is therefore not established by this observation.

The genuine local Kai reference now works with the unchanged application's production lock, the cached engine and a native ARM sandbox from the existing clean Kai source. Its SDK/CLI versions are 0.3.280/2.1.280, while the native candidate uses Python SDK 0.2.163 and CLI 2.1.286. The first-answer, recall and exact-byte CSV tasks completed in 6.734, 1.332 and 5.203 seconds; five completed broker rows confirm actual Opus 5.5. These are one functional sequence, not benchmark medians. The setup's earlier dependency, architecture and unsupported-CLI failures remain setup evidence and supply no failed-product denominator.

Final review reopened the source freeze for three concrete replacement problems. First, ordinary resumed chats retained an old marketplace copy, and the OpenAI SDK's additive generated skill directory retained removed metadata. Second, native marketplace export used the user's full plugin scope instead of the session principal; real selected-scope agents with empty prompts received an excluded plugin. Third, gateway resume replaced a saved dynamic agent persona with the generic analyst prompt. Each was reproduced before correction. Marketplace delivery now uses the existing effective-principal filter and an owned-tree publisher with bounded no-follow directory operations. An observed parent-directory swap cannot redirect those new writes or removals outside the session. Persona resolution is shared between fresh spawn and gateway resume.

The marketplace refresh lane passed 91 cases. The subsequent principal-scope lane passed 152 cases, including actual SDK metadata and selected/empty/deleted-agent scope. Persona and manager checks passed 281 cases; obsolete assertions about prompt symlinks were replaced with checks of the intended prompt content. The final shared-conversation correction preserves the mounted root inode and saved outputs, refreshes the current participant intersection before reconnecting, and handles exact namespaced plugin roots without admitting an entire namespace. Its integrated focused lane passed 392 cases in 34.30 seconds, and independent source review found no remaining actionable finding in the corrected paths. These suites overlap and do not measure feature improvement or population reliability. Runtime source is frozen for the final rebuild. Live Claude plugin-cache reload remains an explicit acceptance question; loose skills whose original template has disappeared retain ambiguous ownership and are preserved.

The final experiment order is production restage, bounded migration/builder/private-plugin acceptance, fixture cleanup, then five ordered reference/candidate pairs without concurrent builds, tests or inference. A first submitted turn in a fresh UI conversation is the cold metric; this does not assert that UI prewarming is absent. Terminal completion and exact-byte download readiness are separate measurements. All three requested 50% thresholds remain unmet or unproven at this checkpoint.


## Live acceptance and guarded plugin changes

The production-image builder journey produced a real `agent_builder_propose` result, left the database unchanged until explicit Save, and returned the exact requested preview marker after saving. The first preview was prematurely cancelled by the verification harness, which confused two session completion events; that raw failure is retained alongside the separately labelled successful continuation. Normal private Store upload/install then exercised a Claude command, SessionStart hook, actual subagent dispatch and a fresh excluded agent with an empty prompt.

The cloned genuine Kai conversation retained six historical messages and refused continuation with the typed migration error, without another model request or native sandbox. Its remote-only CSV was unavailable in the clone, as expected from the documented export requirement. The browser exposed a misleading generic retry banner and starter panel after this refusal. The correction tracks the exact refusal kinds per chat, preserves history and draft recovery, blocks retry/prewarm for that chat, and resets sending on another conversation. Existing UI sequences passed 163 cases in 5.66 seconds, including refusal before send, during connection/ready waits, and after send with both persisted and unpersisted messages.

A never-before-invoked private plugin command still executed after the agent's selected plugin scope was emptied in the same live native conversation. The identical bounded case also failed on the immutable genuine Kai reference, so this is preserved behavior rather than an established replacement regression. The correction compares the current effective marketplace ETag with a server-owned launch snapshot bound to the exact session and sandbox before persistence and again immediately before runner dispatch. It fails closed with `session_plugins_changed` instead of attempting to hot-reload a persistent CLI cache. Already-running tools, approval replies and previously read information are outside this next-user-message check. Missing pre-upgrade snapshots require a fresh conversation; unchanged verified snapshots survive gateway restart.

The backend's final adjacent lane passed 386 cases in 39.98 seconds, including grant/subscription changes, deleted principals, awaited preparation races, persisted restart snapshots and forwarded-message correlation. The outward API/headless/Slack lane passed 347 cases in 27.11 seconds; typed WebSocket refusals carry the exact submit identity and persistence state. These suites overlap. Independent source review found no actionable bypass in the bounded next-message contract. Live post-fix verification and final timing still follow the next production image rebuild.

Before any final samples, the teardown protocol was clarified: Kai's unchanged web-session archive deliberately retains its engine sandbox. After archive, completed/idle state and exact session/network/container ownership checks, the fixture therefore uses the existing local gateway DELETE outside the timed interval. It requires a successful container-list read proving that the exact disposable container is absent; daemon errors are not absence. The original retained Kai session is explicitly protected. No baseline application source is changed, and teardown time is not used as response latency.
