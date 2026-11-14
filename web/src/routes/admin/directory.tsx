import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import {
  FactList,
  IndexPage,
  IndexSection,
  Note,
  SectionTabs,
  StateView,
  Timestamp,
  byUrgency,
  type NoteItem,
} from '../../patterns'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'
import {
  adminDirectoryApi,
  correctionsKey,
  nextCorrectionsCursor,
  orphansKey,
  sourcesKey,
} from '../../features/admin-directory/api'
import { CorrectionsPanel } from '../../features/admin-directory/CorrectionsPanel'
import { DirectorySettings } from '../../features/admin-directory/DirectorySettings'
import { ImportHistoryPanel } from '../../features/admin-directory/ImportHistoryPanel'
import { ImportWizard } from '../../features/admin-directory/ImportWizard'
import type { RevertTarget } from '../../features/admin-directory/revertTarget'
import {
  REMOVED_META,
  removedColumns,
  removedRows,
  type RemovedRow,
} from '../../features/admin-directory/removedSources'
import { RemoveSourceDialog } from '../../features/admin-directory/RemoveSourceDialog'
import {
  directorySourceRows,
  sourceColumns,
  sourcesMeta,
  type SourceRow,
} from '../../features/admin-directory/sources'
import { directorySyncNoticeItems, useSyncNow } from '../../features/admin-directory/SyncStatus'
import { useDirectorySync } from '../../features/admin-directory/syncApi'
import { TransferDialog } from '../../features/admin-directory/TransferDialog'
import { personName, type CorrectionOut, type OrphanAgent } from '../../features/people/model'

const SUBTITLE =
  'Where Agnes learns who sits where. Admin edits always win and an import supplies a person. Nothing here grants access.'

const DOCS_HREF = '/documentation/admin-directory'

function correctionNames(items: readonly CorrectionOut[]): string {
  const names = [
    ...new Set(items.filter((item) => item.state === 'open').map((item) => personName(item.about))),
  ]
  if (names.length === 0) return 'People reported a wrong name, manager, unit or title.'
  const shown = names.slice(0, 3).join(', ')
  return names.length > 3 ? `${shown} and ${pluralize(names.length - 3, 'other')}` : shown
}

function orphanDetail(rows: readonly OrphanAgent[]) {
  return (
    <>
      Each still runs under the authority of its former owner until it is transferred.
      <FactList
        wrapLabels
        label="Agents without an active owner"
        facts={rows.map((row) => ({
          key: row.agent.id,
          label: row.agent.name,
          value: (
            <>
              {`${personName(row.owner)}’s, deactivated `}
              <Timestamp value={row.owner_deactivated_at} />
            </>
          ),
        }))}
      />
    </>
  )
}

export const Route = createFileRoute('/admin/directory')({
  component: AdminDirectoryRoute,
})

function AdminDirectoryRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminDirectoryApi(api), [api])
  const { term, setTerm } = useUrlSearchTerm()
  const { term: removedTerm, setTerm: setRemovedTerm } = useUrlSearchTerm('removed')
  const [reviewing, setReviewing] = useState(false)
  const [transferring, setTransferring] = useState(false)
  const [importing, setImporting] = useState(false)
  const [removing, setRemoving] = useState<SourceRow | null>(null)
  const [historyOf, setHistoryOf] = useState<string | null>(null)
  const [revertOf, setRevertOf] = useState<RevertTarget | null>(null)

  const sourceList = useQuery({ queryKey: sourcesKey, queryFn: client.sources })
  const sources = useMemo(() => ({ ...sourceList, data: sourceList.data?.sources }), [sourceList])
  const removed = useMemo(
    () => ({ ...sourceList, data: sourceList.data?.removed ?? [] }),
    [sourceList],
  )
  const removedList = useMemo(() => ({ ...removed, data: removedRows(removed.data) }), [removed])
  const peopleOn = bootstrap.flags?.guards.people === true
  const corrections = useInfiniteQuery({
    queryKey: correctionsKey,
    queryFn: ({ pageParam }) => client.corrections(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: nextCorrectionsCursor,
    enabled: peopleOn,
  })
  const orphans = useQuery({ queryKey: orphansKey, queryFn: client.orphans, enabled: peopleOn })
  const directorySync = useDirectorySync(false)
  const { available: canSync, sync } = useSyncNow(directorySync.data)
  const rows = useMemo(
    () =>
      sources.data ? directorySourceRows(sources.data, directorySync.data, peopleOn) : undefined,
    [sources.data, directorySync.data, peopleOn],
  )
  const sourceRows = { ...sources, data: rows }

  const openReports = corrections.data?.pages[0]?.open_count ?? 0
  const correctionItems = corrections.data?.pages.flatMap((page) => page.data) ?? []
  const orphanRows = orphans.data?.data ?? []
  const items: NoteItem[] = []
  if (openReports > 0)
    items.push({
      id: 'adm-dir-corrections',
      tone: 'warn',
      title: pluralize(openReports, 'correction report'),
      detail: correctionNames(correctionItems),
      action: { label: 'Review', onClick: () => setReviewing(true) },
    })
  if (corrections.isError)
    items.push({
      id: 'adm-dir-corrections-failed',
      tone: 'danger',
      title: 'The correction reports did not load',
      action: { label: 'Try again', onClick: () => void corrections.refetch() },
    })
  if (orphanRows.length > 0)
    items.push({
      id: 'adm-dir-orphans',
      tone: 'warn',
      title: `${pluralize(orphanRows.length, 'agent')} ${pluralWord(orphanRows.length, 'has', 'have')} no active accountable person`,
      detail: orphanDetail(orphanRows),
      action: { label: 'Transfer', onClick: () => setTransferring(true) },
    })
  if (orphans.isError)
    items.push({
      id: 'adm-dir-orphans-failed',
      tone: 'danger',
      title: 'The agents without an active owner did not load',
      action: { label: 'Try again', onClick: () => void orphans.refetch() },
    })
  items.push(...directorySyncNoticeItems(directorySync.data))
  if (directorySync.isError)
    items.push({
      id: 'adm-dir-sync-failed',
      tone: 'danger',
      title: 'The directory sync status did not load',
      detail: 'Identity provider rows and Sync now are missing until it loads.',
      action: { label: 'Try again', onClick: () => void directorySync.refetch() },
    })

  return (
    <IndexPage
      header={{
        eyebrow: 'Access',
        title: 'Directory',
        subtitle: SUBTITLE,
        menu: [{ label: 'How the directory works', href: DOCS_HREF }],
      }}
      secondaryAction={{ label: 'Import a file', onClick: () => setImporting(true) }}
      primaryAction={
        canSync
          ? {
              label: sync.isPending ? 'Syncing…' : 'Sync now',
              onClick: () => {
                if (!sync.isPending) sync.mutate()
              },
            }
          : undefined
      }
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/directory')} />}
      notice={items.length > 0 ? <Note items={byUrgency(items)} /> : null}
      aside={{
        open: reviewing,
        label: 'Correction reports',
        title: 'Correction reports',
        subtitle: 'Apply writes the proposal as an admin edit; Decline closes the report.',
        onClose: () => setReviewing(false),
        content: <CorrectionsPanel client={client} query={corrections} />,
      }}
      sections={
        <>
          <IndexSection
            anchorId="sources"
            title="Sources"
            meta={sourcesMeta(peopleOn)}
            query={sourceRows}
            toolbarLabel="Search sources"
            search={{
              label: 'Search sources',
              placeholder: 'Search sources…',
              value: term,
              onChange: setTerm,
              searchText: (row) => [row.name, row.what],
            }}
            count={{ noun: 'source' }}
            empty={
              <StateView
                state="empty"
                size="page"
                title="No directory imported yet"
                message={
                  <>
                    Import one from your HR system or workspace with{' '}
                    <code>agnes admin directory import</code>; it shows here with how many of its
                    people have an account.
                  </>
                }
              />
            }
            nothingFound="No sources match this search."
            body={{
              columns: sourceColumns(),
              rowKey: (row) => row.key,
              rowActions: {
                label: (row: SourceRow) => `Actions for ${row.name}`,
                menu: (row: SourceRow) => [
                  ...(row.history
                    ? [{ label: 'History', onSelect: () => setHistoryOf(row.key) }]
                    : []),
                  ...(row.removable
                    ? [
                        {
                          label: 'Remove source',
                          danger: true,
                          onSelect: () => setRemoving(row),
                        },
                      ]
                    : []),
                ],
              },
              messages: {
                loading: 'Loading sources…',
                empty: '',
                failed: 'The directory sources did not load. Reload the page to try again.',
              },
            }}
          />
          {removed.data.length > 0 && (
            <IndexSection
              anchorId="removed-sources"
              title="Removed sources"
              meta={REMOVED_META}
              query={removedList}
              toolbarLabel="Search removed sources"
              search={{
                label: 'Search removed sources',
                placeholder: 'Search removed sources…',
                value: removedTerm,
                onChange: setRemovedTerm,
                searchText: (row: RemovedRow) => [row.name],
              }}
              count={{ noun: 'removed source' }}
              nothingFound="No removed sources match this search."
              body={{
                columns: removedColumns(),
                rowKey: (row: RemovedRow) => row.key,
                rowActions: {
                  label: (row: RemovedRow) => `Actions for ${row.name}`,
                  menu: (row: RemovedRow) => [
                    { label: 'History', onSelect: () => setHistoryOf(row.key) },
                  ],
                },
                messages: {
                  loading: 'Loading removed sources…',
                  empty: '',
                  failed: 'The removed sources did not load. Reload the page to try again.',
                },
              }}
            />
          )}
          <DirectorySettings api={api} />
        </>
      }
    >
      <ImportWizard
        key={revertOf ? `revert-${revertOf.importId}` : 'import'}
        open={importing || revertOf !== null}
        onOpenChange={(open) => {
          setImporting(open)
          if (!open) setRevertOf(null)
        }}
        revert={revertOf}
        onRevert={(target) => {
          setImporting(false)
          setRevertOf(target)
        }}
      />
      {historyOf && (
        <ImportHistoryPanel
          source={historyOf}
          onClose={() => setHistoryOf(null)}
          onRevert={(target) => {
            setHistoryOf(null)
            setRevertOf(target)
          }}
        />
      )}
      {removing && (
        <RemoveSourceDialog
          source={removing.key}
          people={removing.people ?? 0}
          onClose={() => setRemoving(null)}
        />
      )}
      {transferring && (
        <TransferDialog
          client={client}
          open
          rows={orphanRows}
          onClose={() => setTransferring(false)}
        />
      )}
    </IndexPage>
  )
}
