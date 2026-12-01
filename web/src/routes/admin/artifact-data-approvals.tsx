import { useInfiniteQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  DATA_APPROVALS_KEY,
  dataApprovalsApi,
  type DataApproval,
  type DataApprovalState,
} from '../../features/data-approvals/api'
import { approvalColumns } from '../../features/data-approvals/columns'
import { personText } from '../../features/data-approvals/copy'
import { RevokeApproval, type RevokeTarget } from '../../features/data-approvals/RevokeApproval'
import { IndexPage, Note, type Facet } from '../../patterns'
import { listSearch, useListState, type ListSearch } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

const STATE_LABELS: Record<string, string> = { valid: 'Valid', not_valid: 'Not valid' }

const FACETS: Facet<DataApproval>[] = [
  {
    key: 'state',
    label: 'State',
    values: (row) => [row.state],
    options: ['valid', 'not_valid'],
    single: true,
    display: (value) => STATE_LABELS[value] ?? value,
  },
]

type ApprovalSearch = ListSearch & { artifact?: string }

function validateSearch(raw: Record<string, unknown>): ApprovalSearch {
  return {
    ...listSearch(raw),
    ...(typeof raw.artifact === 'string' && raw.artifact ? { artifact: raw.artifact } : {}),
  }
}

export const Route = createFileRoute('/admin/artifact-data-approvals')({
  validateSearch,
  component: AdminArtifactDataApprovalsRoute,
})

function AdminArtifactDataApprovalsRoute() {
  const { api } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const client = useMemo(() => dataApprovalsApi(api), [api])
  const [revoking, setRevoking] = useState<RevokeTarget | null>(null)
  const update = useCallback(
    (patch: ApprovalSearch) =>
      void navigate({
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
        resetScroll: false,
      }),
    [navigate],
  )
  const list = useListState(search, update)
  const state = search.f?.state?.[0] as DataApprovalState | undefined
  const artifactId = search.artifact

  const approvals = useInfiniteQuery({
    queryKey: [...DATA_APPROVALS_KEY, search.q ?? '', state ?? '', artifactId ?? ''],
    queryFn: ({ pageParam }) => client.list({ q: search.q, state, artifactId, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
  })
  const rows = useMemo(() => approvals.data?.pages.flatMap((page) => page.data), [approvals.data])
  const revoke = (row: DataApproval) =>
    setRevoking({
      id: row.id,
      person: personText(row.person),
      artifact: row.artifact_title ? `“${row.artifact_title}”` : 'this artifact',
    })

  return (
    <IndexPage<DataApproval>
      header={{
        title: 'Data approvals',
        subtitle:
          'People an admin allowed to see the live data of one artifact although its service account may not serve them. Allow data in the artifact’s Share dialog.',
      }}
      notice={
        artifactId ? (
          <Note
            tone="neutral"
            actions={[{ label: 'Show all', onClick: () => update({ artifact: undefined }) }]}
          >
            Only data approvals of one artifact are shown.
          </Note>
        ) : undefined
      }
      search={{
        label: 'Search people',
        placeholder: 'Search name or email',
        value: list.term,
        onChange: list.setTerm,
        server: true,
      }}
      facets={{
        label: 'Filter approvals',
        noun: 'approval',
        list: FACETS,
        selection: list.selection,
        onChange: list.setSelection,
      }}
      query={{
        data: rows,
        isPending: approvals.isPending,
        isError: approvals.isError && !approvals.isFetchNextPageError,
        error: approvals.error,
        truncated: approvals.hasNextPage,
        narrowed: Boolean(state || artifactId),
        more: approvals.hasNextPage
          ? {
              busy: approvals.isFetchingNextPage,
              auto: !approvals.isFetchNextPageError,
              error: approvals.isFetchNextPageError,
              onLoad: () => void approvals.fetchNextPage(),
            }
          : undefined,
        refetch: () => approvals.refetch(),
      }}
      body={{
        columns: approvalColumns,
        rowKey: (row) => row.id,
        rowActions: {
          label: (row) => `Actions for ${personText(row.person)}`,
          menu: (row) => [
            {
              label: 'Revoke…',
              disabled: !row.can_revoke,
              disabledReason: 'This approval is no longer active.',
              onSelect: () => revoke(row),
            },
          ],
        },
        messages: {
          loading: 'Loading data approvals…',
          empty: {
            title: 'Nobody was allowed an artifact’s data',
            message:
              'When a person needs data approval, an admin can allow it in the artifact’s Share dialog.',
          },
          failed: approvals.error ? 'Failed to load: ' + humanError(approvals.error) : undefined,
        },
      }}
    >
      <RevokeApproval api={api} target={revoking} onClose={() => setRevoking(null)} />
    </IndexPage>
  )
}
