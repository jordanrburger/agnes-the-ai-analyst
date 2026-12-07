import { Button, ButtonInline } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import {
  ActivityList,
  DeltaChip,
  FactList,
  ListRow,
  OverflowMenu,
  PersonAvatar,
  StateView,
  StatusMark,
  dateTime,
  formatNumber,
  formatUsd,
  momentText,
  pluralize,
  type ActivityRowItem,
  type DetailHeader,
  type DetailSection,
  type Fact,
  type NoteItem,
  type StatusTone,
  type StripFact,
} from '../../patterns'
import {
  brainScoreKeys,
  isActiveRun,
  SETS_PREFIX,
  type GridCell,
  type RunDetail,
  type RunRow,
  type SetDetail,
  type SetPersona,
} from './api'
import type { SetSearch } from './search'

type Open = (next: Partial<SetSearch>) => void

const SHOWN_RUNS = 5

export const SET_NOT_FOUND = <StateView state="not_found" message="This set no longer exists" />

export const personaName = (persona: Pick<SetPersona, 'label'>): string =>
  persona.label ?? 'Someone'

const ofText = ([part = 0, whole = 0]: number[]): string =>
  `${formatNumber(part)} of ${formatNumber(whole)}`

const hasWhole = (pair: number[]): boolean => (pair[1] ?? 0) > 0

function ScoreChange({ change }: { change: number }) {
  if (change === 0)
    return <DeltaChip movement="flat" short="=" text="No change since the last run" />
  const up = change > 0
  const size = formatNumber(Math.abs(change))
  return (
    <DeltaChip
      movement={up ? 'up' : 'down'}
      tone={up ? 'good' : 'bad'}
      short={size}
      text={`${up ? 'Up' : 'Down'} ${size} since the last run`}
    />
  )
}

export function runAgainLabel(set: SetDetail): string {
  const verb = set.runs.length > 0 ? 'Run again' : 'Run'
  const estimate = set.cost.next_estimate_usd
  return estimate === null ? verb : `${verb} · about ${formatUsd(estimate)}`
}

function lastRunWords(run: RunRow | undefined, now: Date): string | null {
  if (!run?.started_at) return null
  const when = momentText(run.started_at, now, { withDay: true })
  return run.started_by_name ? `last run by ${run.started_by_name}, ${when}` : `last run ${when}`
}

const runCost = (run: RunRow): string =>
  run.budget_usd === null
    ? formatUsd(run.cost_usd ?? 0)
    : `${formatUsd(run.cost_usd ?? 0)} of ${formatUsd(run.budget_usd)}`

const doneOf = (run: RunRow): string => ofText([run.coverage.done, run.coverage.planned])

export const activeRunOf = (set: SetDetail, selected: RunRow | undefined): RunRow | undefined =>
  selected && isActiveRun(selected.status)
    ? selected
    : set.runs.find((run) => run.id !== selected?.id && isActiveRun(run.status))

export interface SetHeaderContext {
  now: Date
  activeRun?: RunRow
  stop: () => void
  busy: boolean
  addQuestion: () => void
  run: () => void
  rename: () => void
  pin: () => void
  archive: () => void
  unarchive: () => void
}

export function setHeader(set: SetDetail, ctx: SetHeaderContext): DetailHeader {
  const archived = set.set.archived_at !== null
  const subtitle = [
    pluralize(set.questions.length, 'question'),
    pluralize(set.personas.length, 'person', 'people'),
    lastRunWords(set.runs[0], ctx.now),
  ]
    .filter(Boolean)
    .join(' · ')
  const runBlocked = archived
    ? 'Unarchive the set first'
    : set.questions.length === 0
      ? 'Add a question first'
      : set.personas.length === 0
        ? 'Add a person first'
        : undefined
  return {
    title: set.set.title,
    back: { href: '/knowledge/score', label: 'Brain Score' },
    subtitle,
    status: ctx.activeRun
      ? { tone: 'running', label: `Running · ${doneOf(ctx.activeRun)}` }
      : archived
        ? { tone: 'stopped', label: 'Archived' }
        : undefined,
    secondaryAction: ctx.activeRun ? (
      <Button variant="secondary" onClick={ctx.stop}>
        Stop run
      </Button>
    ) : (
      <Button
        variant="secondary"
        disabledReason={archived ? 'Unarchive the set first' : undefined}
        onClick={ctx.addQuestion}
      >
        Add question
      </Button>
    ),
    primaryAction: ctx.activeRun ? undefined : (
      <Button variant="primary" disabledReason={runBlocked} onClick={ctx.run}>
        {runAgainLabel(set)}
      </Button>
    ),
    menu: archived
      ? [{ label: 'Unarchive', disabled: ctx.busy, onSelect: ctx.unarchive }]
      : [
          { label: 'Rename', onSelect: ctx.rename },
          ...(set.set.pinned
            ? []
            : [{ label: 'Show in Brain menu', disabled: ctx.busy, onSelect: ctx.pin }]),
          { label: 'Archive', onSelect: ctx.archive },
        ],
  }
}

