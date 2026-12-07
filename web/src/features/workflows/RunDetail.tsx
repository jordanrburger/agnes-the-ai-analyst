import { ArrowLeftIcon } from '@keboola/design/icons'
import { Button, ButtonInline, Collapsible, UsageBar } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { RUN_STEPS_ANCHOR, RunStatus, stopTitle, type RunPicker } from './RunStrip'
import { useNow } from './useNow'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  CodeBlock,
  CollapsibleList,
  ConfirmAction,
  FactList,
  Note,
  ReadMore,
  StateView,
  StatusMark,
  Timestamp,
  type CollapsibleListItem,
  type Fact,
} from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { RaiseBudgetDialog, type BudgetWorkflowStep } from '../budget/RaiseBudgetDialog'
import {
  BUDGET_STOP_CODE,
  budgetStopOf,
  raiseLabel,
  rawAnswerOf,
  spentLine,
  spentShare,
  type BudgetStop,
} from '../budget/raiseBudget'
import { DestinationView, MarkdownValue, SentView, type MarkdownView } from './ApprovalContent'
import { ApprovalConfirm } from './ApprovalDecision'
import { StepDataReads } from './StepDataReads'
import { useServiceAppNames } from './ServiceJobPicker'
import { StepWaits, useViewerWaits, waitRef } from './StepWaits'
import { answerRows, type AnswerRow } from './taskAnswer'
import { useAnswerTask } from './useAnswerTask'
import { useApprovalDecision } from './useApprovalDecision'
import { QueryRows } from './QueryRows'
import { queryResultOf } from './queryResult'
import { collectionNames } from './dataReads'
import { ApproverUnavailableNote } from './ApproverUnavailableNote'
import { workflowsApi } from './api'
import { isForbidden, isNothingToSettle, workflowError } from './errors'
import { RunActivityView, RunProgressView } from './RunConsole'
import { stepsOf } from './editor/ops'
import { allStepNames, stepTitles, type StepTitles } from './present'
import { unansweredSteps } from './unanswered'
import { CheckFix } from './ReadinessFix'
import { ALL_OF, APPROVALS_KEY, READINESS_ALL, RUNS_KEY, RUN_KEY, SHOW_KEY } from './keys'
import { readinessHref } from './readiness'
import {
  approvalCause,
  approvalOf,
  attemptWord,
  canCancel,
  endedBadly,
  finishedCost,
  runElapsed,
  invocationsOf,
  jobRunLine,
  invocationWord,
  isOpen,
  isSettled,
  pathFacts,
  rerunProblemText,
  modeLabel,
  previewOf,
  receiptWord,
  runMark,
  runNote,
  plannedAction,
  type PlannedTestAction,
  simulatedReceipt,
  refusalMark,
  REFUSED_WORD,
  stepMark,
  stepState,
  stepName,
  stepPathText,
  startedBy,
  inReworkRound,
  plainRunError,
  rawError,
  runFailure,
  runProblem,
  SENT_BACK,
  sentBackSteps,
  stepErrorCode,
} from './runs'
import type {
  Definition,
  JobRunRef,
  RerunState,
  RunInvocation,
  RunPaths,
  RunStep,
  WorkflowRun,
  WorkflowReconcileOutcome,
  WorkflowRunDetail,
  WorkflowShow,
} from './types'
import { formatBytes } from '../../patterns/numberFormat'
import { useBrand } from '../../brand'

const POLL_MS = 4000

const STOP_RUN_BODY =
  'Steps that have not started will not start. A step already sending may end up as not sure it was sent, and is never sent again.'

export function stopRunBody(run: Pick<WorkflowRun, 'mode'>): string {
  return `${run.mode === 'test' ? 'This is a test run: its writes are only simulated.' : 'This is a live run.'} ${STOP_RUN_BODY}`
}

export function SettleUnknown({
  invocation,
  owner,
  onSettle,
}: {
  invocation: RunInvocation
  owner: string
  onSettle: (outcome: WorkflowReconcileOutcome) => void
}) {
  const brand = useBrand()
  const allowed = invocation.can_reconcile === true
  return (
    <Note
      tone="warn"
      heading={invocationWord('outcome_unknown')}
      actions={
        allowed
          ? [
              { label: 'Carry on, it was sent', onClick: () => onSettle('accepted') },
              { label: 'Mark as not sent', onClick: () => onSettle('not_sent') },
            ]
          : undefined
      }
    >
      Check {invocation.contract_name} in the outside service, then tell {brand.full} what you
      found. The run waits and never sends it again by itself.
      {!allowed &&
        ` Only ${owner}, the workflow's deputy or the person whose connection sent it can settle this.`}
    </Note>
  )
}

const WAITING_INVOCATION = new Set(['planned', 'claimed'])

