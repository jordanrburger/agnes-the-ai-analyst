import { FactList, Note } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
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
      <SectionCard id="sync-status" title="Sync status">
        <FactList
          layout="grid"
          facts={[
            {
              label: 'Showing',
              value: (
                <span role="status" aria-live="polite">
                  {countText}
                </span>
              ),
            },
            { label: 'Updated', value: lastRefresh ? lastRefresh.toLocaleTimeString() : '—' },
            {
              label: 'State',
              value: badge === 'running' ? 'Syncing…' : 'Idle',
              tone: badge === 'running' ? 'warn' : undefined,
            },
            { label: 'Total tables', value: summary.total },
            { label: 'Synced', value: summary.synced },
            {
              label: 'Never synced',
              value: summary.never,
              tone: summary.never > 0 ? 'warn' : undefined,
            },
            {
              label: 'Errors',
              value: summary.errors,
              tone: summary.errors > 0 ? 'warn' : undefined,
            },
          ]}
        />
        {summary.zeroExplain && <p>{summary.zeroExplain}</p>}
      </SectionCard>
    </>
  )
}
