import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  CollapsibleList,
  ConfirmAction,
  FactList,
  Note,
  StateView,
  StatusMark,
  Timestamp,
  type CollapsibleListItem,
  type Fact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { ALL_OF, RUNS_KEY, RUN_KEY } from './keys'
import {
  attemptWord,
  canCancel,
  invocationsOf,
  invocationWord,
  isOpen,
  isSettled,
  listOrNone,
  modeLabel,
  previewOf,
  receiptWord,
  runMark,
  runNote,
  simulatedReceipt,
  stepMark,
  stepName,
  triggerLabel,
} from './runs'
import type {
  RunInvocation,
  RunPaths,
  RunStep,
  WorkflowRun,
  WorkflowReconcileOutcome,
  WorkflowRunDetail,
  WorkflowShow,
} from './types'

const POLL_MS = 4000

function SettleUnknown({
  invocation,
  onSettle,
}: {
  invocation: RunInvocation
  onSettle: (outcome: WorkflowReconcileOutcome) => void
}) {
  return (
    <Note tone="warn" heading="Not sure this was sent">
      Check {invocation.contract_name} in the outside service, then tell Agnes what you found. The
      run waits and never sends it again by itself.
      {invocation.can_reconcile ? (
        <div className="tw:mt-2 tw:flex tw:gap-2">
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => onSettle('accepted')}
          >
            It was sent
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => onSettle('not_sent')}
          >
            It was not sent
          </Button>
        </div>
      ) : (
        <>
          {' '}
          Only the workflow&apos;s owner, a deputy or the person whose connection sent it can settle
          this.
        </>
      )}
    </Note>
  )
}

function InvocationFacts({ invocation }: { invocation: RunInvocation }) {
  const facts: Fact[] = [
    { label: 'Action', value: invocation.contract_name },
    { label: 'Result', value: invocationWord(invocation.state) },
    {
      label: 'Attempts',
      value:
        invocation.attempts.length > 0
          ? invocation.attempts
              .map(
                (attempt) =>
                  `${attempt.attempt_no}: ${attemptWord(attempt.state)}${attempt.error ? ` (${attempt.error})` : ''}`,
              )
              .join('; ')
          : 'None yet',
    },
    {
      label: 'Receipts',
      value:
        invocation.receipts.length > 0
          ? invocation.receipts
              .map(
                (receipt) =>
                  `${receiptWord(receipt.state)}${receipt.provider_ref ? `, reference ${receipt.provider_ref}` : ''}`,
              )
              .join('; ')
          : 'None',
    },
  ]
  return (
    <FactList facts={facts} layout="properties" label={`${invocation.contract_name} receipts`} />
  )
}

function StepDetail({
  step,
  invocations,
  rerun,
  onSettle,
}: {
  step: RunStep
  invocations: RunInvocation[]
  rerun?: { busy: boolean; start: () => void }
  onSettle: (invocation: RunInvocation, outcome: WorkflowReconcileOutcome) => void
}) {
  const simulated = simulatedReceipt(step)
  const preview = previewOf(step.output)
  const error = typeof step.decision?.error === 'string' ? step.decision.error : null
  const mine = invocationsOf(invocations, step)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {error && (
        <Note tone="danger" heading="This step failed">
          {error}
        </Note>
      )}
      {simulated && (
        <Note tone="neutral" heading="Simulated receipt">
          Nothing was sent
          {simulated.contract ? ` for ${simulated.contract}` : ''}. A test run only pretends to
          write.
        </Note>
      )}
      {mine.map((invocation) => (
        <div key={invocation.id} className="tw:flex tw:flex-col tw:gap-3">
          {invocation.state === 'outcome_unknown' && (
            <SettleUnknown
              invocation={invocation}
              onSettle={(outcome) => onSettle(invocation, outcome)}
            />
          )}
          <InvocationFacts invocation={invocation} />
        </div>
      ))}
      {preview !== null && <CodeBlock code={preview} label={`Output of ${step.step_path}`} />}
      {rerun && (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={rerun.busy}
            onClick={rerun.start}
          >
            {rerun.busy ? 'Starting…' : 'Run from this step'}
          </Button>
        </div>
      )}
    </div>
  )
}