export function InvocationFacts({
  invocation,
  refused = false,
}: {
  invocation: RunInvocation
  refused?: boolean
}) {
  const attempts = invocation.attempts
    .map(
      (attempt) =>
        `${attempt.attempt_no}: ${attemptWord(attempt.state)}${attempt.error ? ` (${plainRunError(attempt.error)})` : ''}`,
    )
    .join('; ')
  const facts: Fact[] = [
    { label: 'Action', value: invocation.contract_name },
    {
      label: 'Result',
      value:
        refused && invocation.state === 'cancelled'
          ? REFUSED_WORD
          : invocationWord(invocation.state),
    },
    ...(attempts
      ? [{ label: 'Attempts', value: attempts }]
      : WAITING_INVOCATION.has(invocation.state)
        ? [{ label: 'Attempts', value: 'None yet' }]
        : []),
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

const PLANNED_NOTE =
  'Nothing was sent. Live runs still check permissions, approvals and duplicate sends, and use their own message ids and versions.'

function PlannedInTest({ planned }: { planned: PlannedTestAction }) {
  if (planned.kind === 'too_large') {
    return (
      <Note
        tone="neutral"
        heading="Planned in this test"
        details={
          planned.hash
            ? {
                summary: 'Show technical details',
                body: <span>{`The hash of the planned action is ${planned.hash}.`}</span>,
              }
            : undefined
        }
      >
        {`Too large to show${planned.bytes === null ? '' : ` (${formatBytes(planned.bytes)})`}. ${PLANNED_NOTE}`}
      </Note>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <Note tone="neutral" heading="Planned in this test">
        {PLANNED_NOTE}
      </Note>
      <DestinationView destination={planned.content.destination} />
      <h4 className="tw:m-0 tw:text-sm tw:font-semibold">What this test would have sent</h4>
      <SentView content={planned.content} label="What this test would have sent" />
    </div>
  )
}

export function supportCode(code: string | null, details?: string | null) {
  if (details)
    return {
      summary: 'Details',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <pre className="tw:m-0 tw:max-h-64 tw:overflow-auto tw:text-xs tw:whitespace-pre-wrap">
            {details}
          </pre>
          {code && <code>{code}</code>}
        </div>
      ),
    }
  return code ? { summary: 'Code for support', body: <code>{code}</code> } : undefined
}

function SpendMeter({ stop, step }: { stop: BudgetStop; step: RunStep }) {
  const line = spentLine(stop)
  if (!line) return null
  const took = step.started_at && step.finished_at ? runElapsed(step, new Date()) : null
  return (
    <UsageBar
      value={spentShare(stop)}
      label={took ? `${line} · ${took}` : line}
      variant="warning"
    />
  )
}

function RawAnswer({ step }: { step: RunStep }) {
  const answer = rawAnswerOf(step.decision)
  if (!answer) return null
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Details</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content className="tw:flex tw:flex-col tw:gap-2 tw:pt-2">
        <span className="tw:text-sm">
          {answer.truncated
            ? 'The answer the agent was writing when it stopped, cut to its first 20,000 characters:'
            : 'The answer the agent was writing when it stopped:'}
        </span>
        <CodeBlock code={answer.text} label="The agent's answer" wrap />
      </Collapsible.Content>
    </Collapsible>
  )
}

function JobRunResult({ jobRun, output }: { jobRun: JobRunRef; output: string | null }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <span className="tw:text-sm tw:wrap-anywhere">
        {jobRunLine(jobRun)} <AppLink href={jobRun.href}>Open the job run</AppLink>
      </span>
      {output !== null && (
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>Show the step output</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content className="tw:pt-2">
            <CodeBlock code={output} label="Step output" />
          </Collapsible.Content>
        </Collapsible>
      )}
    </div>
  )
}

const MARKDOWN_LINES = 16

export function agentTextOf(step: RunStep): ReadonlySet<string> | undefined {
  return step.agent_text_fields ? new Set(step.agent_text_fields) : undefined
}

function AnswerValue({ row, title, view }: { row: AnswerRow; title: string; view?: MarkdownView }) {
  if (row.kind === 'markdown' && view)
    return <MarkdownValue name={row.label} text={row.value} shown={view} />
  if (row.kind === 'markdown') {
    return (
      <ReadMore lines={MARKDOWN_LINES}>
        <ProseInline source={row.value} />
      </ReadMore>
    )
  }
  if (row.kind === 'json') return <CodeBlock code={row.value} label={`${row.label} of ${title}`} />
  if (row.value.trim() === '') return <span className="tw:text-muted-foreground">empty</span>
  return row.value
}

function answerFacts(rows: AnswerRow[], title: string, view?: MarkdownView): Fact[] {
  return rows.map((row) => ({
    label: row.label,
    value: <AnswerValue row={row} title={title} view={view} />,
  }))
}

