import { createFileRoute } from '@tanstack/react-router'
import { useQueries, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  conflictColumns,
  CONFLICT_VIEWS,
  inConflictView,
  type ConflictView,
} from '../../../features/improvement/conflict-columns'
import { CONFLICTS_PATH, improvementTabs, proposalPath } from '../../../features/improvement/paths'
import { matchesProposal } from '../../../features/improvement/proposal-columns'
import type { ProposalSummary } from '../../../features/improvement/types'

const SUBTITLE =
  'Where memory items disagree with each other or with what people said. Open one to choose the statement that wins; the others are retired.'

function validateSearch(raw: Record<string, unknown>): { view?: ConflictView } {
  return raw.view === 'settled' ? { view: 'settled' } : {}
}

export const Route = createFileRoute('/admin/improvement/conflicts')({
  validateSearch,
  component: ConflictsRoute,
})

function ConflictsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const view = Route.useSearch().view ?? 'open'
  const [term, setTerm] = useState('')

  const conflicts = useQuery({
    queryKey: ['improvement', 'proposals', 'conflicts'],
    queryFn: () => client.proposals({ target_kind: 'memory', action: 'resolve_conflict' }),
  })
  const itemIds = useMemo(
    () =>
      [
        ...new Set(
          (conflicts.data ?? []).flatMap((row) => [row.target_id ?? '', ...row.conflict_item_ids]),
        ),
      ].filter(Boolean),
    [conflicts.data],
  )
  const items = useQueries({
    queries: itemIds.map((id) => ({
      queryKey: ['improvement', 'item', id],
      queryFn: () => client.item(id),
      retry: false,
    })),
  })
  const titles = new Map(items.flatMap((q) => (q.data ? [[q.data.id, q.data.title] as const] : [])))
  const rows = conflicts.data?.filter((row) => inConflictView(row, view))
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, CONFLICTS_PATH)} />}
      views={
        <ViewTabs
          views={CONFLICT_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: conflicts.data?.filter((row) => inConflictView(row, v.id)).length,
            href: v.id === 'open' ? CONFLICTS_PATH : `${CONFLICTS_PATH}?view=${v.id}`,
          }))}
          activeId={view}
          onSelect={(id) => void navigate({ search: id === 'settled' ? { view: 'settled' } : {} })}
        />
      }
      search={{
        label: 'Search conflicts',
        placeholder: 'Search conflicts',
        value: term,
        onChange: setTerm,
        matches: matchesProposal,
      }}
      query={{
        data: rows,
        isPending: conflicts.isPending,
        isError: conflicts.isError,
        error: conflicts.error,
      }}
      body={{
        columns: conflictColumns(titles),
        rowKey: (row) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading conflicts',
          empty: view === 'open' ? 'No conflict is waiting.' : 'No conflict has been settled yet.',
          failed: conflicts.error ? 'Failed to load: ' + conflicts.error.message : undefined,
        },
      }}
    />
  )
}
