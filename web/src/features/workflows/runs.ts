import {
  DONE_WORD,
  FINISHED_WORD,
  runStatus,
  STATUS_WORDS,
  type StatusTone,
  type StripFact,
} from '../../patterns'
import { durationText } from '../../patterns/moment'
import { humanize, stepTitles, tookOtherwise, type StepTitles } from './present'
import { notOkAnswer, personDecisionAnswer } from './taskAnswer'
import type {
  Definition,
  JobRunRef,
  NextSchedule,
  RunActivity,
  RunCost,
  RunConsole,
  RunInvocation,
  RunPaths,
  RunsSummary,
  RunStep,
  WorkflowRun,
  WorkflowRunDetail,
} from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatUsd } from '../../patterns/numberFormat'
import { BUDGET_STOP_CODE } from '../budget/raiseBudget'

const OPEN = new Set(['queued', 'running', 'waiting_for_approval', 'blocked', 'outcome_unknown'])
const SETTLED = new Set(['rejected', 'failed', 'cancelled', 'succeeded'])
const PREVIEW_LIMIT = 1200

export interface Mark {
  tone: StatusTone
  label: string
}

export function isOpen(run: Pick<WorkflowRun, 'state'>): boolean {
  return OPEN.has(run.state)
}

export function isSettled(run: Pick<WorkflowRun, 'state'>): boolean {
  return SETTLED.has(run.state)
}

export function canCancel(run: Pick<WorkflowRun, 'state' | 'cancel_requested_at'>): boolean {
  return isOpen(run) && !run.cancel_requested_at
}

export function runMark(run: Pick<WorkflowRun, 'state' | 'cancel_requested_at'>): Mark {
  if (isOpen(run) && run.cancel_requested_at) return { tone: 'running', label: 'Stopping' }
  switch (run.state) {
    case 'waiting_for_approval':
    case 'blocked':
    case 'outcome_unknown':
      return { tone: 'needs-you', label: STATUS_WORDS['needs-you'] }
    case 'rejected':
      return { tone: 'failed', label: STATUS_WORDS.failed }
    default:
      return runStatus(run.state)
  }
}

type StepLike = Pick<RunStep, 'state'> & {
  decision?: RunStep['decision']
  waits_for?: RunStep['waits_for']
}

export function stepState(step: StepLike): string {
  return step.state === 'failed' && step.decision?.cancelled === true ? 'cancelled' : step.state
}

export function decidedCase(
  step: (Pick<RunStep, 'state'> & { decision?: RunStep['decision'] }) | undefined,
): number | string | undefined {
  if (!step || (step.state !== 'succeeded' && step.state !== 'running')) return undefined
  const chosen = step.decision?.case
  return typeof chosen === 'number' || typeof chosen === 'string' ? chosen : undefined
}

export const SENT_BACK = 'sent_back'

export function sentBackSteps(
  steps: Pick<RunStep, 'id' | 'run_id' | 'step_path' | 'branch' | 'state' | 'decision'>[],
): Set<string> {
  const rounds = steps.flatMap((step) => {
    const iteration = step.decision?.iteration
    return typeof iteration === 'number' && step.decision && 'phase' in step.decision
      ? [{ runId: step.run_id, prefix: `${step.branch}${step.step_path}~`, current: iteration }]
      : []
  })
  const found = new Set<string>()
  for (const step of steps) {
    if (step.state !== 'failed' && step.state !== 'rejected') continue
    for (const { runId, prefix, current } of rounds) {
      if (runId !== step.run_id || !step.branch.startsWith(prefix)) continue
      const round = step.branch.slice(prefix.length).split('/')[0] ?? ''
      if (/^\d+$/.test(round) && Number(round) < current) found.add(step.id)
    }
  }
  return found
}

export function inReworkRound(step: Pick<RunStep, 'branch'>): boolean {
  return step.branch.includes('~')
}

export function runProblem(run: Pick<WorkflowRun, 'state' | 'error' | 'error_code'>): {
  heading: string
  text: string
  code: string | null
} | null {
  const code = run.error_code ?? null
  if (run.state === 'cancelled')
    return run.error && run.error !== 'cancelled'
      ? { heading: 'This run was stopped', text: run.error, code }
      : null
  if (!run.error) return null
  return {
    heading: isOpen(run) ? 'This run needs attention' : 'This run did not finish',
    text: run.error,
    code,
  }
}