function PathsFacts({ paths }: { paths: RunPaths }) {
  const facts: Fact[] = [
    { label: 'Ran', value: listOrNone(paths.exercised) },
    { label: 'Did not run', value: listOrNone(paths.not_exercised) },
    { label: 'Writes only pretended', value: listOrNone(paths.simulated_writes) },
    { label: 'Used saved outputs', value: listOrNone(paths.seeded) },
    { label: 'Already done before', value: listOrNone(paths.deduped) },
  ]
  return <FactList facts={facts} layout="properties" label="What this run covered" />
}

function runFacts(run: WorkflowRun, onOpen: (id: string) => void): Fact[] {
  const mark = runMark(run)
  return [
    { label: 'Result', value: <StatusMark {...mark} /> },
    ...(runNote(run) ? [{ label: 'What is happening', value: runNote(run) }] : []),
    { label: 'Started by', value: triggerLabel(run.trigger_kind) },
    { label: 'Started', value: <Timestamp value={run.started_at ?? run.created_at} /> },
    { label: 'Finished', value: run.finished_at ? <Timestamp value={run.finished_at} /> : '—' },
    ...(run.seeded_from_run_id
      ? [
          {
            label: 'Saved outputs from',
            value: (
              <Button
                type="button"
                variant="inline"
                onClick={() => onOpen(run.seeded_from_run_id as string)}
              >
                Open that run
              </Button>
            ),
          },
        ]
      : []),
  ]
}

