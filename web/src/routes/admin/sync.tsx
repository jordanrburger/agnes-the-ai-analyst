import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import { ToastStack } from '../../components/Toaster'
import { IndexPage, SectionTabs } from '../../patterns'
import { SYNC_COLUMNS, matchesFilter, syncRowActions } from '../../features/sync/columns'
import { SyncNotice } from '../../features/sync/SyncNotice'
import { useSyncPage } from '../../features/sync/useSyncPage'

const SUBTITLE_PREFIX = 'Extraction status for every registered table, and the manual trigger. '

export const Route = createFileRoute('/admin/sync')({
  component: AdminSyncRoute,
})

function AdminSyncRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const [filter, setFilter] = useState('')
  const {
    rows,
    isPending,
    isError,
    error,
    lastRefresh,
    badge,
    runSummaryJob,
    jobError,
    triggering,
    downloadingIds,
    trigger,
    toasts,
  } = useSyncPage(api)

  const allRows = rows ?? []
  const filterActive = filter.trim() !== ''
  const filteredCount = filterActive
    ? allRows.filter((row) => matchesFilter(row, filter)).length
    : allRows.length

  return (
    <IndexPage
      header={{
        title: 'Data',
        subtitle: (
          <>
            {SUBTITLE_PREFIX}
            Registration lives at <a href="/admin/tables">Tables</a>.
          </>
        ),
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/sync')} />}
      notice={
        <SyncNotice
          rows={allRows}
          filteredCount={filteredCount}
          filterActive={filterActive}
          badge={badge}
          lastRefresh={lastRefresh}
          runSummaryJob={runSummaryJob}
          jobError={jobError}
        />
      }
      query={{ data: rows, isPending, isError, error }}
      search={{
        label: 'Filter tables',
        placeholder: 'Filter tables…',
        value: filter,
        onChange: setFilter,
        matches: matchesFilter,
      }}
      primaryAction={{
        label: triggering ? 'Triggering…' : 'Trigger sync',
        onClick: () => {
          if (!triggering) void trigger()
        },
      }}
      body={{
        columns: SYNC_COLUMNS,
        rowKey: (row) => row.id,
        rowActions: (row) =>
          syncRowActions(row, (id) => void trigger([id]), downloadingIds.includes(row.id)),
        pinnedActions: true,
        messages: {
          loading: 'Loading…',
          empty: 'No tables registered.',
          nothingFound: 'No matches.',
          failed: error instanceof Error ? 'Failed to load tables: ' + error.message : undefined,
        },
      }}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
