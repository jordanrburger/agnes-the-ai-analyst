# Agentic workflow engine (TLA+)

`Workflows.tla` models one workflow run on the engine planned for Agentic
Workflows phase 1, before the engine is written: the run and step states, a
fork with two branches and an all-join, a loop of two iterations inside one
nested child run, two workers holding fenced leases that can crash or stall
and resume, an authority epoch bumped by a handover, cancel, one approval, a
shared root budget with reservations, external actions dispatched as
claim, send, upstream acceptance, receipt, and dry-run mode. Passing
configurations are the acceptance gate for the engine slice: when the engine
lands, its files join the workflow's `paths` list and this table maps actions
to them.

    formal/run_tlc.sh formal/workflows
    VERBOSE=1 formal/run_tlc.sh formal/workflows/Workflows__epoch_snapshot.cfg

A `.cfg` whose first line is `\* EXPECT: violation <Invariant> — <reason>`
passes only when TLC reports exactly that invariant violated; every other
configuration passes only when TLC finds no error.

## The workflow

| Step | Kind | Run | After |
|---|---|---|---|
| `a1` | agent step (one model call) | root, fork branch 1 | start |
| `f1` | action, unkeyed (a Slack post), may be refused upstream | root, fork branch 1 | `a1` |
| `c` | call of a child run | root, fork branch 2 | start |
| `l1`, `l2` | agent steps, the loop's two iterations | child | `l1` first, then `l2` |
| `j` | action after the join, keyed (provider idempotency key), needs an approval | root | `f1` and `c` |

## Actions to contracts

| Actions | Contract in the phase-1 plan |
|---|---|
| `Schedule`, `ChildDone` | 4: a successor is scheduled only after its predecessors' outcomes are persisted; the join waits for every branch |
| `Pick`, `Abandon`, `ExpireDead`, `Stall`, `Crash` | durable job protocol: a pick bumps the step's lease generation; every durable write checks that the worker still holds the lease and that its generation is current, so expiry fences the old worker at once; a worker that lost its lease, crashed or stalled stops |
| `ActStart`, `Authorize` | 6: the claim transaction is the linearization point; it reads the live cancel flag, the live authority epoch and the approval, consumes the approval and records the attempt, or ends the step `cancelled`, `blocked` or `outcome_unknown` |
| `Send`, `Accept`, `LoseRequest`, `LoseReply`, `RecvReply`, `Timeout`, `DropReply` | 6: send, upstream acceptance and the receipt; a keyed action may resend with the same key after re-authorizing, an unkeyed one gets at most one attempt and otherwise ends `outcome_unknown` |
| `Approve`, `RejectApproval` | 5: one approval per invocation, bound to the authority epoch, consumed once |
| `AgentStart`, `ModelCall`, `AgentCommit` | 7: a root-budget reservation taken in the admission transaction; an attempt left behind by a crash is charged at its upper bound |
| `Cancel`, `Handover` | cancel of the run tree; an ownership handover bumps the epoch |

## Actions to engine functions

| Actions | Engine |
|---|---|
| `Schedule`, `ChildDone` | `Walk.steps`, `Walk.control_fork` and `Coordinator.nested_step`: decisions and outputs are saved by `finish_step` before the next step is read; the join waits for all branches |
| `Pick`, `Abandon`, `ExpireDead`, `Stall`, `Crash` | `run_workflow_job`, `Coordinator.tick`, `Coordinator.resolve_orphans`; every write calls `assert_fence` in `src/workflows/fence.py` |
| `ActStart`, `Authorize` | `Walk.dispatch` and `WorkflowDispatchPgRepository.claim_attempt` |
| `Send`, `Accept`, `LoseRequest`, `LoseReply`, `RecvReply`, `Timeout`, `DropReply` | `Walk.attempt` and `Walk.record` (send errors are unknown for a write; `record_result` writes the receipt and the step together) |
| `Approve`, `RejectApproval` | `ApprovalGate.evaluate` and `claim_attempt` |
| `AgentStart`, `ModelCall`, `AgentCommit` | `Walk.do_executor`, `Coordinator.settle_reservations` |
| `Cancel`, `Handover` | `Coordinator.finalize_cancel`, `Coordinator.load_info` |

## Properties

