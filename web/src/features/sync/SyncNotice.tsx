import { Badge, Card, StatusDot } from '@keboola/design'
import type { ReactNode } from 'react'
import { Note } from '../../patterns'
import { computeSummary } from './summary'
import { runSummaryContent } from './runSummary'
import type { SyncBadgeState } from './useSyncPage'
import type { JobRecord, TableRegistryRow } from './types'

export interface SyncNoticeProps {
  rows: TableRegistryRow[]
  filteredCount: number
  filterActive: boolean
  badge: SyncBadgeState
  lastRefresh: Date | null
  runSummaryJob: JobRecord | null
  jobError: string | null
}

export function SyncNotice({
  rows,
  filteredCount,
  filterActive,
  badge,
  lastRefresh,
  runSummaryJob,
  jobError,
}: SyncNoticeProps) {
  const summary = computeSummary(rows)
  const noun = ' table' + (rows.length === 1 ? '' : 's')
  const countText = filterActive
    ? `${filteredCount} of ${rows.length}${noun}`
    : `${rows.length}${noun}`
  const running = badge === 'running'
  const summaryContent = runSummaryJob ? runSummaryContent(runSummaryJob) : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {jobError && (
        <div role="alert">
          <Note tone="warn">{jobError}</Note>
        </div>
      )}
      {summaryContent && (
        <div role="status" aria-live="polite">
          <Note tone="neutral">{summaryContent}</Note>
        </div>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
        <span role="status" aria-live="polite">
          {countText}
        </span>
        <span aria-hidden="true">·</span>
        <span>Updated {lastRefresh ? lastRefresh.toLocaleTimeString() : '—'}</span>
        <Badge variant="pill" color={running ? 'amber-inverse' : 'green-inverse'}>
          <StatusDot status={running ? 'warning' : 'success'} /> {running ? 'Syncing…' : 'Idle'}
        </Badge>
      </div>
      <dl className="tw:m-0 tw:flex tw:flex-wrap tw:gap-3">
        <SummaryCard label="Total tables" value={summary.total} />
        <SummaryCard label="Synced" value={summary.synced} />
        <SummaryCard
          label="Never synced"
          value={summary.never}
          tone={summary.never > 0 ? 'warn' : undefined}
        />
        <SummaryCard
          label="Errors"
          value={summary.errors}
          tone={summary.errors > 0 ? 'error' : undefined}
        />
      </dl>
      {summary.zeroExplain && (
        <p className="tw:text-sm tw:text-muted-foreground">{summary.zeroExplain}</p>
      )}
    </div>
  )
}

const TONE_CLASS = {
  warn: 'tw:text-warning',
  error: 'tw:text-destructive',
} as const

function SummaryCard({
  label,
  value,
  tone,
}: {
  label: string
  value: ReactNode
  tone?: keyof typeof TONE_CLASS
}) {
  return (
    <Card bordered className="tw:flex-1 tw:min-w-40">
      <dt className="tw:mb-1 tw:text-xs tw:font-semibold tw:uppercase tw:tracking-wide tw:text-muted-foreground">
        {label}
      </dt>
      <dd className={`tw:m-0 tw:text-2xl tw:font-semibold ${tone ? TONE_CLASS[tone] : ''}`}>
        {value}
      </dd>
    </Card>
  )
}