export function StepAnswer({
  rows,
  title,
  view,
}: {
  rows: AnswerRow[]
  title: string
  view?: MarkdownView
}) {
  const short = rows.filter((row) => row.kind === 'text')
  const long = rows.filter((row) => row.kind !== 'text')
  if (long.length === 0) {
    return (
      <FactList
        facts={answerFacts(short, title, view)}
        layout="properties"
        label={`Output of ${title}`}
      />
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {short.length > 0 && (
        <FactList
          facts={answerFacts(short, title, view)}
          layout="properties"
          label={`Output of ${title}`}
        />
      )}
      <FactList
        facts={answerFacts(long, title, view)}
        layout="stacked"
        label={short.length > 0 ? `More output of ${title}` : `Output of ${title}`}
      />
    </div>
  )
}

function StepDetail({
  step,
  title,
  sentBack,
  causeShown = false,
  invocations,
  jobRun,
  rerun,
  owner,
  dataNames,
  waits,
  onSettle,
}: {
  step: RunStep
  title: string
  sentBack: boolean
  causeShown?: boolean
  invocations: RunInvocation[]
  jobRun?: JobRunRef
  owner: string
  dataNames: ReadonlyMap<string, string>
  rerun?: { busy: boolean; start: () => void }
  waits?: ReactNode
  onSettle: (invocation: RunInvocation, outcome: WorkflowReconcileOutcome) => void
}) {
  const simulated = simulatedReceipt(step)
  const planned = simulated ? plannedAction(step) : null
  const preview = previewOf(step.output)
  const query = simulated ? null : queryResultOf(step.output)
  const answer = query ? null : answerRows(step.output, agentTextOf(step), step)
  const approval = approvalOf(step)
  const refusal = approval && approval.outcome !== 'approved' ? approval : null
  const raw = typeof step.decision?.error === 'string' ? step.decision.error : null
  const rawStep = refusal || !raw ? null : rawError(raw, stepErrorCode(step), title)
  const error =
    refusal && raw
      ? approvalCause(refusal, title)
      : rawStep
        ? rawStep.summary
        : raw
          ? plainRunError(raw)
          : null
  const decidingNow = step.waits_for?.kind === 'approval' && step.waits_for.you
  const mine = invocationsOf(invocations, step).filter(
    (invocation) => !decidingNow || !WAITING_INVOCATION.has(invocation.state),
  )
  const stopped = stepState(step) === 'cancelled'
  const budget = budgetStopOf(step.decision)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {waits}
      {budget && <SpendMeter stop={budget} step={step} />}
      {budget && <RawAnswer step={step} />}
      {sentBack && (
        <Note tone="neutral" heading="This round was sent back for rework">
          {error ?? 'An approval in this round was refused, so the next round replaced it.'}
        </Note>
      )}
      {(error || stopped) && !sentBack && !causeShown && (
        <Note
          tone={stopped ? 'neutral' : 'danger'}
          heading={stopped ? 'This step was stopped' : 'This step failed'}
          details={supportCode(stepErrorCode(step), rawStep?.details)}
        >
          {error ?? 'The run was stopped while this step ran.'}
        </Note>
      )}
      {simulated && !planned && (
        <Note tone="neutral" heading="Simulated receipt">
          Nothing was sent
          {simulated.contract ? ` for ${simulated.contract}` : ''}. A test run only pretends to
          write.
        </Note>
      )}
      {planned && <PlannedInTest planned={planned} />}
      {mine.map((invocation) => (
        <div key={invocation.id} className="tw:flex tw:flex-col tw:gap-3">
          {invocation.state === 'outcome_unknown' && (
            <SettleUnknown
              invocation={invocation}
              owner={owner}
              onSettle={(outcome) => onSettle(invocation, outcome)}
            />
          )}
          <InvocationFacts
            invocation={invocation}
            refused={refusal !== null && refusal.outcome !== 'expired'}
          />
        </div>
      ))}
      <StepDataReads step={step} title={title} names={dataNames} />
      {jobRun ? (
        <JobRunResult jobRun={jobRun} output={preview} />
      ) : query ? (
        <QueryRows result={query} output={step.output} title={title} />
      ) : answer ? (
        <StepAnswer rows={answer} title={title} />
      ) : (
        preview !== null && <CodeBlock code={preview} label={`Output of ${step.step_path}`} />
      )}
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

export interface StepFocus {
  stepId: string
  at: number
}

function AnswerInDiagram({ kind, onOpen }: { kind: 'question' | 'approval'; onOpen: () => void }) {
  return (
    <div>
      <Button type="button" variant="secondary" size="small" onClick={onOpen}>
        {kind === 'question' ? 'Answer' : 'Approve or reject'}
      </Button>
    </div>
  )
}

const DISCLOSURE_ARTIFACT = /\bin the artifact (\S+?)([.,;]?)(?=\s|$)/

function DisclosureLine({ api, line }: { api: ApiClient; line: string }) {
  const id = DISCLOSURE_ARTIFACT.exec(line)?.[1]
  const named = useQuery({
    queryKey: ['workflows', 'disclosure-artifact', id],
    enabled: id !== undefined,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { data } = await api.GET('/api/artifacts/{artifact_id}', {
        params: { path: { artifact_id: id as string } },
      })
      const title = (data as { title?: string | null } | undefined)?.title
      return typeof title === 'string' && title.trim() !== '' ? title.trim() : null
    },
  })
  const name = named.data
  if (!id || !name) return <li>{line}</li>
  const at = line.indexOf(id)
  return (
    <li>
      {line.slice(0, at)}
      <span title={id}>{name}</span>
      {line.slice(at + id.length)}
    </li>
  )
}

function PathsFacts({
  paths,
  titles,
  order,
  unanswered,
}: {
  paths: RunPaths
  titles: StepTitles
  order: readonly string[]
  unanswered: readonly string[]
}) {
  const facts: Fact[] = pathFacts(paths, titles, order, unanswered)
  if (facts.length === 0) return <p className="tw:m-0 tw:text-sm">No step ran.</p>
  return <FactList facts={facts} layout="properties" label="What this run covered" />
}

function openRunFact(
  label: string,
  text: string,
  runId: string,
  onOpen: (id: string) => void,
): Fact {
  return {
    label,
    value: (
      <Button type="button" variant="inline" onClick={() => onOpen(runId)}>
        {text}
      </Button>
    ),
  }
}

function runFacts(
  run: WorkflowRun,
  initiatorName: string | null | undefined,
  onOpen: (id: string) => void,
  rerunRunId: string | null | undefined,
): Fact[] {
  return [
    {
      label: 'Started by',
      value: startedBy({ ...run, initiator_name: initiatorName ?? run.initiator_name }),
    },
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
    ...(run.replayed_from_run_id
      ? [
          {
            label: 'Replays',
            value: (
              <Button
                type="button"
                variant="inline"
                onClick={() => onOpen(run.replayed_from_run_id as string)}
              >
                Open that run
              </Button>
            ),
          },
        ]
      : run.trigger_kind === 'replay'
        ? [{ label: 'Replays', value: 'The run it replayed no longer exists' }]
        : []),
    ...(run.rerun_of_run_id
      ? [openRunFact('Runs again', 'Open the failed run', run.rerun_of_run_id, onOpen)]
      : run.trigger_kind === 'rerun' && run.mode === 'live'
        ? [{ label: 'Runs again', value: 'The failed run no longer exists' }]
        : []),
    ...(rerunRunId ? [openRunFact('Run again as', 'Open the new run', rerunRunId, onOpen)] : []),
    ...(eventTime(run)
      ? [
          {
            label: 'Event time',
            value: (
              <>
                <Timestamp value={eventTime(run) as string} />
                {run.replay_context?.reconstructed
                  ? ' (estimated: that run never started, so this is when it was queued)'
                  : ''}
              </>
            ),
          },
        ]
      : []),
  ]
}

function RerunBody({
  steps,
  takesOver,
  titles,
}: {
  steps: RunStep[]
  takesOver: string[]
  titles: StepTitles
}) {
  const kept = new Set(takesOver)
  const taken = steps.filter((step) => kept.has(step.id))
  if (taken.length === 0) {
    return (
      <span>
        No step finished in this run, so the new live run starts from the beginning. Its steps ask
        for their approvals as usual.
      </span>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <span>
        A new live run takes over these steps from this run, without sending or approving them
        again:
      </span>
      <ul className="tw:m-0 tw:pl-5">
        {taken.map((step) => (
          <li key={step.id} title={stepPathText(step)}>
            {stepName(step, titles)}
          </li>
        ))}
      </ul>
      <span>
        It runs the step that failed and everything after it; those ask for their approvals again.
      </span>
    </div>
  )
}

function usdOf(value: unknown): number | null {
  const amount = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
  return Number.isFinite(amount) ? amount : null
}

export function budgetWorkflowStep(
  show: WorkflowShow,
  step: RunStep,
  stop: BudgetStop,
  titles: StepTitles,
  isOwner: boolean,
  ownerName: string,
): BudgetWorkflowStep | undefined {
  const head = show.versions[0] ?? show.version ?? null
  const headVersion = head?.version_number ?? show.version?.version_number
  if (headVersion == null) return undefined
  const definition = (head?.definition ?? show.version?.definition ?? {}) as Definition
  const body = stepsOf(definition).get(step.step_path)
  const budget = (definition.budget ?? {}) as Record<string, unknown>
  const own = body ? ((body.budget ?? {}) as Record<string, unknown>) : {}
  return {
    workflowId: show.artifact_id,
    stepName: step.step_path,
    stepTitle: titles.get(step.step_path) ?? step.step_path,
    stepUsd: body ? usdOf(own.usd) : stop.stepUsd,
    stepDefaultUsd: stop.stepDefaultUsd,
    workflowUsd: usdOf(budget.usd),
    headVersion,
    activates: isOwner && !show.instance && show.active_version === headVersion,
    newerDraft: show.active_version !== headVersion,
    canSave: show.can_manage === true && body !== undefined,
    ownerName,
    activeActivationId: show.active_activation_id ?? null,
  }
}

function eventTime(run: WorkflowRun): string | null {
  const at = run.replay_context?.started_at
  return typeof at === 'string' ? at : null
}

export function RunDetail({
  api,
  show,
  runId,
  isOwner,
  canStartRuns,
  onBack,
  onOpen,
  onForeign,
  embedded = false,
  renderDiagram,
  onShowVersion,
  picker,
}: {
  api: ApiClient
  show: WorkflowShow
  runId: string
  isOwner: boolean
  canStartRuns: boolean
  onBack: () => void
  onOpen: (id: string) => void
  onForeign: () => void
  embedded?: boolean
  renderDiagram?: (definition: Definition, version: number, focus: StepFocus | null) => ReactNode
  onShowVersion?: (version: number) => void
  picker?: RunPicker
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const appNames = useServiceAppNames(client, show.instance === true)
  const queryClient = useQueryClient()
  const now = useNow()
  const id = show.artifact_id
  const hash = useRouterState({ select: (state) => state.location.hash })
  const [stepsOpen, setStepsOpen] = useState(false)
  const stepsRef = useRef<HTMLDivElement>(null)
  const [youWaitSeen, setYouWaitSeen] = useState(false)
  const toSteps = useCallback((): (() => void) => {
    const go = () => stepsRef.current?.scrollIntoView?.({ block: 'start', behavior: 'auto' })
    const frame = window.requestAnimationFrame(go)
    const later = [120, 400, 900].map((wait) => window.setTimeout(go, wait))
    return () => {
      window.cancelAnimationFrame(frame)
      later.forEach((timer) => window.clearTimeout(timer))
    }
  }, [])
  const stopScroll = useRef<(() => void) | null>(null)
  useEffect(() => () => stopScroll.current?.(), [])
  const readAsText = () => {
    setStepsOpen(true)
    stopScroll.current?.()
    stopScroll.current = toSteps()
  }
  useEffect(() => {
    if (hash !== RUN_STEPS_ANCHOR) return
    setStepsOpen(true)
    return toSteps()
  }, [hash, toSteps])
  const [focus, setFocus] = useState<StepFocus | null>(null)
  const [cancelling, setCancelling] = useState(false)
  const [problem, setProblem] = useState<string | undefined>()
  const [confirmRerun, setConfirmRerun] = useState(false)
  const waitedForYou = useRef(new Set<string>())
  const [raising, setRaising] = useState(false)
  const [rerunProblem, setRerunProblem] = useState<string | undefined>()
  const [settleProblem, setSettleProblem] = useState<string | undefined>()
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
  const viewerWait = useViewerWaits(
    api,
    id,
    query.data?.run.id,
    (query.data?.steps ?? []) as unknown as RunStep[],
  )
  const youWait = ((query.data?.steps ?? []) as unknown as RunStep[]).some(
    (step) => step.waits_for?.you === true,
  )
  if (youWait && !youWaitSeen) {
    setYouWaitSeen(true)
    setStepsOpen(true)
  }
  const answers = useAnswerTask(api, [RUN_KEY(id, runId)])
  const [decided, setDecided] = useState<ReadonlySet<string>>(() => new Set())
  const decision = useApprovalDecision(api, [RUN_KEY(id, runId)], (choice) =>
    setDecided((current) => new Set(current).add(choice.approval.id)),
  )
  const seenState = query.data?.run.state
  const owningWorkflow = query.data?.run.artifact_id
  const foreign = owningWorkflow !== undefined && owningWorkflow !== id

  useEffect(() => {
    if (foreign) onForeign()
  }, [foreign, onForeign])

  useEffect(() => {
    if (seenState) void queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
    if (endedBadly(seenState)) {
      void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
      void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
    }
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
      client.reconcileInvocation(pick.invocation.run_id, pick.invocation.id, pick.outcome),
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
    onError: (error: unknown) => setSettleProblem(workflowError(error)),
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

  const runAgain = useMutation({
    mutationFn: () => client.rerunRun(runId),
    onSuccess: async (run) => {
      setConfirmRerun(false)
      setRerunProblem(undefined)
      toast.success('Running it again from the failed step')
      await Promise.all([
        refresh(),
        queryClient.invalidateQueries({ queryKey: RUN_KEY(id, runId) }),
      ])
      onOpen(run.id)
    },
    onError: (error: unknown) => setRerunProblem(workflowError(error)),
  })

  const replay = useMutation({
    mutationFn: () => client.startReplay(id, runId, show.active_activation_id),
    onSuccess: async (run) => {
      toast.success('Replay started as a test run')
      await refresh()
      onOpen(run.id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  const back = embedded ? null : (
    <div>
      <Button type="button" variant="invisible" size="small" onClick={onBack}>
        <ArrowLeftIcon size={14} aria-hidden />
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
            isNothingToSettle(query.error)
              ? 'Nothing here needs your answer any more.'
              : isForbidden(query.error)
                ? 'Only an Editor of this workflow, or the person who started the run, can open it.'
                : workflowError(query.error)
          }
        />
      </div>
    )
  }

  if (foreign) return <StateView state="loading" message="Opening the list…" />
  const detail = query.data
  const settleDialog = (
    <ConfirmAction
      open={settling !== null}
      title={settling?.outcome === 'accepted' ? 'Confirm it was sent?' : 'Mark as not sent?'}
      body={
        settling?.outcome === 'accepted'
          ? "The run carries on as if the send had worked. Nothing is sent again. This can't be changed afterwards."
          : "The step fails and this run never sends it again. If it actually went out, a later run may send it again. This can't be changed afterwards."
      }
      tone={settling?.outcome === 'not_sent' ? 'danger' : 'primary'}
      confirmLabel={settling?.outcome === 'accepted' ? 'Yes, it was sent' : 'Yes, mark as not sent'}
      busyLabel="Saving…"
      busy={settle.isPending}
      error={settleProblem}
      onCancel={() => {
        setSettling(null)
        setSettleProblem(undefined)
      }}
      onConfirm={() => settling && settle.mutate(settling)}
    />
  )
  const ownerName = show.owner_name ?? show.owner_email ?? 'the workflow owner'
  const onSettle = (invocation: RunInvocation, outcome: WorkflowReconcileOutcome) => {
    setSettleProblem(undefined)
    setSettling({ invocation, outcome })
  }

  if (detail.reduced) {
    const waiting = detail.invocations as unknown as RunInvocation[]
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {back}
        <SectionCard
          id="workflow-run-waiting"
          title="Waiting for your answer"
          description="You can settle these actions. Nothing else of the run is shown to you."
        >
          {waiting.length === 0 && (
            <StateView state="empty" message="Nothing is waiting for you. The run carries on." />
          )}
          {waiting.map((invocation) => (
            <div key={invocation.id} className="tw:flex tw:flex-col tw:gap-3">
              <SettleUnknown
                invocation={invocation}
                owner={ownerName}
                onSettle={(outcome) => onSettle(invocation, outcome)}
              />
              <InvocationFacts invocation={invocation} />
            </div>
          ))}
        </SectionCard>
        {settleDialog}
      </div>
    )
  }
  const run = detail.run
  const titles = stepTitles(detail.console?.definition as Definition | null | undefined, appNames)
  const dataNames = collectionNames(detail.console?.definition)
  const steps = detail.steps as unknown as RunStep[]
  const invocations = detail.invocations as unknown as RunInvocation[]
  const paths = detail.paths as unknown as RunPaths
  const deputyOnly = show.viewer_is_deputy === true && show.can_manage !== true
  const mayRunFromStep = canStartRuns && show.active_version != null && isSettled(run)
  const sameActivation = show.active_activation_id === run.activation_id
  const canRerun = mayRunFromStep && sameActivation && !show.paused
  const canReplay =
    (isOwner || (show.instance === true && canStartRuns)) &&
    show.active_version != null &&
    show.active_activation_id != null &&
    run.parent_run_id == null &&
    run.id === runId
  const usedVersion = detail.console?.definition_version
  const replayNote = canReplay
    ? `Runs the active version (v${show.active_version}) over this run's input; writes are only simulated.${
        usedVersion != null && usedVersion !== show.active_version
          ? ` (this run used v${usedVersion})`
          : ''
      }`
    : undefined
  const rerunState: RerunState | null =
    run.id === runId && detail.console?.rerun?.allowed === true ? detail.console.rerun : null
  const canRunAgain = rerunState != null && rerunState.run_id == null && rerunState.problem == null
  const blockedChecks = detail.console?.blocked_checks ?? []
  const versionTest = detail.console?.version_test === true
  const notAcknowledged = detail.console?.disclosure_not_acknowledged ?? []
  const runIssue = runProblem(run)
  const refusedStep = steps.find((step) => {
    const approval = approvalOf(step)
    return approval !== null && approval.outcome !== 'approved'
  })
  const refusal = refusedStep ? approvalOf(refusedStep) : null
  const refusedApproval =
    refusal && refusedStep && (run.state === 'failed' || run.state === 'rejected')
      ? approvalCause(refusal, stepName(refusedStep, titles))
      : null
  const budgetStep =
    run.state === 'failed'
      ? steps.find((step) => stepErrorCode(step) === BUDGET_STOP_CODE)
      : undefined
  const budgetStop = budgetStep ? budgetStopOf(budgetStep.decision) : null
  const sentBack = sentBackSteps(steps)
  const inDiagram =
    embedded &&
    renderDiagram !== undefined &&
    !show.deputy_view &&
    detail.console?.definition != null
  const lastName = allStepNames(detail.console?.definition as Definition | null | undefined).at(-1)
  const items: (CollapsibleListItem & { words: string[] })[] = steps.map((step) => {
    const wasSentBack = sentBack.has(step.id)
    const mark = wasSentBack
      ? stepMark({ state: SENT_BACK })
      : (refusalMark(step) ?? stepMark(step))
    const wait = step.waits_for ?? null
    const waitId = waitRef(step)
    if (wait?.you) waitedForYou.current.add(step.id)
    const waited = waitedForYou.current.has(step.id)
    return {
      id: waited ? `${step.id}:waited` : step.id,
      words: [stepName(step, titles)],
      summary: (
        <>
          {stepName(step, titles)} <StatusMark {...mark} quiet />
          {wasSentBack && ' · sent back for rework'}
          {wait?.you && ' · waits for you'}
          {step.attempts > 0 && ` · Attempt ${step.attempts} of ${step.max_attempts}`}
        </>
      ),
      detail: (
        <StepDetail
          step={step}
          title={stepName(step, titles)}
          sentBack={wasSentBack}
          causeShown={
            (refusedApproval !== null && step.id === refusedStep?.id) ||
            (budgetStop !== null && step.id === budgetStep?.id)
          }
          invocations={invocations}
          jobRun={detail.console?.job_runs?.[step.id]}
          owner={ownerName}
          dataNames={dataNames}
          onSettle={onSettle}
          waits={
            wait?.you &&
            inDiagram &&
            step.run_id === run.id &&
            !viewerWait(step).approval?.approver_unavailable ? (
              <AnswerInDiagram
                kind={wait.kind}
                onOpen={() => setFocus((last) => ({ stepId: step.id, at: (last?.at ?? 0) + 1 }))}
              />
            ) : wait ? (
              <StepWaits
                wait={wait}
                waitId={waitId}
                found={viewerWait(step)}
                sent={waitId !== null && (answers.problems[waitId] === '' || decided.has(waitId))}
                answering={waitId !== null && answers.busyTaskId === waitId}
                problem={(waitId && answers.problems[waitId]) || undefined}
                titles={titles}
                final={lastName !== undefined && step.step_path === lastName}
                onAnswer={answers.answer}
                onDecide={decision.choose}
              />
            ) : undefined
          }
          rerun={
            canRerun && step.run_id === run.id && !wasSentBack && !inReworkRound(step)
              ? {
                  busy: rerun.isPending,
                  start: () => rerun.mutate(step.step_path),
                }
              : undefined
          }
        />
      ),
      defaultOpen:
        (stepState(step) === 'failed' && !wasSentBack) || step.state === 'blocked' || waited,
    }
  })

  const failure = runFailure(detail, appNames)
  const cause = failure.reason
  const showNote = cause !== null
  const raiseAction =
    budgetStop && (show.can_manage || isOwner)
      ? [{ label: raiseLabel(budgetStop), onClick: () => setRaising(true) }]
      : []
  const rerunAction = canRunAgain
    ? [
        {
          label: 'Run again from the failed step',
          onClick: () => {
            setRerunProblem(undefined)
            setConfirmRerun(true)
          },
        },
      ]
    : []
  const replayAction = canReplay
    ? [
        {
          label: replay.isPending ? 'Starting…' : 'Replay as test run',
          onClick: () => {
            if (!replay.isPending) replay.mutate()
          },
        },
      ]
    : []
  const mark = runMark(run)
  const going = isOpen(run)
  const cost = finishedCost(detail.console?.cost, going)
  const elapsed = runElapsed(run, now)
  const status = [
    <StatusMark key="mark" {...mark} glyph={mark.tone === 'stopped'} />,
    <Timestamp key="when" value={run.started_at ?? run.created_at} />,
    usedVersion != null ? `version ${usedVersion}` : null,
    elapsed,
    cost,
    going ? runNote(run) : null,
  ].filter((part): part is NonNullable<typeof part> => Boolean(part))

  const rerunNote =
    rerunState?.problem &&
    rerunState.run_id == null &&
    !(rerunState.problem.code === 'version_changed' && show.active_version != null)
      ? rerunProblemText(rerunState.problem, {
          active: show.active_version != null,
          paused: show.paused != null,
        })
      : null
  const runNotes = (
    <>
      {cause !== null && (
        <Note
          tone={run.state === 'cancelled' ? 'neutral' : 'danger'}
          heading={
            budgetStop || /budget cannot cover/.test(runIssue?.text ?? '')
              ? 'A step stopped at its budget'
              : (failure.heading ?? runIssue?.heading ?? 'This run did not finish')
          }
          details={budgetStop ? undefined : supportCode(runIssue?.code ?? null, failure.details)}
          actions={[...raiseAction, ...rerunAction, ...replayAction]}
        >
          <div className="tw:flex tw:flex-col tw:gap-2">
            <span>{cause}</span>
            {rerunNote !== null && <span>{rerunNote}</span>}
            {blockedChecks.map((check) => (
              <CheckFix
                key={`${check.code}:${check.subject ?? ''}`}
                check={check}
                withMessage={false}
              />
            ))}
            {isOpen(run) && (
              <AppLink href={readinessHref(run.artifact_id, usedVersion ?? null, show.instance)}>
                {usedVersion != null
                  ? `Check readiness of version ${usedVersion}`
                  : 'Check readiness'}
              </AppLink>
            )}
          </div>
        </Note>
      )}
      {embedded && !showNote && rerunAction.length > 0 && (
        <Note tone="neutral" heading="A step failed" actions={rerunAction}>
          Run it again from that step.
        </Note>
      )}
      {!showNote && rerunNote !== null && (
        <Note tone="neutral" heading="Run again from the failed step is not offered">
          {rerunNote}
        </Note>
      )}
    </>
  )

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {back}
      <ApproverUnavailableNote
        api={api}
        steps={steps}
        refresh={[RUN_KEY(id, runId), RUNS_KEY(id), APPROVALS_KEY(id)]}
      />
      {embedded ? (
        <>
          <RunStatus
            run={run}
            steps={steps}
            titles={titles}
            cost={cost}
            designVersion={show.active_version ?? show.versions[0]?.version_number ?? undefined}
            onShowVersion={onShowVersion}
            onReadAsText={readAsText}
            picker={picker}
          />
          {runNotes}
        </>
      ) : (
        <SectionCard
          id="workflow-run"
          title={modeLabel(run)}
          actions={
            <>
              {!showNote && rerunAction.length > 0 && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  onClick={rerunAction[0]!.onClick}
                >
                  {rerunAction[0]!.label}
                </Button>
              )}
              {!showNote && replayAction.length > 0 && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={replay.isPending}
                  title={replayNote}
                  onClick={replayAction[0]!.onClick}
                >
                  {replayAction[0]!.label}
                </Button>
              )}
              {canCancel(run) && !deputyOnly && (
                <Button
                  type="button"
                  variant="danger"
                  size="small"
                  onClick={() => setCancelling(true)}
                >
                  Stop run
                </Button>
              )}
            </>
          }
        >
          <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:text-sm">
            {status.map((part, index) => (
              <span key={index} className="tw:inline-flex tw:items-center tw:gap-x-2">
                {index > 0 && <span aria-hidden>·</span>}
                {part}
              </span>
            ))}
          </p>
          {runNotes}
        </SectionCard>
      )}
      {!show.deputy_view &&
        detail.console?.definition != null &&
        renderDiagram?.(detail.console.definition as Definition, usedVersion ?? 0, focus)}
      {!embedded && detail.console && going && <RunProgressView data={detail.console} run={run} />}
      {versionTest && notAcknowledged.length > 0 && (
        <SectionCard
          id="workflow-run-disclosure"
          title="Where data would go"
          description={`${usedVersion != null ? `Version ${usedVersion}` : 'This version'} was not active, so nobody confirmed these yet. This test only simulated the writes; activating the version asks the owner to confirm each one.`}
        >
          <ul className="tw:m-0 tw:pl-5 tw:text-sm">
            {notAcknowledged.map((line) => (
              <DisclosureLine key={line} api={api} line={line} />
            ))}
          </ul>
        </SectionCard>
      )}
      {run.mode === 'test' && (
        <SectionCard
          id="workflow-run-paths"
          title="What this test run covered"
          description="Steps it reached and steps it did not, so you know what is still untested. Writes and the approvals they need are only simulated: nothing is sent and nobody is asked."
        >
          <PathsFacts
            paths={paths}
            titles={titles}
            order={allStepNames(detail.console?.definition as Definition | null | undefined)}
            unanswered={unansweredSteps(
              steps,
              detail.console?.definition as Definition | null | undefined,
            )}
          />
        </SectionCard>
      )}
      <div ref={stepsRef} className="scroll-anchor">
        <SectionCard
          id={RUN_STEPS_ANCHOR}
          title={embedded ? 'Steps as a list' : 'Steps'}
          collapsible={embedded ? 'closed' : undefined}
          open={embedded ? stepsOpen : undefined}
          onOpenChange={embedded ? setStepsOpen : undefined}
        >
          {items.length === 0 ? (
            <StateView state="empty" message="No step has started yet." />
          ) : (
            <CollapsibleList
              search={{ text: (item) => item.words, noun: { one: 'step', other: 'steps' } }}
              label="Steps of this run"
              items={items}
              initialCount={50}
              wrap
            />
          )}
        </SectionCard>
      </div>
      <Collapsible>
        <Collapsible.Trigger asChild>
          <ButtonInline>Details</ButtonInline>
        </Collapsible.Trigger>
        <Collapsible.Content className="tw:flex tw:flex-col tw:gap-4 tw:pt-3">
          <FactList
            facts={runFacts(
              run,
              detail.console?.initiator_name,
              onOpen,
              detail.console?.rerun?.run_id,
            )}
            layout="properties"
            label="About this run"
          />
          {detail.console && <RunActivityView data={detail.console} titles={titles} />}
        </Collapsible.Content>
      </Collapsible>
      {settleDialog}
      <ApprovalConfirm decision={decision} open />
      {budgetStop && budgetStep && (
        <RaiseBudgetDialog
          api={api}
          open={raising}
          onClose={() => setRaising(false)}
          stop={budgetStop}
          agentId={budgetStop.agentId}
          step={budgetWorkflowStep(show, budgetStep, budgetStop, titles, isOwner, ownerName)}
        />
      )}
      <ConfirmAction
        open={confirmRerun}
        title="Run again from the failed step?"
        body={<RerunBody steps={steps} takesOver={rerunState?.takes_over ?? []} titles={titles} />}
        tone="primary"
        confirmLabel="Run again"
        busyLabel="Starting…"
        busy={runAgain.isPending}
        error={rerunProblem}
        onCancel={() => {
          setConfirmRerun(false)
          setRerunProblem(undefined)
        }}
        onConfirm={() => runAgain.mutate()}
      />
      <ConfirmAction
        open={cancelling}
        title={stopTitle(run, now, picker?.runs)}
        body={stopRunBody(run)}
        confirmLabel="Yes, stop the run"
        busyLabel="Stopping…"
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