export function setFacts(set: SetDetail, run: RunDetail | undefined): StripFact[] {
  if (!run) return []
  if (isActiveRun(run.run.status)) {
    const previous = set.runs.find(
      (r) => r.id !== run.run.id && !isActiveRun(r.status) && r.score !== null,
    )
    return [
      ...(previous ? [{ label: 'Previous run', value: formatNumber(previous.score!) }] : []),
      { label: 'Done', value: doneOf(run.run) },
      { label: 'Spent so far', value: runCost(run.run) },
    ]
  }
  const { breakdown } = run
  const { coverage } = run.run
  const score: StripFact[] = !run.run.complete
    ? [
        {
          label: 'Brain Score',
          value: 'Incomplete',
          hint: `${ofText([coverage.done, coverage.planned])} answers ran`,
        },
      ]
    : breakdown?.score != null
      ? [
          {
            label: 'Brain Score',
            value: (
              <span className="tw:inline-flex tw:items-center tw:gap-2">
                {formatNumber(breakdown.score)}
                {breakdown.change !== null && <ScoreChange change={breakdown.change} />}
              </span>
            ),
          },
        ]
      : []
  if (!breakdown) return score
  const leaks = breakdown.leaks > 0 ? ` · ${pluralize(breakdown.leaks, 'leak')}` : ''
  const perAnswer =
    breakdown.cost_per_answer_usd === null
      ? ''
      : ` · ${formatUsd(breakdown.cost_per_answer_usd)} an answer`
  return [
    ...score,
    ...(hasWhole(breakdown.right) ? [{ label: 'Right', value: ofText(breakdown.right) }] : []),
    ...(hasWhole(breakdown.trusted)
      ? [{ label: 'Trusted path', value: ofText(breakdown.trusted) }]
      : []),
    ...(hasWhole(breakdown.access)
      ? [{ label: 'Access', value: `${ofText(breakdown.access)}${leaks}` }]
      : []),
    { label: 'This run cost', value: `${formatUsd(breakdown.cost_usd)}${perAnswer}` },
  ]
}

function cellWhere(set: SetDetail, cell: GridCell): string {
  const persona = set.personas.find((p) => p.id === cell.persona_id)
  const question = set.questions.find((q) => q.id === cell.question_id)
  return [persona ? personaName(persona) : null, question?.question ?? null]
    .filter(Boolean)
    .join(' · ')
}

function stopWords(run: RunRow): { said: string; tone: 'warn' | 'danger' } | null {
  const reason = run.stop_reason
  if (!reason) return null
  if (reason === 'budget') {
    const budget =
      run.budget_usd === null ? 'its budget' : `its budget of ${formatUsd(run.budget_usd)}`
    return { said: `stopped at ${budget}`, tone: 'warn' }
  }
  if (reason === 'cancelled') return { said: 'stopped', tone: 'warn' }
  if (reason === 'switched_off')
    return { said: 'stopped: Brain Score was switched off', tone: 'warn' }
  if (reason === 'persona_inactive' || reason === 'persona_missing')
    return { said: 'stopped: a person in it was deactivated', tone: 'danger' }
  return { said: 'stopped: you can no longer view as a person in it', tone: 'danger' }
}

function stopItem(run: RunRow): NoteItem | null {
  const stop = stopWords(run)
  if (!stop) return null
  return {
    id: 'stopped',
    tone: stop.tone,
    title: stop.said === 'stopped' ? 'This run was stopped' : `This run ${stop.said}`,
  }
}