| Property | Meaning |
|---|---|
| `NoDuplicateDispatch` | upstream applies each action at most once, and an unkeyed action is sent at most once |
| `NoDispatchStaleEpoch` | no attempt is authorized while the run's authority epoch is stale |
| `NoDispatchAfterCancel` | no attempt is authorized after the run is cancelled |
| `ApprovalConsumedOnce` | the approval is consumed at most once |
| `JoinOnlyOnAllSuccess` | the join step is scheduled only when every branch succeeded |
| `DryRunNoEffects` | a dry run sends nothing upstream |
| `BudgetConservation` | reserved plus spent never exceeds the cap, and every provider charge is covered by them |
| `UnknownNeverRetried` | an action that reached `outcome_unknown` is never authorized again |
| `NoWriteFromExpiredLease` | no admission, claim, agent result or receipt is persisted by a worker whose lease has expired |
| `NoSilentStall` | when the engine can do nothing more, the run is finished (succeeded, failed, rejected, cancelled) or stopped in a durable actionable state (`blocked`, `outcome_unknown`, `waiting_for_approval`) |
| `RunSettles` | under weak fairness of the engine and bounded faults, every run ends finished or in a durable actionable stop |

## Configurations

| Configuration | Result |
|---|---|
| `Workflows.cfg` | one crash, one stall, one lost message, one handover, a cancel: every safety property holds |
| `__dry_run` | the same in dry-run mode: every safety property holds |
| `__liveness` | the same faults with fairness: `RunSettles` holds |
| `__unkeyed_retry` | recovery re-sends an unkeyed action: `NoDuplicateDispatch` fails |
| `__epoch_snapshot` | the claim checks the epoch read at pick time: `NoDispatchStaleEpoch` fails |
| `__cancel_snapshot` | the claim checks the cancel flag read at pick time: `NoDispatchAfterCancel` fails |
| `__approval_per_attempt` | each send attempt consumes the approval: `ApprovalConsumedOnce` fails |
| `__join_any` | the join fires on the first successful branch: `JoinOnlyOnAllSuccess` fails |
| `__dry_run_live_adapter` | a dry run uses the live adapter: `DryRunNoEffects` fails |
| `__budget_spend_check` | admission ignores open reservations: `BudgetConservation` fails |
| `__retry_unknown` | the engine retries `outcome_unknown`: `UnknownNeverRetried` fails |
| `__expired_lease` | writes check only the generation, which moves on the next pick: `NoWriteFromExpiredLease` fails |

Each broken configuration violates only its own property: run with all the
other properties, it finds no error.

## What the model shows

- A claim authorizes an attempt; the send happens after it and cannot be
  fenced. A worker that stalled between its claim and its send still sends
  after the run is cancelled or after a new worker has marked the step
  `outcome_unknown`. The guarantees therefore hold at the claim, and
  reconciliation must expect an effect that lands after either state.
- A keyed resend is a new attempt, so the model re-authorizes it against
  cancel and the epoch: a first request lost in transit plus an unchecked
  resend after cancel would create the effect after cancel.
- A resend does not consume the approval again; the approval belongs to the
  invocation, not the attempt.
- A lease generation that moves only on the next pick does not fence an
  expired lease: until another worker picks the step, the old worker still
  persists its agent result or receipt. The write has to check that the lease
  is still held (or expiry has to bump the generation). In this model the
  late write breaks no other property, because claims are unique per
  invocation and admissions re-read the budget; the engine should not rely
  on that.

## Abstractions

- One run and one activation; the child run shares the parent's cancel flag
  and epoch, and the root budget.
- Business failure is modelled only as an upstream refusal of `f1`; agent
  steps always produce a valid output. Validation, policy checks, approval
  expiry, deputies, consent subjects, disclosure and cross-run event
  deduplication are not modelled.
- Fairness never approves, rejects, reconciles an `outcome_unknown` step or
  re-authorizes a `blocked` one: those are human actions and the run stops
  there.
- A model call costs 0 or 1 against a reservation of 1; time, timeouts and
  lease expiry are abstract.

## Rework loops (`WorkflowsRework.tla`)

A second module models one `rework` block on its own, with the engine as one actor and people, the approver agent
and a cancel as the environment. It is separate from `Workflows.tla` so the fork, lease and handover state space
does not multiply; it assumes what that model proves (a claim is the linearization point, an approval is consumed
once) and adds the rounds. Two steps stand for the block's writes: `r`, a repeatable keyed write whose approval is
`agent or person`, and `p`, a write that is never repeated and carries a `dedupe_by` key.

    formal/run_tlc.sh formal/workflows/WorkflowsRework.cfg

