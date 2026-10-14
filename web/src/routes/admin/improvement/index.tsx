import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { IndexPage, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  IMPROVEMENT_PATH,
  improvementTabs,
  proposalPath,
} from '../../../features/improvement/paths'
import {
  inView,
  proposalSearchText,
  proposalColumns,
  proposalFacets,
  PROPOSAL_VIEWS,
  type ProposalView,
} from '../../../features/improvement/proposal-columns'
import {
  listSearch,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../features/improvement/listState'
import type { ProposalSummary } from '../../../features/improvement/types'

const SUBTITLE =
  'What Agnes learned from conversations and proposes to change in corporate memory or the semantic layer. Each row says what is proposed, why, who receives it, what the checks found and what to do next.'

function validateSearch(raw: Record<string, unknown>): { view?: ProposalView } & ListSearch {
  return { ...listSearch(raw), ...viewSearch(raw) }
}

function viewSearch(raw: Record<string, unknown>): { view?: ProposalView } {
  const view = PROPOSAL_VIEWS.find((v) => v.id === raw.view)?.id
  return view && view !== 'waiting' ? { view } : {}
}

export const Route = createFileRoute('/admin/improvement/')({
  validateSearch,
  component: ReviewRoute,
})

function ReviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const view = search.view ?? 'waiting'
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm, selection, setSelection } = useListState(search, update)
  const isAdmin = bootstrap.user.is_admin

  const proposals = useQuery({
    queryKey: ['improvement', 'proposals', isAdmin],
    queryFn: async (): Promise<ProposalSummary[]> => {
      const memory = await client.proposals({ target_kind: 'memory' })
      if (!isAdmin) return memory
      const semantic = await client.proposals({ target_kind: 'semantic_model' })
      return [...memory, ...semantic].sort((a, b) =>
        (b.created_at ?? '').localeCompare(a.created_at ?? ''),
      )
    },
  })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })

  const all = proposals.data
  const rows = useMemo(() => all?.filter((row) => inView(row, view)), [all, view])
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, IMPROVEMENT_PATH)} />}
      views={
        <ViewTabs
          views={PROPOSAL_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: all?.filter((row) => inView(row, v.id)).length,
            href: viewHref(IMPROVEMENT_PATH, search, v.id === 'waiting' ? undefined : v.id),
          }))}
          activeId={view}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                view: id === 'waiting' ? undefined : (id as ProposalView),
              }),
            })
          }
        />
      }
      search={{
        label: 'Search proposals',
        placeholder: 'Search proposals',
        value: term,
        onChange: setTerm,
        searchText: proposalSearchText,
      }}
      facets={{
        label: 'Filter proposals',
        list: proposalFacets(domains.data ?? [], isAdmin),
        selection,
        onChange: setSelection,
        noun: 'proposal',
      }}
      query={{
        data: rows,
        isPending: proposals.isPending,
        isError: proposals.isError,
        error: proposals.error,
      }}
      body={{
        columns: proposalColumns(isAdmin, domains.data ?? []),
        rowKey: (row) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading proposals',
          empty: view === 'waiting' ? 'Nothing is waiting for review.' : 'No proposals here yet.',
          failed: proposals.error ? 'Failed to load: ' + proposals.error.message : undefined,
        },
      }}
    />
  )
}
