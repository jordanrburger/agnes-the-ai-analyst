import {
  AppLink,
  runStatus,
  StatusMark,
  Timestamp,
  type Column,
  type QueryLike,
  type ViewTab,
} from '../../patterns'
import { jobLabel, label, purposeLabel, SIGNAL_LABELS, STATUS_LABELS } from './format'
import { proposalPath } from './paths'
import type {
  CaptureHealth,
  CostRow,
  JudgementRow,
  LevelImpact,
  Stage,
  UnbackedProposal,
} from './types'
import { pluralize } from '../../patterns/pluralize'
import { FINISHED_WORD, type StatusTone } from '../../patterns/statusWords'
import { rateCounts, rateText } from '../admin-session-analysis/format'
import { formatUsd } from '../../patterns/numberFormat'

export const WINDOWS = [7, 14, 30] as const

export function windowSearch(raw: Record<string, unknown>): { days?: number } {
  const days = Number(raw.days)
  return WINDOWS.some((w) => w === days) ? { days } : {}
}

export function windowTabs(
  path: string,
  fallback: number,
  keep: Record<string, string | undefined> = {},
): ViewTab[] {
  return WINDOWS.map((days) => {
    const params = new URLSearchParams()
    if (days !== fallback) params.set('days', String(days))
    for (const [key, value] of Object.entries(keep)) if (value) params.set(key, value)
    const query = params.toString()
    return { id: String(days), label: `${days} days`, href: query ? `${path}?${query}` : path }
  })
}

