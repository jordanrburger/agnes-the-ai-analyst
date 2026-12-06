import { Button, ButtonInline } from '@keboola/design'
import { ChevronDownIcon } from '@keboola/design/icons'
import { AppLink, OverflowMenu, StatusMark } from '../../patterns'
import { dateTime, momentText } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import {
  isOpen,
  modeLabel,
  QUEUED_LINE,
  QUEUED_WORD,
  rejectedAt,
  runElapsed,
  runMark,
  runNote,
  stepName,
  waitsForSession,
} from './runs'
import type { StepTitles } from './present'
import { personDecisionAnswer } from './taskAnswer'
import type { RunStep, WorkflowRun } from './types'
import { useNow } from './useNow'

export const RUN_STEPS_ANCHOR = 'workflow-run-steps'

const MENU_RUNS = 10

const startOf = (run: WorkflowRun): string => run.started_at ?? run.created_at

const WEEKDAY_MS = 6 * 24 * 60 * 60 * 1000

export function momentWhen(at: string, now: Date): string {
  return now.getTime() - new Date(at).getTime() >= WEEKDAY_MS
    ? dateTime(at, now)
    : momentText(at, now, { withDay: true })
}

export function runWhen(run: WorkflowRun, now: Date): string {
  return momentWhen(startOf(run), now)
}

export function runName(run: WorkflowRun, now: Date, among?: readonly WorkflowRun[]): string {
  const name = `${modeLabel(run)} · ${runWhen(run, now)}`
  const twin = among?.some(
    (other) => other.id !== run.id && `${modeLabel(other)} · ${runWhen(other, now)}` === name,
  )
  return twin ? `${name} · ${shortRunId(run.id)}` : name
}

export function stopTitle(run: WorkflowRun, now: Date, among?: readonly WorkflowRun[]): string {
  const when = (item: WorkflowRun) => runWhen(item, now)
  const name = `${modeLabel(run).toLowerCase()} of ${when(run)}`
  const twin = among?.some(
    (other) => other.id !== run.id && other.mode === run.mode && when(other) === when(run),
  )
  return `Stop the ${twin ? `${name} (${shortRunId(run.id)})` : name}?`
}

export function shortRunId(id: string): string {
  return id.replace(/^wfr_/, '').slice(0, 6)
}

type OutcomeStep = Partial<
  Pick<
    RunStep,
    'state' | 'output' | 'step_path' | 'branch' | 'iteration' | 'answer_schema' | 'person_step'
  >
> & {
  approval?: { outcome: string; reason: string | null } | null
}

function whereOf(step: OutcomeStep, titles?: StepTitles): string | null {
  return step.step_path !== undefined
    ? stepName(
        { step_path: step.step_path, branch: step.branch ?? '', iteration: step.iteration ?? 0 },
        titles,
      )
    : null
}

const WENT_ON = ', the run went on'

export function runOutcome(
  run: WorkflowRun,
  steps: readonly OutcomeStep[] | undefined,
  titles?: StepTitles,
): string | null {
  if (run.state !== 'rejected' && run.state !== 'succeeded') return null
  const went = run.state === 'succeeded' ? WENT_ON : ''
  for (const step of [...(steps ?? [])].reverse()) {
    const approval = step.approval
    if (approval && approval.outcome !== 'approved') {
      const where = whereOf(step, titles)
      return `${rejectedAt(where, where ? null : approval.reason)}${went}`
    }
  }
  return run.state === 'rejected' ? rejectedAt(null, run.failure_reason) : null
}

const NOT_OK = new Set(['reject', 'rejected', 'not ok', 'no'])

export function answeredNotOk(
  steps: readonly OutcomeStep[] | undefined,
  titles?: StepTitles,
): string | null {
  for (const step of [...(steps ?? [])].reverse()) {
    if (step.state !== 'succeeded') continue
    const answer = personDecisionAnswer(step.output, step)
    if (!answer) continue
    if (!NOT_OK.has(answer.verdict.toLowerCase())) return null
    const said = answer.verdict.toLowerCase() === 'reject' ? 'Rejected' : answer.verdict
    const where = whereOf(step, titles)
    const text = said === 'Rejected' ? rejectedAt(where, where ? null : answer.note) : null
    return `${text ?? `${said}${where ? ` at ${where}` : ''}`}${WENT_ON}`
  }
  return null
}

export function runSentence(
  run: WorkflowRun,
  steps: readonly Pick<RunStep, 'waits_for'>[] | undefined,
): string | null {
  if (!isOpen(run)) return null
  const waits = [...(steps ?? [])]
    .reverse()
    .flatMap((step) => (step.waits_for ? [step.waits_for] : []))
  const wait = waits.find((each) => each.you) ?? waits[0]
  if (wait?.you) return 'Waiting for you'
  if (wait?.name) return `Waiting for ${wait.name}`
  return runNote(run)
}

export interface RunPicker {
  runs: readonly WorkflowRun[]
  runHref: (runId: string) => string
  allRunsHref: string
  waiting?: ReadonlySet<string>
  moreWaiting?: { count: number; href: string }
}