export function setNoteItems(set: SetDetail, run: RunDetail | undefined, open: Open): NoteItem[] {
  if (!run || isActiveRun(run.run.status)) return []
  const items: NoteItem[] = []
  const stop = stopItem(run.run)
  if (stop) items.push(stop)
  const leaks = run.grid.filter((cell) => cell.leak)
  const firstLeak = leaks.find((cell) => cell.attempt_id !== null)
  if (leaks.length > 0) {
    const first = leaks[0]!
    items.push({
      id: 'leak',
      tone: 'danger',
      title: leaks.length === 1 ? 'Leak' : pluralize(leaks.length, 'leak'),
      detail: leaks.length === 1 ? cellWhere(set, first) : undefined,
      action: firstLeak?.attempt_id
        ? { label: 'Open', onClick: () => open({ attempt: firstLeak.attempt_id! }) }
        : undefined,
    })
  }
  const drifts = run.run.open_drifts
  if (drifts > 0) {
    const first = run.grid.find((cell) => cell.grade === 'changed' && cell.attempt_id !== null)
    items.push({
      id: 'drift',
      tone: 'warn',
      title: `${pluralize(drifts, 'answer')} changed`,
      detail: 'by the same trusted path',
      action: first?.attempt_id
        ? { label: 'Review', onClick: () => open({ attempt: first.attempt_id! }) }
        : undefined,
    })
  }
  if (!isActiveRun(run.run.status) && !run.run.complete) {
    const { done, planned } = run.run.coverage
    items.push({
      id: 'incomplete',
      tone: 'warn',
      title: 'This run is incomplete',
      detail: `${ofText([done, planned])} answers ran`,
    })
  }
  return items
}

function runTone(run: RunRow): StatusTone {
  if (isActiveRun(run.status)) return 'running'
  if (run.leaks > 0) return 'failed'
  if (run.open_drifts > 0) return 'needs-you'
  if (!run.complete) return 'stopped'
  return 'ready'
}

function runOutcome(run: RunRow): string {
  const cost = run.cost_usd === null ? null : formatUsd(run.cost_usd)
  if (isActiveRun(run.status)) return [doneOf(run), cost].filter(Boolean).join(' · ')
  if (!run.complete) return ['Incomplete', cost].filter(Boolean).join(' · ')
  const change =
    run.change === null || run.change === 0
      ? ''
      : ` ${run.change > 0 ? '▲' : '▼'}${formatNumber(Math.abs(run.change))}`
  const score = run.score === null ? null : `${formatNumber(run.score)}${change}`
  return [score, cost].filter(Boolean).join(' · ')
}

export interface SetAsideContext {
  selectedRunId?: string
  open: Open
  addPerson: () => void
  removePerson: (id: string) => void
}

function costFacts(set: SetDetail, live: RunRow | undefined): Fact[] {
  const { cost } = set
  if (live)
    return [
      { label: 'Spent so far', value: runCost(live) },
      { label: 'Answers done', value: doneOf(live) },
      {
        label: 'Expected total',
        value: live.estimate_usd === null ? '—' : `about ${formatUsd(live.estimate_usd)}`,
      },
    ]
  const perAnswer =
    cost.next_answers !== null && cost.per_answer_usd !== null
      ? `${pluralize(cost.next_answers, 'answer')} × about ${formatUsd(cost.per_answer_usd)}`
      : null
  return [
    {
      label: 'Next run',
      value:
        cost.next_estimate_usd === null ? (
          '—'
        ) : (
          <span className="tw:flex tw:flex-col">
            <span>about {formatUsd(cost.next_estimate_usd)}</span>
            {perAnswer && <span className="tw:text-xs tw:text-muted-foreground">{perAnswer}</span>}
          </span>
        ),
    },
    { label: 'Stops at', value: formatUsd(cost.budget_usd) },
    ...(cost.last_run_usd === null
      ? []
      : [{ label: 'Last run', value: formatUsd(cost.last_run_usd) }]),
    ...(cost.month_usd === null
      ? []
      : [{ label: 'This month, all sets', value: formatUsd(cost.month_usd) }]),
  ]
}

export function runActivityItems(
  runs: RunRow[],
  now: Date,
  selectedRunId: string | undefined,
  onPick: (runId: string) => void,
): ActivityRowItem[] {
  return runs.map((run) => ({
    id: run.id,
    title: isActiveRun(run.status)
      ? 'Now · running'
      : run.started_at
        ? dateTime(run.started_at, now)
        : 'Queued',
    context:
      [
        run.started_by_name ? `by ${run.started_by_name}` : null,
        isActiveRun(run.status) ? null : stopWords(run)?.said,
      ]
        .filter(Boolean)
        .join(' · ') || undefined,
    tone: runTone(run),
    when: runOutcome(run),
    current: run.id === selectedRunId,
    onOpen: () => onPick(run.id),
  }))
}