export function RunDetail({
  api,
  show,
  runId,
  isOwner,
  onBack,
  onOpen,
  onForeign,
}: {
  api: ApiClient
  show: WorkflowShow
  runId: string
  isOwner: boolean
  onBack: () => void
  onOpen: (id: string) => void
  onForeign: () => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const [cancelling, setCancelling] = useState(false)
  const [problem, setProblem] = useState<string | undefined>()
  const [settling, setSettling] = useState<{
    invocation: RunInvocation
    outcome: WorkflowReconcileOutcome
  } | null>(null)
  const query = useQuery({
    queryKey: RUN_KEY(id, runId),
    queryFn: () => client.run(runId),
    retry: false,
    refetchInterval: (state) => {
      if (state.state.status === 'error') return false
      const data = state.state.data as WorkflowRunDetail | undefined
      return data && isOpen(data.run) ? POLL_MS : false
    },
  })
  const seenState = query.data?.run.state
  const owningWorkflow = query.data?.run.artifact_id
  const foreign = owningWorkflow !== undefined && owningWorkflow !== id

  useEffect(() => {
    if (foreign) onForeign()
  }, [foreign, onForeign])

  useEffect(() => {
    if (seenState) void queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
  }, [seenState, id, queryClient])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) }),
      queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
    ])

  const cancel = useMutation({
    mutationFn: () => client.cancelRun(runId),
    onSuccess: async (result) => {
      setCancelling(false)
      setProblem(undefined)
      toast.success(result.already_finished ? 'That run had already finished' : 'Stopping the run')
      await refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  const settle = useMutation({
    mutationFn: (pick: { invocation: RunInvocation; outcome: WorkflowReconcileOutcome }) =>
      client.reconcileInvocation(runId, pick.invocation.id, pick.outcome),
    onSuccess: async (result) => {
      setSettling(null)
      setProblem(undefined)
      toast.success(
        result.already_decided ? 'That was already settled' : 'Saved. The run carries on',
      )
      await Promise.all([
        refresh(),
        queryClient.invalidateQueries({ queryKey: RUN_KEY(id, runId) }),
      ])
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  const rerun = useMutation({
    mutationFn: (step: string) => client.startTestRun(id, { fromStep: step, seedRunId: runId }),
    onSuccess: async (run) => {
      toast.success('Test run started from that step')
      await refresh()
      onOpen(run.id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  const back = (
    <div>
      <Button type="button" variant="invisible" size="small" onClick={onBack}>
        All runs
      </Button>
    </div>
  )

  if (query.isPending) return <StateView state="loading" message="Loading the run…" />
  if (query.isError) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {back}
        <StateView
          state={isForbidden(query.error) ? 'blocked' : 'failed'}
          message={
            isForbidden(query.error)
              ? 'Only an Editor of this workflow, or the person who started the run, can open it.'
              : workflowError(query.error)
          }
        />
      </div>
    )
  }

  if (foreign) return <StateView state="loading" message="Opening the list…" />
  const detail = query.data
  const run = detail.run
  const steps = detail.steps as unknown as RunStep[]
  const invocations = detail.invocations as unknown as RunInvocation[]
  const paths = detail.paths as unknown as RunPaths
  const ownerCanRerun = isOwner && show.active_version != null && isSettled(run)
  const sameActivation = show.active_activation_id === run.activation_id
  const canRerun = ownerCanRerun && sameActivation
  const items: CollapsibleListItem[] = steps.map((step) => {
    const mark = stepMark(step)
    return {
      id: step.id,
      summary: (
        <>
          <span>{stepName(step)}</span> <StatusMark {...mark} quiet />
          {step.attempts > 0 && ` · Attempt ${step.attempts} of ${step.max_attempts}`}
        </>
      ),
      detail: (
        <StepDetail
          step={step}
          invocations={invocations}
          onSettle={(invocation, outcome) => {
            setProblem(undefined)
            setSettling({ invocation, outcome })
          }}
          rerun={
            canRerun && step.run_id === run.id
              ? {
                  busy: rerun.isPending,
                  start: () => rerun.mutate(step.step_path),
                }
              : undefined
          }
        />
      ),
      defaultOpen: step.state === 'failed' || step.state === 'blocked',
    }
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {back}
      {run.error && (
        <Note
          tone="danger"
          heading={isOpen(run) ? 'This run needs attention' : 'This run did not finish'}
        >
          {run.error}
        </Note>
      )}
      <SectionCard
        id="workflow-run"
        title={modeLabel(run)}
        actions={
          canCancel(run) ? (
            <Button type="button" variant="danger" size="small" onClick={() => setCancelling(true)}>
              Cancel run
            </Button>
          ) : undefined
        }
      >
        <FactList facts={runFacts(run, onOpen)} layout="properties" label="About this run" />
      </SectionCard>
      {run.mode === 'test' && (
        <SectionCard
          id="workflow-run-paths"
          title="What this test run covered"
          description="Steps it reached and steps it did not, so you know what is still untested."
        >
          <PathsFacts paths={paths} />
        </SectionCard>
      )}
      <SectionCard id="workflow-run-steps" title="Steps">
        {ownerCanRerun && !sameActivation && (
          <Note tone="neutral" heading="Running from a step is not offered here">
            This run was made before the workflow was activated again. Open a newer run to start
            from one of its steps.
          </Note>
        )}
        {items.length === 0 ? (
          <StateView state="empty" message="No step has started yet." />
        ) : (
          <CollapsibleList label="Steps of this run" items={items} initialCount={50} />
        )}
      </SectionCard>
      <ConfirmAction
        open={settling !== null}
        title={settling?.outcome === 'accepted' ? 'It was sent?' : 'It was not sent?'}
        body={
          settling?.outcome === 'accepted'
            ? 'The run carries on as if the send had worked. Nothing is sent again.'
            : 'The run treats the send as failed. Nothing is sent again by this run.'
        }
        tone="primary"
        confirmLabel={
          settling?.outcome === 'accepted' ? 'Yes, it was sent' : 'Yes, it was not sent'
        }
        busyLabel="Saving…"
        busy={settle.isPending}
        error={problem}
        onCancel={() => {
          setSettling(null)
          setProblem(undefined)
        }}
        onConfirm={() => settling && settle.mutate(settling)}
      />
      <ConfirmAction
        open={cancelling}
        title="Cancel this run?"
        body="Steps that have not started will not start. A step already sending may end up as not sure it was sent, and is never sent again."
        confirmLabel="Yes, cancel the run"
        busyLabel="Cancelling…"
        busy={cancel.isPending}
        error={problem}
        onCancel={() => {
          setCancelling(false)
          setProblem(undefined)
        }}
        onConfirm={() => cancel.mutate()}
      />
    </div>
  )
}
