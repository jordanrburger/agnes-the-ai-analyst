import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../bootstrap'
import { IndexPage, IndexSection, SectionTabs } from '../../patterns'
import { SYNC_COLUMNS, searchText, syncRowActions } from '../../features/sync/columns'
import { CancelSyncAction } from '../../features/sync/CancelSyncAction'
import { SyncNotice } from '../../features/sync/SyncNotice'
import { TriggerSyncButton } from '../../features/sync/TriggerSyncButton'
import { useSyncPage } from '../../features/sync/useSyncPage'
import { useUrlSearchTerm } from '../../patterns/listState'

const SUBTITLE_PREFIX = 'Extraction status for every registered table, and the manual trigger. '

export const Route = createFileRoute('/admin/sync')({
  component: AdminSyncRoute,
})

function AdminSyncRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { term: filter, setTerm: setFilter } = useUrlSearchTerm()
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
    cancelEnabled,
    liveJob,
    cancelling,
    cancel,
  } = useSyncPage(api)

  return (
    <IndexPage
      header={{
        title: 'Data',
        subtitle: (
          <>
            {SUBTITLE_PREFIX}
            Registration lives at <AppLink href="/admin/tables">Tables</AppLink>.
          </>
        ),
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/sync')} />}
      notice={
        <SyncNotice
          rows={rows ?? []}
          badge={badge}
          lastRefresh={lastRefresh}
          runSummaryJob={runSummaryJob}
          jobError={jobError}
        />
      }
      sections={
        <IndexSection
          title="Tables"
          actions={
            <>
              {cancelEnabled && liveJob && (
                <CancelSyncAction job={liveJob} cancelling={cancelling} onCancel={cancel} />
              )}
              <TriggerSyncButton
                triggering={triggering}
                onTrigger={() => {
                  if (!triggering) void trigger()
                }}
              />
            </>
          }
          query={{ data: rows, isPending, isError, error }}
          toolbarLabel="Search tables"
          search={{
            label: 'Filter tables',
            placeholder: 'Filter tables…',
            value: filter,
            onChange: setFilter,
            searchText,
          }}
          count={{ noun: 'table' }}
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
              failed:
                error instanceof Error ? 'Failed to load tables: ' + error.message : undefined,
            },
          }}
        />
      }
    />
  )
}
