import { useInfiniteQuery, useQueries, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import {
  FactList,
  IndexPage,
  Note,
  SectionTabs,
  Timestamp,
  UrlTabs,
  byUrgency,
  type NoteItem,
} from '../../patterns'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import {
  adminDirectoryApi,
  correctionsKey,
  nextCorrectionsCursor,
  orphansKey,
  sourcesKey,
} from '../../features/admin-directory/api'
import { AddScimSourcePanel } from '../../features/admin-directory/AddScimSourcePanel'
import { CorrectionsPanel } from '../../features/admin-directory/CorrectionsPanel'
import { ScimSourcePanel } from '../../features/admin-directory/ScimSourcePanel'
import {
  isScimKind,
  scimApi,
  scimSourceKey,
  type ScimSourceConfig,
} from '../../features/admin-directory/scimSources'
import { useUrlParam } from '../../features/admin-directory/useUrlParam'
import { ImportHistoryPanel } from '../../features/admin-directory/ImportHistoryPanel'
import { ImportWizard } from '../../features/admin-directory/ImportWizard'
import type { RevertTarget } from '../../features/admin-directory/revertTarget'
import { removedRows } from '../../features/admin-directory/removedSources'
import { RemoveSourceDialog } from '../../features/admin-directory/RemoveSourceDialog'
import {
  CorrectionReports,
  DepartedSection,
  DifferencesSection,
  OnlyInProviderSection,
  PersonLookupSection,
  ProviderNoticesSection,
  UnmatchedSection,
} from '../../features/admin-directory/ReviewTab'
import { useSettingValues } from '../../features/admin-directory/DirectorySettings'
import { SourcesTab } from '../../features/admin-directory/SourcesTab'
import { SyncTab } from '../../features/admin-directory/SyncTab'
import { directorySourceRows, type SourceRow } from '../../features/admin-directory/sources'
import { directorySyncNoticeItems, useSyncNow } from '../../features/admin-directory/SyncStatus'
import { useDirectorySync } from '../../features/admin-directory/syncApi'
import { TransferDialog } from '../../features/admin-directory/TransferDialog'
import { personName, type CorrectionOut, type OrphanAgent } from '../../features/people/model'
import { useBrand } from '../../brand'

const subtitle = (brand: string) =>
  `Where ${brand} learns who sits where. Nothing here grants access.`

const DOCS_HREF = '/documentation/admin-directory'

const REVIEW_HREF = '/admin/directory?tab=review'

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
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminDirectoryApi(api), [api])
  const [transferring, setTransferring] = useState(false)
  const [importing, setImporting] = useState(false)
  const [removing, setRemoving] = useState<SourceRow | null>(null)
  const [historyOf, setHistoryOf] = useState<string | null>(null)
  const [revertOf, setRevertOf] = useState<RevertTarget | null>(null)
  const [adding, setAdding] = useState(false)
  const [openedSource, setOpenedSource] = useUrlParam('source')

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
  const directorySync = useDirectorySync(true)
  const syncStatus = directorySync.data?.status ?? null
  const syncState = directorySync.data ?? null
  const settings = useSettingValues(api)
  const graceSetting = settings.data?.get('directory.sync.departure_grace_days')
  const graceDays = typeof graceSetting === 'number' ? graceSetting : null
  const { available: canSync, sync } = useSyncNow(syncStatus)
  const scimNames = useMemo(
    () =>
      (sourceList.data?.sources ?? [])
        .filter((source) => isScimKind(source.kind))
        .map((s) => s.source),
    [sourceList.data],
  )
  const scimQueries = useQueries({
    queries: scimNames.map((name) => ({
      queryKey: scimSourceKey(name),
      queryFn: () => scimApi.get(name),
      retry: false,
    })),
  })
  const scimConfigs = useMemo(
    () =>
      new Map(
        scimQueries.flatMap((query) =>
          query.data ? [[query.data.name, query.data] as [string, ScimSourceConfig]] : [],
        ),
      ),
    [scimQueries],
  )
  const rows = useMemo(
    () =>
      sources.data
        ? directorySourceRows(sources.data, syncStatus, peopleOn, scimConfigs)
        : undefined,
    [sources.data, syncStatus, peopleOn, scimConfigs],
  )
  useEffect(() => {
    if (openedSource && sourceList.isSuccess && !scimNames.includes(openedSource))
      setOpenedSource(null)
  }, [openedSource, sourceList.isSuccess, scimNames, setOpenedSource])
  const syncOff = syncState?.off === true
  const identityLists = !syncOff || scimNames.length > 0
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
      action: { label: 'Review', href: REVIEW_HREF },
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
  items.push(...directorySyncNoticeItems(syncStatus))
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
        title: 'Directory',
        subtitle: subtitle(brand.full),
        menu: [{ label: 'How the directory works', href: DOCS_HREF }],
      }}
      primaryAction={{
        label: 'Add a source',
        menu: [
          { label: 'File import', hint: 'A CSV or JSON file', onClick: () => setImporting(true) },
          ...(peopleOn
            ? [
                {
                  label: 'SCIM source',
                  hint: 'Your identity provider pushes people',
                  onClick: () => setAdding(true),
                },
              ]
            : []),
        ],
      }}
      secondaryAction={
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
      sections={
        <UrlTabs
          label="Directory"
          source={{ param: 'tab' }}
          defaultTab="sources"
          tabs={[
            {
              id: 'sources',
              title: 'Sources',
              content: (
                <SourcesTab
                  api={api}
                  query={sourceRows}
                  removed={removedList}
                  peopleOn={peopleOn}
                  opened={openedSource}
                  onOpen={setOpenedSource}
                  onHistory={setHistoryOf}
                  onRemove={setRemoving}
                />
              ),
            },
            {
              id: 'review',
              title: openReports > 0 ? `Review · ${String(openReports)}` : 'Review',
              content: (
                <div className="tw:flex tw:flex-col tw:gap-6">
                  {peopleOn && (
                    <CorrectionReports>
                      <CorrectionsPanel client={client} query={corrections} />
                    </CorrectionReports>
                  )}
                  {peopleOn && <PersonLookupSection api={api} />}
                  <DifferencesSection api={api} peopleOn={peopleOn} />
                  {peopleOn && <OnlyInProviderSection />}
                  {peopleOn && <ProviderNoticesSection />}
                  <UnmatchedSection shown={peopleOn && identityLists} />
                  <DepartedSection api={api} shown={peopleOn} />
                </div>
              ),
            },
            ...(syncState
              ? [
                  {
                    id: 'sync',
                    title: 'Sync',
                    content: (
                      <SyncTab
                        state={syncState}
                        graceDays={graceDays}
                        scimSources={[...scimConfigs.values()]}
                      />
                    ),
                  },
                ]
              : []),
          ]}
        />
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
          scim={removing.scim}
          main={removing.main}
          onClose={() => setRemoving(null)}
        />
      )}
      {adding && (
        <AddScimSourcePanel
          open
          onOpenChange={(open) => {
            if (!open) setAdding(false)
          }}
        />
      )}
      {openedSource && scimNames.includes(openedSource) && (
        <ScimSourcePanel
          key={openedSource}
          name={openedSource}
          onClose={() => setOpenedSource(null)}
          onRemove={(name, people) => {
            const row = rows?.find((candidate) => candidate.key === name)
            setRemoving(
              row ?? {
                key: name,
                kind: 'scim',
                group: 'sources',
                name,
                people,
                scim: true,
                precedence: null,
                what: '',
                knows: '',
                updated: null,
              },
            )
          }}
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