export function stepErrorCode(step: Pick<RunStep, 'decision'>): string | null {
  const code = step.decision?.error_code
  return typeof code === 'string' && code ? code : null
}

const JOB_RUN_ENDINGS: Record<string, string> = {
  running: 'is running',
  succeeded: 'succeeded',
  failed: 'failed',
  timed_out: 'stopped at its time limit',
  lost: 'stopped: its container was gone',
}

export function jobRunLine(ref: JobRunRef): string {
  const subject = `Job ${ref.job_name} of ${ref.app_name}`
  if (!ref.status) return `${subject} ran; the app no longer keeps that run.`
  const ending = JOB_RUN_ENDINGS[ref.status] ?? ref.status
  const exit =
    ref.status === 'failed' && ref.exit_code != null ? ` (exit code ${ref.exit_code})` : ''
  const summary = ref.summary?.trim()
  return `${subject} ${ending}${exit}${summary && ref.status !== 'running' ? `: ${summary}` : ''}`
}

const ENDED_BADLY = new Set(['failed', 'blocked'])
const LIVE = new Set(['queued', 'running', 'waiting_for_approval'])

function statesKey(
  runs: readonly Pick<WorkflowRun, 'id' | 'state'>[],
  states: ReadonlySet<string>,
): string {
  return runs
    .filter((run) => states.has(run.state))
    .map((run) => `${run.id}:${run.state}`)
    .sort()
    .join(',')
}

export function endedBadlyKey(runs: readonly Pick<WorkflowRun, 'id' | 'state'>[]): string {
  return statesKey(runs, ENDED_BADLY)
}

export function liveRunsKey(runs: readonly Pick<WorkflowRun, 'id' | 'state'>[]): string {
  return statesKey(runs, LIVE)
}

export function endedBadly(state: string | undefined): boolean {
  return state !== undefined && ENDED_BADLY.has(state)
}

export const REFUSED_WORD = 'Refused'

export function refusalMark(step: StepLike): Mark | null {
  const approval = (step as { approval?: { outcome: string } | null }).approval
  if (!approval || approval.outcome === 'approved') return null
  return approval.outcome === 'expired'
    ? { tone: 'stopped', label: STATUS_WORDS.stopped }
    : { tone: 'failed', label: REFUSED_WORD }
}

export const QUEUED_WORD = 'Queued'
export const QUEUED_LINE = 'Waiting for a free agent session.'

export function waitsForSession(
  step: Pick<RunStep, 'state'> & { decision?: RunStep['decision'] },
): boolean {
  if (stepState(step) !== 'running') return false
  const detail = step.decision?.detail
  const note =
    detail && typeof detail === 'object' ? (detail as Record<string, unknown>).cap_note : undefined
  return typeof note === 'string' && note !== ''
}

export function stepMark(step: StepLike): Mark {
  if (waitsForSession(step) && !step.waits_for) return { tone: 'running', label: QUEUED_WORD }
  const state = stepState(step)
  if (step.waits_for && (state === 'running' || state === 'waiting_for_approval')) {
    if (step.waits_for.you) return { tone: 'needs-you', label: STATUS_WORDS['needs-you'] }
    return {
      tone: 'waiting',
      label: step.waits_for.name ? `Waiting for ${step.waits_for.name}` : STATUS_WORDS.waiting,
    }
  }
  if (stepState(step) === 'running' && decidedCase(step) !== undefined)
    return { tone: 'ready', label: DONE_WORD }
  switch (stepState(step)) {
    case 'pending':
    case 'skipped':
    case SENT_BACK:
      return { tone: 'stopped', label: STATUS_WORDS.stopped }
    case 'succeeded':
      return { tone: 'ready', label: DONE_WORD }
    default:
      return runMark({ state: stepState(step), cancel_requested_at: null })
  }
}