| Actions | Engine |
|---|---|
| `PlanStep` | `Walk.do_call`, `Walk.carry_forward`: a round plans its own invocations; an accepted write of an earlier round is carried, not planned |
| `AgentAllow`, `AgentDeny`, `AgentUnavailable`, `AgentEscalate`, `PersonAnswer` | `WorkflowApprovalGate.evaluate`, `_ask_agent`, `_decide`, `_open_escalated`, `decide_by_person` |
| `Claim`, `Receive` | `Walk.dispatch`, `Walk.attempt`, `WorkflowDispatchPgRepository.claim_attempt` |
| `ObserveReject`, `EndRejected` | `Walk.control_rework`, `Walk.denial_feedback`: only a recorded denial repeats the block |
| `Void`, `Advance` | `Walk.drain_iteration`, `WorkflowEnginePgRepository.retire_iteration` |
| `Cancel`, `Finalize` | `Walk.guard`, `Coordinator.finalize_cancel` |
| `CheckClear`, `Advance` | `Walk.control_rework`, `WorkflowEnginePgRepository.advance_iteration` (the cancel check and the advance are one transaction) |
| `AgentStart`, `AgentFinish`, `AgentStop`, `AgentAck` | `Walk.do_executor`, `Walk.drain_iteration`, `Coordinator.open_step_stopped`, `AgentStepExecutor.confirm_stopped`, `live_refusal` |
| `Lose`, `Reconcile`, `Recover` | an unknown send, `WorkflowDispatchPgRepository.reconcile`, the recovery of an accepted step in `Walk.drain_iteration` |
| `StaleReopen` | a stale worker finishing `WorkflowApprovalGate._open_escalated`; `WorkflowApprovalsPgRepository.request` returns the existing row |
| `EditApprover`, `InvalidateApproval` | `WorkflowApprovalGate._approver_drift` |
| `Crash`, `CrashRetiring`, `RestartRetiring` | a restart; the escalation is read from the stored approval rows and the retiring marker from the block's step. `RestartRetiring` is the successful one: the marker survives, the cleanup runs again from its start and is idempotent |

| Property | Meaning |
|---|---|
| `ApprovalBoundToIteration` | no send in round k+1 is authorized by an approval of round k |
| `RejectedNeverDispatched` | a denied action is never claimed |
| `ReworkBounded` | at most `max_repeats` + 1 rounds |
| `AcceptedNotRedone` | a write that is not repeatable is sent at most once across all rounds |
| `RetiredIterationFenced` | no claim is accepted for a round that is retiring or retired |
| `NextIterationAfterDrain` | the next round starts only when nothing of the previous round is in flight |
| `PendingKeyUnique` | one pending or finalized business key at a time |
| `OnlyDenialRepeats` | an expired approval or an unavailable approver ends the run without a repeat |
| `CancelWinsOverRepeat` | a requested cancel stops the next round from starting |
| `ConditionalPolicySatisfied` | the approver agent is asked once per stage, and a stage is satisfied by exactly one recorded path |
| `TerminalStageNeverReopened` | a stage a person rejected is never opened again |
| `AgentResultFenced` | no result of an agent of a retiring round is accepted |
| `PinnedApproverOnly` | an approver edited after activation neither allows nor has a stored approval consumed |
| `NoSilentStall`, `RunSettles` | the run settles or waits for a person, a reconcile or a reactivation |

