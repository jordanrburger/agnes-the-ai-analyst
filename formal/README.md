# Formal models

TLA+ models of Agnes's concurrent state machines. TLC explores every
interleaving of a small instance and prints the shortest trace that breaks a
property. Each `.tla` header maps its actions to `file:function` in the code;
change one of those files and the model is re-read in the same PR. CI:
`.github/workflows/formal-models.yml` (advisory). TLC reads only the files
under `formal/`, so a PR model-checks only the model directories it changes;
a change to `run_tlc.sh` or the workflow checks every model, and a change to a
Lean project builds the Lean proofs. A PR that changes only a mapped file runs
no model check: the job summary and a notice name the models that map the
file, as the reminder to re-read them. `scripts/ci/formal_scope.py` makes the
choice. The weekly run checks every model, `*__slow` configs included.

## Running

    formal/run_tlc.sh                          # every model
    formal/run_tlc.sh formal/personal_agent    # one directory or one .cfg
    VERBOSE=1 formal/run_tlc.sh <cfg>          # print TLC output and the trace
    FORMAL_SLOW=1 formal/run_tlc.sh            # include *__slow configs

Needs Java 17+ and `tla2tools.jar` (default `~/.local/share/tla/tla2tools.jar`,
the release pinned in the workflow). `<Model>__<variant>.cfg` checks
`<Model>.tla` with other constants.

**EXPECT convention.** A cfg whose first line is
`\* EXPECT: violation <Name> — <reason>` documents a known flaw or an accepted
limit (often the pre-fix code). It passes only when TLC reports exactly that
invariant violated, or, for a cfg with a single temporal property, that
property. Every other cfg passes only with "No error has been found".

## Models