export function runNote(run: Pick<WorkflowRun, 'state'>): string | null {
  switch (run.state) {
    case 'waiting_for_approval':
      return 'Waiting for someone to approve an action.'
    case 'blocked':
      return 'Stopped until something it needs is fixed.'
    case 'outcome_unknown':
      return 'Not sure the last action was sent. It is never sent again by itself.'
    case 'rejected':
      return 'Rejected'
    default:
      return null
  }
}

export function versionOf(run: Pick<WorkflowRun, 'definition_version'>): string | null {
  return run.definition_version != null ? `Version ${run.definition_version}` : null
}

const EXCEPTION_NAME = /:?\s*\b[A-Z][A-Za-z]*(?:Error|Exception)\b/g

export function plainReason(reason: string): string {
  const stripped = reason
    .replace(EXCEPTION_NAME, '')
    .replace(/^\s*the approver could not answer\b/i, 'The approving agent could not answer')
    .trim()
    .replace(/[:;,]+$/, '')
  return stripped || reason.trim()
}

export function rejectedWord(reason: string | null | undefined): string {
  const text = reason ? plainReason(reason) : ''
  return text ? `Rejected: ${text.replace(/[.!?]+$/, '')}` : 'Rejected'
}

export function rejectedAt(where: string | null, reason: string | null | undefined): string {
  if (!where) return rejectedWord(reason)
  const text = reason ? plainReason(reason).replace(/[.!?]+$/, '') : ''
  return text ? `Rejected at ${where}: ${text}` : `Rejected at ${where}`
}

export function runRowNote(
  run: Pick<WorkflowRun, 'state'> & { failure_reason?: string | null },
): string | null {
  if (run.state === 'failed')
    return run.failure_reason ? plainReason(run.failure_reason) : 'Open the run to see why.'
  if (run.state === 'rejected') return rejectedWord(run.failure_reason)
  return runNote(run)
}

type FoldableRun = Pick<WorkflowRun, 'id' | 'mode' | 'state'> & {
  failure_reason?: string | null
}

export type RunEntry<T extends FoldableRun> =
  | { kind: 'run'; run: T }
  | { kind: 'fold'; runs: T[]; reason: string }

export function foldRuns<T extends FoldableRun>(runs: readonly T[]): RunEntry<T>[] {
  const entries: RunEntry<T>[] = []
  for (const run of runs) {
    const reason = run.mode === 'live' && run.state === 'failed' ? run.failure_reason : null
    const last = entries[entries.length - 1]
    if (reason && last?.kind === 'fold' && last.reason === reason) {
      last.runs.push(run)
      continue
    }
    if (
      reason &&
      last?.kind === 'run' &&
      last.run.failure_reason === reason &&
      isLiveFailure(last.run)
    ) {
      entries[entries.length - 1] = { kind: 'fold', runs: [last.run, run], reason }
      continue
    }
    entries.push({ kind: 'run', run })
  }
  return entries
}

function isLiveFailure(run: FoldableRun): boolean {
  return run.mode === 'live' && run.state === 'failed'
}

export interface StepApproval {
  outcome: 'denied' | 'expired' | 'unavailable' | 'approved'
  decided_via: string | null
  decided_by_name: string | null
  agent_slug: string | null
  reason: string | null
  decided_at: string | null
}

export function approvalOf(step: RunStep): StepApproval | null {
  return (step as RunStep & { approval?: StepApproval | null }).approval ?? null
}

export function approvalHeading(approval: StepApproval, title: string): string {
  if (approval.outcome === 'expired') return `The approval of '${title}' ran out`
  const who =
    approval.decided_via === 'agent'
      ? `Agent ${approval.agent_slug ?? 'approver'}`
      : (approval.decided_by_name ?? 'The approver')
  if (approval.outcome === 'unavailable') return `${who} could not answer '${title}'`
  return `${who} refused '${title}'`
}

function withStop(text: string): string {
  const trimmed = text.trim()
  return /[.!?…]$/.test(trimmed) ? trimmed : `${trimmed}.`
}

export function approvalReason(approval: StepApproval): string {
  const reason = approval.reason?.trim()
  if (approval.outcome === 'expired') return 'Nobody answered in time.'
  if (approval.outcome === 'unavailable') return 'Nothing was sent.'
  return reason ? withStop(reason) : 'No reason was given.'
}

