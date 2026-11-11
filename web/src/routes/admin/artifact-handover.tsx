import { FormGroup, Label } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { sectionTabsFor } from '../../bootstrap'
import { handoverApi } from '../../features/artifact-handover/api'
import { AdminPersonPicker } from '../../features/artifact-handover/AdminPersonPicker'
import { personName } from '../../features/artifact-handover/copy'
import { HandoverDialog } from '../../features/artifact-handover/HandoverDialog'
import type { HandoverPerson, OwnerRow } from '../../features/artifact-handover/types'
import { IndexPage, SectionTabs, type Column } from '../../patterns'
import { relativeAgo } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'

function validateSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}

export const Route = createFileRoute('/admin/artifact-handover')({
  validateSearch,
  component: AdminArtifactHandoverRoute,
})

const COLUMNS: Column<OwnerRow>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <>
        <strong>{personName(row.owner)}</strong>
        {row.owner.name && <div className="index-cell-muted">{row.owner.email}</div>}
      </>
    ),
  },
  {
    id: 'deactivated',
    header: 'Deactivated',
    cell: (row) => relativeAgo(row.owner.deactivated_at) || 'Unknown',
  },
  { id: 'artifacts', header: 'Artifacts', cell: (row) => row.artifact_count },
  {
    id: 'status',
    header: 'Handover',
    cell: (row) => (row.can_reassign ? 'Ready' : 'Needs a super admin: this account is protected'),
  },
]

function AdminArtifactHandoverRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => handoverApi(api), [api])
  const { q = '' } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const [opened, setOpened] = useState<HandoverPerson | null>(null)

  const owners = useInfiniteQuery({
    queryKey: ['artifact-handover', 'owners'],
    queryFn: ({ pageParam }) => client.owners(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_after ?? undefined,
  })
  const rows = useMemo(() => owners.data?.pages.flatMap((page) => page.owners), [owners.data])
  const head = owners.data?.pages[0]

  return (
    <IndexPage
      header={{
        title: 'Artifact handover',
        subtitle:
          'Artifacts stay with the person who owns them after they are deactivated. Hand them to an active person so sharing and live data keep working.',
        count: head
          ? `${pluralize(head.total_owners, 'person', 'people')} · ${pluralize(head.total_artifacts, 'artifact')}`
          : undefined,
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/artifact-handover')} />}
      intro={
        <FormGroup>
          <Label htmlFor="handover-find">Find a person</Label>
          <AdminPersonPicker
            api={api}
            id="handover-find"
            label="Find a person"
            placeholder="Open anyone's artifacts by name or email"
            value={null}
            onChange={(person) =>
              person && setOpened({ id: person.id, email: person.email, name: person.name })
            }
          />
        </FormGroup>
      }
      search={{
        label: 'Filter deactivated people',
        placeholder: 'Filter the loaded people…',
        value: q,
        onChange: (next) => void navigate({ search: next ? { q: next } : {}, replace: true }),
        searchText: (row) => [row.owner.name ?? '', row.owner.email ?? ''],
      }}
      query={{
        data: rows,
        isPending: owners.isPending,
        isError: owners.isError,
        error: owners.error,
        more: owners.hasNextPage
          ? { busy: owners.isFetchingNextPage, onLoad: () => void owners.fetchNextPage() }
          : undefined,
        refetch: () => owners.refetch(),
      }}
      body={{
        columns: COLUMNS,
        rowKey: (row) => row.owner.id,
        onRowActivate: (row) =>
          row.can_reassign &&
          setOpened({ id: row.owner.id, email: row.owner.email, name: row.owner.name }),
        rowActions: {
          label: (row) => `Actions for ${personName(row.owner)}`,
          menu: (row) => [
            {
              label: 'Review and reassign…',
              disabled: !row.can_reassign,
              disabledReason: 'Only a super admin can move a protected account’s artifacts.',
              onSelect: () =>
                setOpened({ id: row.owner.id, email: row.owner.email, name: row.owner.name }),
            },
          ],
        },
        messages: {
          loading: 'Loading deactivated people…',
          empty: {
            title: 'No deactivated person owns artifacts',
            message: 'Use Find a person to hand over the artifacts of anyone else.',
          },
          failed: owners.error ? 'Failed to load: ' + humanError(owners.error) : undefined,
        },
      }}
    >
      {opened && (
        <HandoverDialog key={opened.id} api={api} person={opened} onClose={() => setOpened(null)} />
      )}
    </IndexPage>
  )
}