| Configuration | Result |
|---|---|
| `WorkflowsRework.cfg` | every safety property holds, on the per-PR bounds (`MaxRepeats = 1`, one crash; about 4 s) |
| `__slow` | the same properties on the full bounds (`MaxRepeats = 2`, 29 million states, about 2 minutes on a fast box and too long for a CI runner); runs in the nightly scheduled job (`FORMAL_SLOW=1`) |
| `__liveness__slow` | the liveness check on the full bounds (about 20 minutes); nightly only |
| `__liveness` | `RunSettles` holds under fairness of the engine. It runs on reduced bounds (`MaxRepeats = 1`, `MaxCrashes = 0`) because the fair-liveness check explores the whole state graph and took 1249 s at `MaxRepeats = 2`, over the 600 s limit CI gives each configuration; at the reduced bounds it takes about 11 s. The safety configuration keeps `MaxRepeats = 2` |
| `__key_without_iteration` | the iteration is not in the invocation key: `ApprovalBoundToIteration` fails |
| `__unbounded` | a rejection at the last round repeats: `ReworkBounded` fails |
| `__start_before_drain` | the next round starts with a send in flight or unsettled: `NextIterationAfterDrain` fails |
| `__agent_stop_unconfirmed` | the next round starts before the agent confirmed the stop: `NextIterationAfterDrain` fails |
| `__agent_result_unfenced` | an agent result of a retiring round is accepted: `AgentResultFenced` fails |
| `__accepted_not_recovered` | the cleanup closes a reconciled accepted step as failed: `AcceptedNotRedone` fails |
| `__retiring_not_persisted` | a restart forgets the retiring marker: `RetiredIterationFenced` fails |
| `__terminal_reopened` | a stale worker reopens a rejected stage: `TerminalStageNeverReopened` fails |
| `__advance_not_atomic` | the cancel check and the advance are two steps: `CancelWinsOverRepeat` fails |
| `__approver_unpinned` | an edited approver still allows: `PinnedApproverOnly` fails |
| `__accepted_keyed_by_iteration` | an accepted write is recorded per round: `AcceptedNotRedone` fails |
| `__fence_off` | a claim for a retiring round is accepted: `RetiredIterationFenced` fails |
| `__no_reservation` | the business key is not reserved while in flight: `PendingKeyUnique` fails |
| `__repeat_on_any_rejection` | expiry or an unavailable approver repeats: `OnlyDenialRepeats` fails |
| `__path_lost_on_restart` | a restart asks the approver agent again: `ConditionalPolicySatisfied` fails |
| `__claim_any_state` | the claim does not check the approval: `RejectedNeverDispatched` fails |
| `__cancel_ignored` | the next round ignores a cancel: `CancelWinsOverRepeat` fails |

A broken configuration removes the defence named and, where two defences guard the same property (voiding
approvals and fencing claims; the iteration in the key and voiding approvals), the second one too. Not modelled:
human tasks (they join the cleanup when the human step executor lands), budget, the lease of the worker, and dry
runs (`TestCallable` belongs to the app-action slice). A receipt that lands while a round retires is recorded and
counted for carry-forward in `Receive`; the two-defence variants (`__accepted_not_recovered` and
`__accepted_keyed_by_iteration` also drop the `dedupe_by` key) say so in their reason.

## Run again from the failed step (`WorkflowsRerun.tla`)

A third module models a failed live run and its rerun (W98). Three writes stand for the definition: `a` and `b` in
the two branches of a fork, `c` after the join. The source run claims, lands or fails each write; a failure fails
the run and turns every claimed write into an unknown outcome, which a person reconciles once the message has
landed or been lost. The owner and a deputy may both ask for a rerun.

    formal/run_tlc.sh formal/workflows/WorkflowsRerun.cfg

| Actions | Engine |
|---|---|
| `Claim`, `Land`, `Fail` | `Walk.dispatch` and `Walk.record`; `Coordinator.stop_open_work` when the run fails |
| `Reconcile` | `reconcile_invocation` in `src/workflows/reconcile.py` |
| `Check`, `Create` | `WorkflowRunsPgRepository.create_rerun`: under the workflow and root locks it reads the source (`refuse_rerun_of`, `in_flight_in`, `rerun_of_in`) and inserts the run in the same transaction; `uq_workflow_runs_rerun_of` backs it |
| `RerunStep` | `Walk.leaf` with `Walk.source_step` and `Walk.take_over`: a step is taken over when the source's step with the same invocation key succeeded |

| Property | Meaning |
|---|---|
| `NoResend` | across the failed run and its rerun, every write is applied upstream at most once |
| `OneRerun` | a failed run is run again at most once |
| `TakenOverWasDone` | a rerun takes over only a step that succeeded in the failed run |

| Configuration | Result |
|---|---|
| `WorkflowsRerun.cfg` | every property holds |
| `__restart_from_failed_step` | the rerun keeps the steps before the failed step's position and runs the rest: a fork branch that had finished is sent again, `NoResend` fails |
| `__in_flight_ignored` | a rerun starts while a send of the failed run is in flight: the rerun sends it and the first send still lands, `NoResend` fails |
| `__second_rerun` | the check and the insert are two transactions: two requests both start a rerun, `OneRerun` fails |

Not modelled: `dedupe_by` (a second defence for keyed writes), approvals, loops and switches (their decisions are
taken over like a step's output), nested workflows and rework blocks (refused in version 1), and a person who marks
a send not sent while it is still on its way (the same limit as any new run).