export function approvalCause(approval: StepApproval, title: string): string {
  if (approval.outcome === 'expired')
    return `The approval of '${title}' ran out before anyone answered.`
  const who =
    approval.decided_via === 'agent'
      ? `Agent ${approval.agent_slug ?? 'approver'}`
      : (approval.decided_by_name ?? 'The approver')
  if (approval.outcome === 'unavailable')
    return `${who} could not answer the approval of '${title}', so nothing was sent.`
  const reason = approval.reason?.trim()
  return `${who} refused the approval of '${title}'${reason ? `: ${withStop(reason)}` : '.'}`
}

const ERROR_WORDS: Record<string, string> = {
  output_schema: 'output schema',
  input_schema: 'input schema',
}

const LOST_REPLY = /persisted but not delivered|\bmsg_[0-9a-f]{6,}/i

const PLAIN_ERRORS: readonly [RegExp, string][] = [
  [/concurrency_cap/i, 'Too many of your sessions were running at once. Try again in a moment.'],
  [
    /chat server (is|was) (shutting down|restarting)/i,
    'The chat server was restarting. Run it again.',
  ],
]

const TURN_CODES: Record<string, string> = {
  server_restarting: 'The chat server was restarting. Run it again.',
  concurrency_cap: 'Too many of your sessions were running at once. Try again in a moment.',
}

function capitalised(text: string): string {
  const trimmed = text.trim()
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
}

function turnFailure(error: string): string | null {
  const at = error.indexOf('{')
  if (at < 0 || !/turn_failed/.test(error.slice(0, at))) return null
  try {
    const body: unknown = JSON.parse(error.slice(at))
    if (typeof body !== 'object' || body === null) return null
    const { code, message } = body as { code?: unknown; message?: unknown }
    if (typeof code === 'string' && TURN_CODES[code]) return TURN_CODES[code]
    if (typeof message === 'string' && message.trim()) {
      const cleaned = message.split(/\s+[\u2014-]\s+/)[0] ?? message
      const sentence = capitalised(cleaned.replace(/[.!?]+$/, ''))
      return `${sentence}. Run it again.`
    }
  } catch {
    return 'The agent could not finish its turn. Run it again.'
  }
  return null
}

export function plainRunError(rawError: string, titles?: StepTitles): string {
  const error = rawError.replace(EXCEPTION_NAME, '')
  const turn = turnFailure(error)
  if (turn) return turn
  const known = PLAIN_ERRORS.find(([pattern]) => pattern.test(error))
  if (known) return known[1]
  if (LOST_REPLY.test(error))
    return "The agent's reply was lost before it reached the step. Run it again."
  const named = error.replace(/\b[Ss]tep ([A-Za-z0-9_.[\]~/-]+)/g, (match, path: string) => {
    const bare = path.replace(/[.:]+$/, '')
    const title = titles?.get(bare)
    if (title) return `'${title}'`
    return /[_/-]/.test(bare) ? `the step '${bare.replace(/[_-]+/g, ' ').trim()}'` : match
  })
  const unId = named
    .replace(/\bjob run [0-9a-f]{12,}\b/gi, 'the job run')
    .replace(/\b[0-9a-f]{20,}\b/gi, '')
    .replace(/\s{2,}/g, ' ')
  const worded = Object.entries(ERROR_WORDS).reduce(
    (text, [code, word]) => text.split(code).join(word),
    unId.trim(),
  )
  return worded.charAt(0).toUpperCase() + worded.slice(1)
}

export interface RunFailure {
  heading: string | null
  step: string | null
  code: string | null
  reason: string | null
  details: string | null
}

const RAW_ERROR_LENGTH = 200
const SCHEMA_FAILURE = 'schema_validation_failed'

function jsonIn(text: string): unknown {
  const start = text.indexOf('{')
  if (start < 0) return undefined
  try {
    return JSON.parse(text.slice(start))
  } catch {
    return undefined
  }
}

