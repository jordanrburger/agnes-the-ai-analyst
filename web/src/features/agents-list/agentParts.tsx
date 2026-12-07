import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useId, type ReactNode } from 'react'
import {
  AppLink,
  ActivityList,
  OverflowMenu,
  relativeAgo,
  StateView,
  type ActivityItem,
  type OverflowMenuItem,
} from '../../patterns'
import { SectionTitle } from '../../patterns/RecordTitle'
import { runStatus, STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import { cadenceWords } from '../agent-schedules/cadence'
import { isStuck, scheduleHealth } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentRunsPage, AgentsListApi } from './api'
import { isFailed, runLabel, runRow } from './RunDrawer'
import { elapsed, sinceDate, whenShort } from './when'

export const RECENT = 10
export const SHOWN_RUNS = 3

export const isLive = (status: string | undefined) => status === 'running' || status === 'queued'

const running = (page: AgentRunsPage | undefined) =>
  (page?.data ?? []).some((r) => isLive(r.status))

export function Muted({ children }: { children: ReactNode }) {
  return <p className="agent-detail__muted">{children}</p>
}

export function Dot() {
  return (
    <span aria-hidden className="agent-detail__dot">
      ·
    </span>
  )
}

export function SectionHead({
  label,
  actions = [],
  menu = [],
}: {
  label: string
  actions?: { label: string; onClick?: () => void; href?: string }[]
  menu?: OverflowMenuItem[]
}) {
  return (
    <div className="agent-detail__section-head">
      <SectionTitle className="agent-detail__section-label">{label}</SectionTitle>
      {actions.map((a) => (
        <span key={a.label} className="agent-detail__section-action">
          <Dot />
          {a.href ? (
            <ButtonInline variant="link-reverse" asChild>
              <AppLink href={a.href}>{a.label}</AppLink>
            </ButtonInline>
          ) : (
            <ButtonInline variant="link-reverse" onClick={a.onClick}>
              {a.label}
            </ButtonInline>
          )}
        </span>
      ))}
      {menu.length > 0 ? (
        <span className="agent-detail__section-menu">
          <OverflowMenu label="More" items={menu} variant="invisible" />
        </span>
      ) : null}
    </div>
  )
}

export function LedgerRow({
  label,
  children,
  text = false,
}: {
  label: string
  children: ReactNode
  text?: boolean
}) {
  const id = useId()
  return (
    <div className="agent-reach__row">
      <dt className="agent-reach__label" id={id}>
        {label}
      </dt>
      <dd className={text ? 'agent-reach__text' : 'agent-reach__chips'} aria-labelledby={id}>
        {children}
      </dd>
    </div>
  )
}

export function Ledger({ children }: { children: ReactNode }) {
  return <dl className="agent-reach__list">{children}</dl>
}

export function scheduleOutcome(schedule: ScheduleRow): {
  main: ReactNode
  tone: StatusTone
  detail?: string
} {
  const last = schedule.last_run
  if (!last) return { main: STATUS_WORDS.scheduled, tone: 'scheduled' }
  if (last.status === 'running' || last.status === 'queued') {
    const stuck = isStuck(schedule)
    return {
      main: <b>{stuck ? STATUS_WORDS.stuck : STATUS_WORDS.running}</b>,
      tone: stuck ? 'stuck' : 'running',
      detail: last.started_at ? elapsed(last.started_at) : undefined,
    }
  }
  return {
    main: <b>{runLabel(last.status, null, last.end_reason)}</b>,
    tone: runStatus(last.status, null, last.end_reason).tone,
    detail: last.started_at ? relativeAgo(last.started_at) : undefined,
  }
}

export function scheduleBase(s: ScheduleRow) {
  const outcome = scheduleOutcome(s)
  return {
    id: s.id,
    tone: scheduleHealth(s).tone,
    title: s.name,
    context: cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone),
    contextHint: s.schedule,
    outcome: outcome.main,
    outcomeTone: outcome.tone,
    outcomeDetail: outcome.detail,
    when: !s.enabled
      ? 'Paused'
      : whenShort(s.next_run_at, undefined, isLive(s.last_run?.status)) || undefined,
  }
}