| Directory | Guards | Main properties | Notable findings |
|---|---|---|---|
| `agent_conversations` | Agent conversations and topics: ensure-main, topic create/close/reopen under the open-topic limit, interactive turn admission, the posting service with receipts, the unseen-post cursor, unread seqs, personal-agent delivery into the main conversation racing the D5 fallback | `OneMainPerPair`, `OpenTopicsWithinLimit`, `NoAppendToClosed`, `AtMostOnePostPerOperation`, `ChangedPayloadRefused`, `NoSwallowedPost`, `NoSkippedPost`, `UnreadIffUnseen`, `MentionExactlyOnce`, `PostsIntoProducerPair`, `SeqMonotonic` | PR #4731 review races (fixed, kept as `__pre_fix_*`): producer = newest user turn duplicated a retried post and reset the rate limit; send admission unlocked against close appended to a closed topic; count-then-insert passes the limit; app-clock `created_at` let clock skew skip a post. Known limits: the personal agent's liveness is read just before the delivery transaction (accepted, as in `personal_agent`); the runner starts a queued turn before the gateway pops the finished one, so for that window a keyed post is attributed to the previous turn (swallowed replay or duplicate on retry) |
| `agent_job` | How an agent job learns its turn's outcome: today's "continue" waiter vs the bound-turn protocol (dispatch, hand-off, adoption, reaper, outbox). `AgentRunRestart.tla`: a run surviving a SIGTERM drain, crash or handover (runner outliving its gateway, step checkpoint, `suspended`, adopt or kill-then-respawn under a new generation, unknown tool calls) | `AtMostOnceEffect`, `FencedWrites`, `OneRunner`, `FailOnlyAsFallback`, `ShutdownCompletes`; `JobResolves`, `EventualDelivery`, `AtMostOneDispatch`, `OneTerminalEvent`, `TerminalEventRecorded`, `FencedFinalize`, `DurableCompletionNotFailed`, `OutcomeIsOwnTurn` | The 2026-10-06 wait-timeout incident (ready frame defeats the already-ended check); prompt resent after crash or takeover; reaper ignores a durable answer; unkeyed webhooks send duplicates. Restart survival: today's drain fails resumable runs; a tool call takes effect twice without an intent row, after a "not found" check, when the LLM is only told not to repeat, when a lost reply reads as a failure, or when a replacement runner starts before the old one is confirmed gone; the fallback failed a run whose runner still ran (fixed in the design) |
| `artifact_sharing` | Who an artifact's live data reaches and who may change that: concurrent sharing PUTs, ownership transfer, data tokens, share notifications, audience narrowing | `AudienceHolds`, `NoUnauthorisedWrite`, `NoLostUpdate`, `TokenFresh`, `RemovalNeverRefused` | Settings writes authorised before taking the reach lock (fixed); accepted limits: last-writer-wins sharing PUT, notification after a revoke |
| `chat_pdf` | Office-to-PDF conversion of chat uploads: conversion row, job, lost-job reaper, pending cap, supersede | `ReadyMeansCompletePdf`, `PendingTerminates`, `CapRespected`, `NoRevival`, `HonestPendingNote` | A turn losing the job_lost CAS still says "being converted" (benign) |
| `chat_turn` | Agent-session turn lease, manager turn bookkeeping, delegation depth, exactly-once web-chat submit | `LeaseExclusive`, `SingleTurnOnRunner`, `OneDelegationPerTurn`, `NoDoubleRow`, `NoOrphanClaim` | Turn lease has no fencing token; turns_undone must be booked before the stdin write (#2948); submit claim fails open when coordination is down |
| `source_permissions` | Source-native permissions: passthrough access gateway, credential lifecycle, mode torn reads, session flow, stored-results pull | `NoResultLeak`, `NoCrossUser`, `NoServiceFallback`, `NoTornService`, `NoStaleToken`, `HealthyServed`, `NoSpuriousLocalDelete` (plus a Lean proof under `lean/`) | Torn reads before `EnforcementSnapshot`; service fallback and result leaks in rejected designs |
| `wallet` | Agent Wallet purchases: idempotent retries, limits under row locks, signing, delivery, reconciler, admin edits (details: `docs/wallet-formal-model.md`) | `NoResendAfterFreeze`, `NoEditWhileReserved`, `NoStaleIntent`, `NoRefusedAfterRemoval`, `SignedSpenderListed` | `_deliver` re-sent a signed authorization after a wallet freeze (fixed with `_resend_halted`) |
| `workflows` | The planned Agentic Workflows engine: fork and all-join, a loop, a nested child run, fenced workers, authority epochs, cancel, one approval, a root budget with reservations, external actions as claim, send, acceptance and receipt, dry run | `NoDuplicateDispatch`, `NoDispatchStaleEpoch`, `NoDispatchAfterCancel`, `ApprovalConsumedOnce`, `JoinOnlyOnAllSuccess`, `DryRunNoEffects`, `BudgetConservation`, `UnknownNeverRetried`, `NoWriteFromExpiredLease`, `NoSilentStall`, `RunSettles` | A send after its claim cannot be fenced, so a stalled worker's effect can land after cancel or after `outcome_unknown`; a keyed resend must re-authorize; a generation that moves only on the next pick does not fence an expired lease; one broken variant per property |
| `worker_queue` | The durable jobs queue and lane slots, leader lease, agent-trigger dispatch, session-topics fit | `MutualExclusion`, `FencedCommit`, `NeverLost`, `AtMostOneJob`, `IdemAtMostOneLive`, `AttemptsBounded`, `NoConcurrentExec` | Execution is at-least-once: a reclaimed job's old handler keeps running (accepted) |
| `human_decisions` | The human decision protocol of the iPhone app v3 (design step): one chat approval card or workflow approval answered from the web, the phone app, a lock-screen action or Slack; push delivery and retract in one collapse slot, lost requests and responses with a person's Resend, expiry and re-ask, a revised request, sign-out, "Pass on" to a deputy, phone deadline extension; open choices D1 `LockScreenApprove`, D2 `PhoneMayDecideWorkflow`, D3 `ExtendExpiryWithPhone` as constants | `AtMostOneDecision`, `NoActionAfterExpiry`, `DecidedWhatWasShown`, `NoDecisionAfterRevoke`, `RetryIsIdempotent`, `ReportedOutcomeTrue`, `ResolvedCardsRetracted`, `DeputyNotBypass`, `LockApproveOnlyLowRisk`, `ShownDeadlineHonest`, `AnsweredReachesAgent` | Today: a second chat answer while the card is open reports `delivered: true` although another surface's answer ran, and neither answer route has an idempotency key, so a Resend after a lost response reads as a failure; the token is checked only at the route's entry. Design rules shown by one broken variant each: atomic decide, lock actions carry request id + payload_hash, server re-checks lock policy on the target, retract on resolve, token re-checked inside the decision, Pass on sets the assignee, grants re-check eligibility at decide time, a deadline extension moves the decider's clock (for chat the runner gate) |
| `personal_agent` | Personal artifact agent: events, batches, wakes, intents, outbox, digest, budget admission, retention, audience (D1), one notification per mention or share (D5) | `NoLostEvent`, `NoDuplicateMessage`, `NoBudgetStall`, `WakeCountExcludesBudgetPolling`, `BudgetNeverExceeded`, `DigestOncePerLocalDate`, `RetentionDoesNotDropPending`, `MentionShareExactlyOnce`, `NoDeliveryAfterRevocation`, `NoDeliveryWhileExcludedOrPaused`, `NoDeliveryWhenSwitchOff` | A retried wake inherits intents staged by a crashed wake (duplicate message); an undecided batch is retried forever and blocks newer events; budget deferral waits for the 1st (fixed by D2); excluded people's backlog is purged (D1+D2); mention + agent message duplicate (fixed by D5) |
