import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import {
  IndexPage,
  IndexSection,
  Note,
  SectionTabs,
  StateView,
  byUrgency,
  type NoteItem,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'
import {
  adminDirectoryApi,
  correctionsKey,
  orphansKey,
  sourcesKey,
} from '../../features/admin-directory/api'
import { CorrectionsPanel } from '../../features/admin-directory/CorrectionsPanel'
import { sourceColumns } from '../../features/admin-directory/sources'
import {
  DirectorySyncSection,
  directorySyncNoticeItems,
} from '../../features/admin-directory/SyncStatus'
import { useDirectorySync } from '../../features/admin-directory/syncApi'
import { TransferDialog } from '../../features/admin-directory/TransferDialog'

const SUBTITLE =
  'Where people sit in the company, from the sources imported into the directory, and the reports and agents that need an admin.'

const DOCS_HREF = '/documentation/people#for-admins-corrections-and-orphaned-agents'

export const Route = createFileRoute('/admin/directory')({
  component: AdminDirectoryRoute,
})

function AdminDirectoryRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminDirectoryApi(api), [api])
  const { term, setTerm } = useUrlSearchTerm()
  const [reviewing, setReviewing] = useState(false)
  const [transferring, setTransferring] = useState(false)

  const sources = useQuery({ queryKey: sourcesKey, queryFn: client.sources })
  const corrections = useQuery({ queryKey: correctionsKey, queryFn: client.corrections })
  const orphans = useQuery({ queryKey: orphansKey, queryFn: client.orphans })
  const directorySync = useDirectorySync()

  const openReports = corrections.data?.open_count ?? 0
  const orphanRows = orphans.data?.items ?? []
  const items: NoteItem[] = []
  if (openReports > 0)
    items.push({
      id: 'adm-dir-corrections',
      tone: 'warn',
      title: pluralize(openReports, 'correction report'),
      detail: 'People reported a wrong manager, unit or title.',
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
      title: `${pluralize(orphanRows.length, 'agent')} without an active owner`,
      detail: 'Their owners were deactivated.',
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

  return (
    <IndexPage
      header={{
        eyebrow: 'Access',
        title: 'Directory',
        subtitle: SUBTITLE,
        menu: [{ label: 'How the directory works', href: DOCS_HREF }],
      }}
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
            query={sources}
            toolbarLabel="Search sources"
            search={{
              label: 'Search sources',
              placeholder: 'Search sources…',
              value: term,
              onChange: setTerm,
              searchText: (row) => row.source,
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
              columns: sourceColumns,
              rowKey: (row) => row.source,
              messages: {
                loading: 'Loading sources…',
                empty: '',
                failed: 'The directory sources did not load. Reload the page to try again.',
              },
            }}
          />
          <DirectorySyncSection query={directorySync} />
        </>
      }
    >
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