export function sortSchedules(schedules: readonly ScheduleRow[]): ScheduleRow[] {
  return [...schedules].sort((x, y) =>
    x.enabled === y.enabled
      ? (x.next_run_at ?? '￿').localeCompare(y.next_run_at ?? '￿')
      : x.enabled
        ? -1
        : 1,
  )
}

export function groupRuns(list: readonly AgentRun[]): AgentRun[][] {
  const groups: AgentRun[][] = []
  for (const r of list) {
    const last = groups[groups.length - 1]
    const same =
      last &&
      isFailed(last[0]!.status) &&
      isFailed(r.status) &&
      last[0]!.error_message === r.error_message
    if (same) last.push(r)
    else groups.push([r])
  }
  return groups
}

export function RecentRunsList({
  runs,
  hasMore,
  total,
  mineOnly = false,
  label,
  titleOf,
  scheduleNameOf,
  onOpen,
  onAll,
}: {
  runs: AgentRun[]
  hasMore: boolean
  total?: number
  mineOnly?: boolean
  label?: string
  titleOf?: (run: AgentRun) => string | undefined
  scheduleNameOf?: (run: AgentRun) => string | undefined
  onOpen: (run: AgentRun, siblings: AgentRun[], total?: number) => void
  onAll: () => void
}) {
  const groups = groupRuns(runs)
  const shown = groups.slice(0, SHOWN_RUNS)
  const more = groups.length > SHOWN_RUNS || hasMore || (!mineOnly && (total ?? 0) > runs.length)
  return (
    <>
      <ActivityList
        search={{ bounded: 'At most three run groups; History opens every run in the run drawer.' }}
        label={label ?? (mineOnly ? 'Your runs' : 'Latest runs')}
        layout="compact"
        items={shown.map((g) => {
          const row = runRow(
            g[0]!,
            scheduleNameOf?.(g[0]!),
            () => onOpen(g[0]!, runs, hasMore && !mineOnly ? total : runs.length),
            titleOf?.(g[0]!),
          )
          if (g.length === 1) return row
          return {
            ...row,
            title: `Failed ${g.length}×`,
            detail:
              [sinceDate(g[g.length - 1]!.started_at), row.detail].filter(Boolean).join(' · ') ||
              undefined,
          } satisfies ActivityItem
        })}
      />
      {more ? (
        <div className="agent-detail__more">
          <ButtonInline variant="link-reverse" onClick={onAll}>
            {total && !mineOnly ? `All ${total} runs →` : 'All runs →'}
          </ButtonInline>
        </div>
      ) : null}
    </>
  )
}

export function RecentRuns({
  client,
  slug,
  filter,
  total,
  mineOnly = false,
  titleOf,
  onOpen,
  onAll,
}: {
  client: AgentsListApi
  slug: string
  filter: { triggerRef?: string; triggerKind?: string; mine?: boolean }
  total?: number
  mineOnly?: boolean
  titleOf?: (run: AgentRun) => string
  onOpen: (run: AgentRun, siblings: AgentRun[], total?: number) => void
  onAll: () => void
}) {
  const runs = useQuery({
    queryKey: [
      'agent-runs',
      slug,
      'recent',
      filter.mine ? 'mine' : (filter.triggerRef ?? filter.triggerKind ?? 'all'),
    ],
    queryFn: () => client.runs(slug, undefined, { ...filter, limit: RECENT }),
    retry: false,
    refetchInterval: (q) => (running(q.state.data) ? 5000 : false),
  })
  if (runs.isPending) return <StateView state="loading" message="Loading its runs…" />
  if (runs.isError) return <Muted>Its runs could not be loaded.</Muted>
  if (runs.data.data.length === 0) return <Muted>No runs yet.</Muted>
  return (
    <RecentRunsList
      runs={runs.data.data}
      hasMore={runs.data.has_more}
      total={total}
      mineOnly={mineOnly}
      titleOf={titleOf}
      onOpen={onOpen}
      onAll={onAll}
    />
  )
}