export function rawError(
  text: string,
  code: string | null,
  subject: string | null,
): { summary: string; details: string } | null {
  const parsed = jsonIn(text)
  const schema = code === SCHEMA_FAILURE || text.toLowerCase().includes(SCHEMA_FAILURE)
  if (!schema && parsed === undefined && text.length <= RAW_ERROR_LENGTH) return null
  const record =
    parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : undefined
  const parts = record
    ? ['message', 'raw_answer']
        .map((key) => record[key])
        .filter((value): value is string => typeof value === 'string' && value !== '')
    : []
  const details = parts.length > 0 ? parts.join('\n\n') : text
  const summary = schema
    ? `${subject ?? 'A step'}'s answer was not in the expected format.`
    : `${subject ?? 'A step'} failed. The details are behind Details.`
  return { summary, details }
}

const BUDGET_REASON = 'the next answer would have cost more than what was left.'

function specificReason(error: string): string | null {
  return /budget cannot cover/.test(error) ? 'It reached its budget.' : null
}

function failureSentence(step: string, error: string, titles: StepTitles): string {
  if (/budget cannot cover/.test(error)) return `${step} stopped at its budget: ${BUDGET_REASON}`
  const detail = plainRunError(
    error.replace(/^\s*[Ss]tep [^\s:]+:\s*/, '').replace(/^'[^']*':\s*/, ''),
    titles,
  )
  return /^(the step )?'[^']*'$/.test(detail) || detail === ''
    ? `${step} failed.`
    : `${step} failed. ${detail}`
}

export function runFailure(
  detail: WorkflowRunDetail,
  appNames?: ReadonlyMap<string, string>,
): RunFailure {
  const run = detail.run
  const titles = stepTitles(detail.console?.definition as Definition | null | undefined, appNames)
  const steps = detail.steps as unknown as RunStep[]
  const sentBack = sentBackSteps(steps)
  const refused = steps.find((step) => {
    const approval = approvalOf(step)
    return approval !== null && approval.outcome !== 'approved'
  })
  const refusal = refused ? approvalOf(refused) : null
  const ended = run.state === 'failed' || run.state === 'rejected'
  const handled = run.state === 'succeeded'
  const wentOn = ' The workflow went on its “otherwise” path.'
  const answeredNo = handled
    ? [...steps]
        .reverse()
        .find((step) => step.state === 'succeeded' && notOkAnswer(step.output, step) !== null)
    : undefined
  const saidNo = answeredNo ? notOkAnswer(answeredNo.output, answeredNo) : null
  const answerWentOn = tookOtherwise(
    detail.console?.definition as Definition | null | undefined,
    steps,
  )
    ? wentOn
    : ' The run went on.'
  const failed =
    (refusal && ended ? refused : undefined) ??
    steps.find((step) => stepState(step) === 'failed' && !sentBack.has(step.id))
  const issue = runProblem(run)
  const budgetStep =
    run.state === 'failed'
      ? steps.find((step) => stepErrorCode(step) === BUDGET_STOP_CODE)
      : undefined
  const handledRefusal = refusal !== null && refused !== undefined && handled
  const heading =
    refusal && refused && (ended || handled)
      ? approvalHeading(refusal, stepName(refused, titles))
      : answeredNo
        ? `'${stepName(answeredNo, titles)}' was ${saidNo === 'Not OK' ? 'answered Not OK' : 'rejected'}`
        : null
  const reason =
    refusal && refused && (ended || handled)
      ? `${approvalReason(refusal)}${handledRefusal ? wentOn : ''}`
      : answeredNo
        ? `${withStop(personDecisionAnswer(answeredNo.output, answeredNo)?.note ?? 'No reason was given.')}${answerWentOn}`
        : budgetStep
          ? `${stepName(budgetStep, titles)} stopped at its budget: ${BUDGET_REASON}`
          : issue
            ? failed &&
              run.state === 'failed' &&
              (!run.error_code || /budget cannot cover/.test(issue.text))
              ? failureSentence(stepName(failed, titles), issue.text, titles)
              : (specificReason(issue.text) ?? plainRunError(issue.text, titles))
            : null
  const code = (failed ? stepErrorCode(failed) : null) ?? run.error_code ?? null
  const raw =
    reason !== null && issue
      ? rawError(issue.text, code, failed ? stepName(failed, titles) : null)
      : null
  const rawShown = raw !== null && !heading && !budgetStep
  return {
    heading,
    step: failed ? stepName(failed, titles) : null,
    code,
    reason: rawShown ? raw.summary : reason,
    details: rawShown ? raw.details : null,
  }
}