const runItems = (
  set: SetDetail,
  live: RunRow | undefined,
  now: Date,
  ctx: SetAsideContext,
): ActivityRowItem[] =>
  runActivityItems(
    set.runs.slice(0, SHOWN_RUNS).map((r) => (live && r.id === live.id ? live : r)),
    now,
    ctx.selectedRunId,
    (run) => ctx.open({ run }),
  )

function PersonRow({
  persona,
  editable,
  onRemove,
}: {
  persona: SetPersona
  editable: boolean
  onRemove: () => void
}) {
  const name = personaName(persona)
  const sub = persona.run_blocked_reason
    ? persona.run_blocked_reason
    : persona.may_view
      ? (persona.reach_note ?? undefined)
      : `You can't view as ${name}`
  return (
    <ListRow
      interactive={false}
      mark={<PersonAvatar aria-hidden user={{ name, email: undefined }} size={24} />}
      title={name}
      sub={sub}
      meta={
        persona.run_blocked_reason ? (
          <StatusMark tone="stopped" label="Left out of runs" />
        ) : undefined
      }
      action={
        editable ? (
          <OverflowMenu
            label={`More for ${name}`}
            variant="invisible"
            size="icon-sm"
            items={[{ label: 'Remove', danger: true, onSelect: onRemove }]}
          />
        ) : undefined
      }
    />
  )
}

export function setAside(
  set: SetDetail,
  run: RunDetail | undefined,
  ctx: SetAsideContext,
  now: Date = new Date(),
): DetailSection[] {
  const editable = set.set.archived_at === null
  const live = run && isActiveRun(run.run.status) ? run.run : undefined
  const people: DetailSection =
    set.personas.length === 0
      ? {
          id: 'people',
          title: 'People',
          body: (
            <StateView
              state="empty"
              message="No people yet"
              action={
                editable ? <ButtonInline onClick={ctx.addPerson}>Add</ButtonInline> : undefined
              }
            />
          ),
        }
      : {
          id: 'people',
          title: 'People',
          description: 'You can add only people you may view as. Admin powers are off in a run.',
          actions: editable ? <ButtonInline onClick={ctx.addPerson}>Add</ButtonInline> : undefined,
          body: set.personas.map((persona) => (
            <PersonRow
              key={persona.id}
              persona={persona}
              editable={editable && persona.may_view}
              onRemove={() => ctx.removePerson(persona.id)}
            />
          )),
        }
  return [
    {
      id: 'cost',
      title: live ? 'This run' : 'Cost',
      body: (
        <FactList
          layout="columns"
          label={live ? 'This run' : 'Cost'}
          facts={costFacts(set, live)}
        />
      ),
    },
    {
      id: 'runs',
      title: 'Runs',
      actions:
        set.runs.length > 0 ? (
          <ButtonInline onClick={() => ctx.open({ runs: '1' })}>History</ButtonInline>
        ) : undefined,
      body:
        set.runs.length === 0 ? (
          <StateView state="empty" message="No runs yet" />
        ) : (
          <ActivityList
            search={{ bounded: 'At most the five newest runs; the Runs panel lists the rest.' }}
            label="Runs"
            layout="compact"
            items={runItems(set, live, now, ctx)}
          />
        ),
    },
    people,
  ]
}

export function useRefreshSet(setId: string) {
  const queryClient = useQueryClient()
  return () => {
    void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(setId) })
    void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
    void queryClient.invalidateQueries({ queryKey: brainScoreKeys.summary })
  }
}

export function useSetActions(api: ApiClient, setId: string) {
  const refresh = useRefreshSet(setId)
  const path = { params: { path: { set_id: setId } } }
  const pin = useMutation({
    mutationFn: () => unwrap(api.POST('/api/admin/brain-score/sets/{set_id}/pin', path)),
    meta: { success: 'Shown in the Brain menu.' },
    onSuccess: refresh,
  })
  const unarchive = useMutation({
    mutationFn: () => unwrap(api.POST('/api/admin/brain-score/sets/{set_id}/unarchive', path)),
    meta: { success: 'Set unarchived.' },
    onSuccess: refresh,
  })
  return { pin, unarchive, busy: pin.isPending || unarchive.isPending }
}
