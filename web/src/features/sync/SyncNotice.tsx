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
  const summaryContent = runSummaryJob ? runSummaryContent(runSummaryJob) : null
  return (
    <>
      <div className="sync-meta-row">
        <span className="sync-count" role="status" aria-live="polite">
          {countText}
        </span>
        <span className="sync-fresh">
          {lastRefresh ? 'Updated ' + lastRefresh.toLocaleTimeString() : ''}
        </span>
        <span className={`sync-status-badge ${badge}`}>
          <span className="dot" />
          <span>{badge === 'running' ? 'Syncing…' : 'Idle'}</span>
        </span>
      </div>
      {jobError && (
        <div className="apg-strip apg-strip--warn apg-strip--block" role="alert">
          {jobError}
        </div>
      )}
      {summaryContent && (
        <div className="run-summary" role="status" aria-live="polite">
          {summaryContent}
        </div>
      )}
      <div className="sync-summary">
        <div className="summary-card">
          <div className="label">Total tables</div>
          <div className="value">{summary.total}</div>
        </div>
        <div className="summary-card">
          <div className="label">Synced</div>
          <div className="value">{summary.synced}</div>
        </div>
        <div className="summary-card">
          <div className="label">Never synced</div>
          <div className={'value' + (summary.never > 0 ? ' warn' : '')}>{summary.never}</div>
        </div>
        <div className="summary-card">
          <div className="label">Errors</div>
          <div className={'value' + (summary.errors > 0 ? ' error' : '')}>{summary.errors}</div>
        </div>
      </div>
      {summary.zeroExplain && <div className="zero-explain">{summary.zeroExplain}</div>}
    </>
  )
}