export function runMenu(
  picker: RunPicker,
  shownId: string,
  now: Date,
  shown?: RunPicker['runs'][number],
): OverflowMenuItem[] {
  const known = shown && !picker.runs.some((item) => item.id === shown.id) ? [shown] : []
  const sorted = [...picker.runs, ...known].sort((a, b) => (startOf(a) < startOf(b) ? 1 : -1))
  const pinned = sorted.filter((item) => picker.waiting?.has(item.id))
  const rest = sorted.filter((item) => !picker.waiting?.has(item.id))
  const must = new Set([...pinned, ...rest.filter((item) => item.id === shownId)].map((i) => i.id))
  const room = Math.max(0, MENU_RUNS - must.size)
  const filled = new Set(
    rest
      .filter((item) => !must.has(item.id))
      .slice(0, room)
      .map((item) => item.id),
  )
  const others = [
    ...pinned,
    ...rest.filter((item) => must.has(item.id) || filled.has(item.id)),
  ].map((item) => ({
    label: [
      runName(item, now, picker.runs),
      picker.waiting?.has(item.id) ? 'Needs you' : runMark(item).label,
      item.definition_version != null ? `version ${item.definition_version}` : null,
      item.id === shownId ? 'shown now' : null,
    ]
      .filter(Boolean)
      .join(' · '),
    href: picker.runHref(item.id),
  }))
  return [...others, { label: 'All runs', href: picker.allRunsHref, separator: others.length > 0 }]
}

export function RunStatus({
  run,
  steps,
  cost,
  designVersion,
  onShowVersion,
  onReadAsText,
  picker,
  titles,
}: {
  run: WorkflowRun
  titles?: StepTitles
  steps?: readonly (Pick<RunStep, 'waits_for'> & OutcomeStep)[]
  cost?: string | null
  designVersion?: number
  onShowVersion?: (version: number) => void
  onReadAsText: () => void
  picker?: RunPicker
}) {
  const now = useNow()
  const queued =
    run.state === 'running' &&
    !run.cancel_requested_at &&
    steps?.some((step) => waitsForSession(step as Pick<RunStep, 'state' | 'decision'>)) === true
  const sentence = queued ? QUEUED_LINE : runSentence(run, steps)
  const waiting = !queued && sentence?.startsWith('Waiting for') === true
  const forYou = steps?.some((step) => step.waits_for?.you === true) === true
  const waitTone = forYou ? 'needs-you' : 'waiting'
  const mark = queued ? { tone: 'running' as const, label: QUEUED_WORD } : runMark(run)
  const outcome =
    runOutcome(run, steps, titles) ??
    (run.state === 'succeeded' ? answeredNotOk(steps, titles) : null)
  const ranOn = run.definition_version ?? null
  const name = runName(run, now, picker?.runs)
  const facts = [
    ranOn != null ? `version ${ranOn}` : null,
    runElapsed(run, now, waiting || mark.tone === 'needs-you'),
    cost ?? null,
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <div
        className={`tw:flex tw:min-h-8 tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:text-sm`}
      >
        <span className="tw:contents" title={waiting && sentence ? sentence : undefined}>
          <StatusMark
            size="md"
            className="tw:shrink-0"
            tone={waiting ? waitTone : mark.tone}
            label={waiting && sentence ? sentence : mark.label}
            glyph={waiting ? waitTone === 'waiting' : mark.tone === 'stopped'}
          />
        </span>
        {!waiting && sentence && <span>{sentence}</span>}
        {outcome && (
          <span className="tw:max-w-prose tw:min-w-0 tw:font-medium tw:wrap-anywhere">
            {outcome}
          </span>
        )}
        {picker?.moreWaiting && (
          <AppLink href={picker.moreWaiting.href}>
            {pluralize(picker.moreWaiting.count, 'more run')}
          </AppLink>
        )}
        {picker ? (
          <OverflowMenu
            label="Show another run"
            items={runMenu(picker, run.id, now, run).slice(0, -1)}
            footer={{ label: 'All runs', href: picker.allRunsHref }}
            align="start"
            trigger={
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={`${name}, show another run`}
                title="Show another run"
              >
                {name}
                <ChevronDownIcon size={14} aria-hidden />
              </Button>
            }
          />
        ) : (
          <span>{name}</span>
        )}
        <span className="tw:min-w-0 tw:text-muted-foreground">{facts}</span>
        <span className="tw:ml-auto tw:flex tw:shrink-0 tw:items-center tw:gap-4 tw:whitespace-nowrap">
          {picker && <AppLink href={picker.allRunsHref}>All runs</AppLink>}
          <ButtonInline onClick={onReadAsText}>Read the run as text</ButtonInline>
        </span>
      </div>
      {ranOn != null && designVersion != null && ranOn !== designVersion && (
        <span className="tw:text-xs tw:text-muted-foreground">
          {`This run used version ${ranOn}, so the diagram is version ${ranOn}. Design shows version ${designVersion}. `}
          {onShowVersion && (
            <ButtonInline onClick={() => onShowVersion(ranOn)}>
              {`Show version ${ranOn} in Design`}
            </ButtonInline>
          )}
        </span>
      )}
    </div>
  )
}

export function WaitingLine({
  count,
  runs,
  runIds,
  href,
}: {
  count: number
  runs?: readonly WorkflowRun[]
  runIds: readonly string[]
  href: string
}) {
  const now = useNow()
  const first = runIds[0] ? runs?.find((run) => run.id === runIds[0]) : undefined
  const extra = runIds.length - 1
  const detail = [
    first ? runName(first, now, runs) : null,
    extra > 0
      ? pluralize(extra, 'more run')
      : count > 1
        ? pluralize(count, 'approval or task', 'approvals or tasks')
        : null,
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <div className="tw:flex tw:min-h-8 tw:items-center tw:text-sm">
      <AppLink
        href={href}
        className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:text-inherit tw:no-underline tw:hover:underline"
      >
        <StatusMark size="md" tone="needs-you" label="Waiting for you" />
        {detail && <span className="tw:text-muted-foreground">{detail}</span>}
      </AppLink>
    </div>
  )
}