export function finishedCost(cost: RunCost | null | undefined, open: boolean): string | null {
  if (!cost || !(Number(cost.usd) > 0)) return null
  return open ? costFact(cost) : money(cost.usd)
}

export function modeLabel(run: Pick<WorkflowRun, 'mode'>): string {
  return run.mode === 'test' ? 'Test run' : 'Live run'
}

export function triggerLabel(kind: string): string {
  switch (kind) {
    case 'manual':
      return 'By hand'
    case 'schedule':
      return 'Schedule'
    case 'webhook':
      return 'Webhook'
    case 'nested':
      return 'Another workflow'
    case 'rerun':
      return 'Run again from a step'
    case 'form':
      return 'Form'
    case 'replay':
      return 'Replay'
    default:
      return kind
  }
}

const BRANCH_SEGMENT = /([^/[~]+)(?:~(\d+)|\[(\d+)\])\//g

function repeatWords(branch: string): string[] {
  const words: string[] = []
  let rest = branch
  for (const match of branch.matchAll(BRANCH_SEGMENT)) {
    if (match[2] !== undefined) words.push(`round ${Number(match[2]) + 1}`)
    else words.push(`item ${Number(match[3]) + 1}`)
    rest = rest.replace(match[0], '')
  }
  const named = rest.replace(/\/+$/, '')
  if (named) words.push(`branch ${named}`)
  return words
}

export function stepPathText(step: Pick<RunStep, 'step_path' | 'branch'>): string {
  return `${step.branch}${step.step_path}`
}

export function stepName(
  step: Pick<RunStep, 'step_path' | 'branch' | 'iteration'>,
  titles?: StepTitles,
): string {
  const words = step.branch
    ? repeatWords(step.branch)
    : step.iteration > 0
      ? [`round ${step.iteration + 1}`]
      : []
  return [titles?.get(step.step_path) ?? humanize(step.step_path), ...words].join(' · ')
}

export function previewOf(value: unknown): string | null {
  if (value === null || value === undefined) return null
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return text.length > PREVIEW_LIMIT ? `${text.slice(0, PREVIEW_LIMIT)}…` : text
}

export interface SimulatedReceipt {
  contract: string | null
  businessEventKey: string | null
}

export function simulatedReceipt(step: Pick<RunStep, 'decision'>): SimulatedReceipt | null {
  const receipt = step.decision?.receipt as Record<string, unknown> | undefined
  if (!receipt || receipt.label !== 'simulated') return null
  return {
    contract: typeof receipt.contract === 'string' ? receipt.contract : null,
    businessEventKey:
      typeof receipt.business_event_key === 'string' ? receipt.business_event_key : null,
  }
}

export type PlannedTestAction =
  | { kind: 'action'; content: Record<string, unknown> }
  | { kind: 'too_large'; bytes: number | null; hash: string | null }

export function plannedAction(step: Pick<RunStep, 'decision'>): PlannedTestAction | null {
  const raw: unknown = step.decision?.planned
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null
  const planned = raw as Record<string, unknown>
  if (planned.too_large === true) {
    return {
      kind: 'too_large',
      bytes: typeof planned.bytes === 'number' ? planned.bytes : null,
      hash: typeof planned.payload_hash === 'string' ? planned.payload_hash : null,
    }
  }
  if (!('payload' in planned)) return null
  return { kind: 'action', content: planned }
}

export function invocationsOf(invocations: RunInvocation[], step: Pick<RunStep, 'id'>) {
  return invocations.filter((invocation) => invocation.step_run_id === step.id)
}

const INVOCATION_WORDS: Record<string, string> = {
  planned: 'Planned',
  claimed: 'Claimed',
  sent: 'Sent',
  succeeded: 'Done',
  failed: 'Failed',
  outcome_unknown: 'Not sure it was sent',
  cancelled: 'Stopped',
}

const ATTEMPT_WORDS: Record<string, string> = {
  claimed: 'Claimed',
  sent: 'Sent',
  accepted: 'Accepted',
  rejected: 'Rejected',
  unknown: 'Not sure it was sent',
  not_sent: 'Not sent',
}

const RECEIPT_WORDS: Record<string, string> = {
  sent: 'Sent',
  accepted: 'Accepted',
  rejected: 'Rejected',
  unknown: 'Not sure it was sent',
  reconciled_accepted: 'Accepted after checking',
  reconciled_not_sent: 'Confirmed not sent',
}

export const invocationWord = (state: string) => INVOCATION_WORDS[state] ?? state
export const attemptWord = (state: string) => ATTEMPT_WORDS[state] ?? state
export const receiptWord = (state: string) => RECEIPT_WORDS[state] ?? state

export function stepListText(names: readonly string[], titles?: StepTitles): string {
  return [...new Set(names.map((name) => titles?.get(name) ?? humanize(name)))].join(', ')
}

export const NOT_ANSWERED = 'Not answered'

export const PATH_GROUPS: readonly { key: keyof Omit<RunPaths, 'mode'>; label: string }[] = [
  { key: 'exercised', label: 'Ran' },
  { key: 'not_exercised', label: 'Did not run' },
  { key: 'simulated_writes', label: 'Writes only pretended' },
  { key: 'seeded', label: 'Used saved outputs' },
  { key: 'deduped', label: 'Already done before' },
]

export function pathFacts(
  paths: RunPaths | null | undefined,
  titles?: StepTitles,
  order?: readonly string[],
  unanswered: readonly string[] = [],
): { label: string; value: string }[] {
  if (!paths) return []
  const open = new Set(unanswered)
  const rank = new Map((order ?? [...(titles?.keys() ?? [])]).map((name, at) => [name, at]))
  const inOrder = (names: readonly string[]) =>
    names
      .map((name, at) => ({ name, at }))
      .sort(
        (a, b) =>
          (rank.get(a.name) ?? Number.MAX_SAFE_INTEGER) -
            (rank.get(b.name) ?? Number.MAX_SAFE_INTEGER) || a.at - b.at,
      )
      .map(({ name }) => name)
  return PATH_GROUPS.flatMap(({ key, label }) => {
    const all = paths[key] ?? []
    const names = key === 'exercised' ? all.filter((name) => !open.has(name)) : all
    const facts = names.length > 0 ? [{ label, value: stepListText(inOrder(names), titles) }] : []
    const waiting = key === 'exercised' ? all.filter((name) => open.has(name)) : []
    return waiting.length > 0
      ? [...facts, { label: NOT_ANSWERED, value: stepListText(inOrder(waiting), titles) }]
      : facts
  })
}

const RERUN_PROBLEMS: Record<string, string> = {
  version_changed:
    'This run used a version that is not the active one now. Replay it as a test run, or start a new run.',
  workflow_paused: 'The workflow is paused. Resume it first.',
  feature_disabled: 'Workflows are turned off on this instance.',
  failed_in_nested:
    'This run stopped inside a nested workflow. Running it again from there is not supported yet.',
  failed_in_rework:
    'This run stopped inside a rework block. Running it again from there is not supported yet.',
}

export function readableSentence(text: string): string {
  const parts = text
    .trim()
    .split(/;\s+/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
  if (parts.length === 0) return ''
  return parts.map((part) => (/[.!?]$/.test(part) ? part : `${part}.`)).join(' ')
}

export function rerunProblemText(
  problem: { code: string; message: string },
  state?: { active: boolean; paused: boolean },
): string {
  if (problem.code === 'version_changed' && state && !state.active) {
    return state.paused
      ? 'The workflow is paused, so no version is active. Resume it first.'
      : 'No version is active now. Activate a version first.'
  }
  return RERUN_PROBLEMS[problem.code] ?? readableSentence(problem.message)
}

export function runElapsed(
  run: Pick<WorkflowRun, 'started_at' | 'finished_at'>,
  now: Date,
  waiting = false,
): string {
  if (!run.started_at) return 'not started'
  const start = new Date(run.started_at).getTime()
  if (run.finished_at) return `took ${durationText(new Date(run.finished_at).getTime() - start)}`
  const since = durationText(Math.max(0, now.getTime() - start))
  return waiting ? `started ${since} ago` : `running for ${since}`
}

export function startedBy(
  run: Pick<WorkflowRun, 'trigger_kind' | 'initiator_name' | 'initiator_user_id' | 'started_from'>,
): string {
  const who = run.initiator_name ?? (run.initiator_user_id ? 'A person' : null)
  if (run.trigger_kind === 'webhook' && run.started_from === 'jira') return 'Jira'
  switch (run.trigger_kind) {
    case 'schedule':
    case 'webhook':
    case 'nested':
      return triggerLabel(run.trigger_kind)
    case 'rerun':
      return who ? `${who}, run again` : 'Run again'
    case 'replay':
      return who ? `${who}, replay` : 'Replay'
    case 'manual':
      return who ? `${who}, by hand` : triggerLabel('manual')
    case 'form':
      return who ? `${who}, from the form` : 'Form'
    default:
      return who ?? triggerLabel(run.trigger_kind)
  }
}

export function money(value: string): string {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return `$${value}`
  return formatUsd(amount, amount > 0 && amount < 1 ? 4 : 2)
}

const NOT_FINAL = 'so far'

function costValue(usd: string, final: boolean): string {
  return final ? money(usd) : `${money(usd)} ${NOT_FINAL}`
}

export function summaryFacts(summary: RunsSummary, going = true): StripFact[] {
  const final = summary.cost_final || !going
  return [
    { label: 'Runs', value: String(summary.runs) },
    { label: 'Steps run', value: String(summary.steps_executed) },
    {
      label: 'Total cost',
      value: costValue(summary.total_usd, final),
      hint: final
        ? 'What the runs started in this period cost.'
        : 'What the runs started in this period have cost so far. A step that is still running, or whose cost is not known yet, is added once its cost is known.',
    },
    {
      label: 'Average per run',
      value: summary.average_usd == null ? '—' : costValue(summary.average_usd, final),
    },
  ]
}

export function costFact(cost: RunCost | null | undefined): string | null {
  return cost ? costValue(cost.usd, cost.final) : null
}

export function costText(cost: RunCost | null | undefined): string | null {
  const value = costFact(cost)
  return value ? `Cost ${value}` : null
}

export function scheduleNote(schedule: NextSchedule | null | undefined): string | null {
  switch (schedule?.status) {
    case 'paused':
      return 'Paused, so nothing starts until it is resumed'
    case 'inactive':
      return 'No version is active'
    case 'previous_open':
      return 'The previous run is still open, so the next one waits'
    case 'due':
      return 'Due now, starts at the next check'
    default:
      return null
  }
}

export function progressText(progress: RunConsole['progress'], elapsed: string): string {
  const finished = pluralize(progress.finished, 'step finished', 'steps finished')
  const now =
    progress.current.length > 0
      ? `, now: ${progress.current.map((name) => name.replace(/_/g, ' ')).join(', ')}`
      : ''
  return `${finished}${now}, ${elapsed}`
}

const MILESTONES: Record<string, string> = {
  run_created: 'Run created',
  run_started: 'Run started',
  cancel_requested: 'Stop requested',
  step_started: 'Step started',
  approval_requested: 'Approval requested',
  task_opened: 'Task opened',
  task_answered: 'Task answered',
  action_sent: 'Action sent',
  data_read: 'Data read',
}

export function milestoneText(item: RunActivity, titles?: StepTitles): string {
  const where = item.step_path
    ? `: ${stepName({ step_path: item.step_path, branch: item.branch ?? '', iteration: 0 }, titles)}`
    : ''
  switch (item.kind) {
    case 'run_finished':
      return `Run ${item.state === 'succeeded' ? FINISHED_WORD.toLowerCase() : runMark({ state: item.state ?? '', cancel_requested_at: null }).label.toLowerCase()}`
    case 'step_finished':
      return `Step ${stepMark({ state: item.state ?? '' }).label.toLowerCase()}${where}${item.attempts && item.attempts > 1 ? ` after ${item.attempts} attempts` : ''}`
    case 'approval_decided':
      return `Approval ${item.state === 'rejected' ? 'refused' : 'approved'}${where}`
    case 'approval_escalated':
      return `Approval handed to a person${where}`
    case 'receipt_event':
      return `Receipt: ${receiptWord(item.state ?? '')}${where}`
    default:
      return `${MILESTONES[item.kind] ?? item.kind}${where}`
  }
}