export function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`
}

export function money(value: number): string {
  return formatUsd(value)
}

export function slice<T, R>(query: QueryLike<T>, pick: (data: T) => R[]): QueryLike<R[]> {
  return {
    data: query.data === undefined ? undefined : pick(query.data),
    isPending: query.isPending,
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
  }
}

export interface Count {
  name: string
  count: number
}

export function counts(record: Record<string, number>): Count[] {
  return Object.entries(record)
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
}

const FINISHED_JOB_STATUS = 'done'

export function jobStatus(status: string): { tone: StatusTone; label: string } {
  if (status === FINISHED_JOB_STATUS) return { tone: 'ready', label: FINISHED_WORD }
  return runStatus(status, null)
}

function firstLine(text: string | null | undefined): string {
  return (text ?? '').split('\n')[0] ?? ''
}

function lastRunFailed(row: Stage): boolean {
  const status = row.recent[0]?.status
  return status !== undefined && status !== null && jobStatus(status).tone === 'failed'
}

export const STAGE_COLUMNS: Column<Stage>[] = [
  { id: 'kind', header: 'Job', cell: (row) => jobLabel(row.kind) },
  {
    id: 'last',
    header: 'Last run',
    cell: (row) => <Timestamp value={row.recent[0]?.created_at} empty="No run in this window" />,
  },
  {
    id: 'status',
    header: 'Status',
    cell: (row) => {
      const status = row.recent[0]?.status
      if (!status) return null
      const { tone, label: word } = jobStatus(status)
      return <StatusMark tone={tone} label={word} quiet />
    },
  },
  { id: 'queued', header: 'Queued now', cell: (row) => row.counts.queued ?? 0 },
  { id: 'running', header: 'Running now', cell: (row) => row.counts.running ?? 0 },
  {
    id: 'error',
    header: 'Last error',
    cell: (row) => (lastRunFailed(row) ? firstLine(row.recent[0]?.error) : ''),
  },
]

export const COST_COLUMNS: Column<CostRow>[] = [
  { id: 'purpose', header: 'Work', cell: (row) => purposeLabel(row.purpose) },
  { id: 'calls', header: 'Calls', cell: (row) => row.calls },
  { id: 'cost', header: 'Cost', cell: (row) => money(row.cost_usd) },
]

export function totalCost(rows: CostRow[]): string {
  return money(rows.reduce((sum, row) => sum + row.cost_usd, 0))
}

const SHARE_PERCENT_FROM = 5

export function countedShare(part: number, whole: number, verb: string, empty: string): string {
  if (!whole) return empty
  const counted = `${part} of ${whole} ${verb}`
  return whole >= SHARE_PERCENT_FROM ? `${percent(part / whole)} (${counted})` : counted
}

export function signalCounts(record: Record<string, number>): Count[] {
  return counts(record).map((row) => ({ ...row, name: label(SIGNAL_LABELS, row.name) || row.name }))
}

function conversations(n: number): string {
  return pluralize(n, 'conversation')
}

export function captureCounts(captures: CaptureHealth): Count[] {
  return [
    { name: 'found in conversations', count: captures.refs },
    { name: 'stored as memory signals', count: captures.stored },
    { name: 'stored as open knowledge questions', count: captures.questions },
    ...counts(captures.dropped).map((row) => ({ name: `dropped: ${row.name}`, count: row.count })),
    {
      name: `waiting for a retry (${conversations(captures.pending_conversations)})`,
      count: captures.pending,
    },
    {
      name: `abandoned after failures (${conversations(captures.abandoned_conversations)})`,
      count: captures.abandoned,
    },
    { name: 'captured before outcomes were recorded', count: captures.untracked },
  ]
}

export const UNBACKED_COLUMNS: Column<UnbackedProposal>[] = [
  {
    id: 'subject',
    header: 'Proposal',
    cell: (row) => <AppLink href={proposalPath(row.id)}>{row.subject}</AppLink>,
  },
  { id: 'status', header: 'Status', cell: (row) => label(STATUS_LABELS, row.status) },
]

export const COUNT_COLUMNS: Column<Count>[] = [
  { id: 'name', header: 'Kind', cell: (row) => row.name },
  { id: 'count', header: 'Count', cell: (row) => row.count },
]

function decidedCount(row: JudgementRow): number {
  return row.approved_as_is + row.approved_edited + row.rejected
}

export const JUDGEMENT_COLUMNS: Column<JudgementRow>[] = [
  {
    id: 'kind',
    header: 'Signal kind',
    cell: (row) => label(SIGNAL_LABELS, row.signal_kind) || row.signal_kind,
  },
  { id: 'as-is', header: 'Approved as is', cell: (row) => row.approved_as_is },
  { id: 'edited', header: 'Approved with edits', cell: (row) => row.approved_edited },
  { id: 'rejected', header: 'Rejected', cell: (row) => row.rejected },
  { id: 'open', header: 'Open', cell: (row) => row.open },
  {
    id: 'share',
    header: 'Approved, of decided',
    cell: (row) =>
      countedShare(
        row.approved_as_is + row.approved_edited,
        decidedCount(row),
        'approved',
        'None decided',
      ),
  },
]

function reviewerApproved(row: JudgementRow): number {
  return row.approved_as_is - row.approved_auto + row.approved_edited
}

function reviewerDecided(row: JudgementRow): number {
  return decidedCount(row) - row.approved_auto - row.rejected_auto
}

export const REVIEWER_JUDGEMENT_COLUMNS: Column<JudgementRow>[] = [
  JUDGEMENT_COLUMNS[0]!,
  {
    id: 'as-is',
    header: 'Approved as is by a reviewer',
    cell: (row) => row.approved_as_is - row.approved_auto,
  },
  { id: 'edited', header: 'Approved with edits', cell: (row) => row.approved_edited },
  {
    id: 'rejected',
    header: 'Rejected by a reviewer',
    cell: (row) => row.rejected - row.rejected_auto,
  },
  {
    id: 'auto-approved',
    header: 'Approved automatically',
    headTitle: 'Applied by the approval policy, with no reviewer',
    cell: (row) => row.approved_auto,
  },
  {
    id: 'auto-closed',
    header: 'Closed automatically',
    headTitle: 'Closed with no reviewer: already known, or their evidence withdrawn',
    cell: (row) => row.rejected_auto,
  },
  { id: 'open', header: 'Open', cell: (row) => row.open },
  {
    id: 'share',
    header: 'Approved, of reviewer decisions',
    cell: (row) =>
      countedShare(reviewerApproved(row), reviewerDecided(row), 'approved', 'No reviewer decision'),
  },
]

function rate(succeeded: number, total: number): string {
  return total ? percent(succeeded / total) : '—'
}

export const NODE_COLUMNS: Column<LevelImpact>[] = [
  { id: 'node', header: 'Name', cell: (row) => row.name ?? 'Not named yet' },
  { id: 'with', header: 'With an item', cell: (row) => row.attributed },
  {
    id: 'with-rate',
    header: 'Success with',
    cell: (row) => rate(row.attributed_succeeded, row.attributed),
  },
  { id: 'without', header: 'Without one', cell: (row) => row.unattributed },
  {
    id: 'without-rate',
    header: 'Success without',
    cell: (row) => rate(row.unattributed_succeeded, row.unattributed),
  },
]

function comparedRate(row: LevelImpact, succeeded: number, total: number): string {
  if (!total) return '—'
  return row.comparable ? rateText(succeeded, total) : rateCounts(succeeded, total)
}

export const COMPARED_NODE_COLUMNS: Column<LevelImpact>[] = [
  {
    id: 'node',
    header: 'Name',
    cell: (row) => (
      <>
        {row.name ?? 'Not named yet'}
        {row.worse_with_items ? (
          <>
            {' '}
            <StatusMark tone="needs-you" label="Did worse with an item" compact />
          </>
        ) : null}
      </>
    ),
  },
  {
    id: 'with',
    header: 'Succeeded with an item',
    cell: (row) => comparedRate(row, row.attributed_succeeded, row.attributed),
  },
  {
    id: 'without',
    header: 'Succeeded without one',
    cell: (row) => comparedRate(row, row.unattributed_succeeded, row.unattributed),
  },
]
