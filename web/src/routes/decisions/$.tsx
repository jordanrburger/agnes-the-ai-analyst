import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { DetailPage, StateView } from '../../patterns'
import { useDecisionActions } from '../../features/decisions/actions'
import { decisionsApi } from '../../features/decisions/api'
import { BindingNote, ProvenanceSection, StatementSection } from '../../features/decisions/sections'
import { statusBadge } from '../../features/decisions/status'
import { DECISIONS_PATH, type Decision } from '../../features/decisions/types'

export const Route = createFileRoute('/decisions/$')({
  component: DecisionDetailRoute,
})

function DecisionDetailRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionsApi(api), [api])
  const { _splat } = Route.useParams()
  const id = _splat ?? ''

  const query = useQuery({
    queryKey: ['decisions', 'detail', id],
    queryFn: () => client.detail(id),
  })

  const actions = useDecisionActions(client, query.data, bootstrap.user.id)

  return (
    <DetailPage<Decision>
      query={query}
      header={(row) => ({
        eyebrow: 'Decision',
        title: row.title,
        back: { href: DECISIONS_PATH, label: 'Decisions' },
        status: statusBadge(row),
        primaryAction: actions.primaryAction,
        secondaryAction: actions.secondaryAction,
        menu: actions.menu,
      })}
      notes={(row) => <BindingNote row={row} />}
      sections={(row) => [
        { id: 'statement', title: 'Decision', body: <StatementSection row={row} /> },
      ]}
      aside={(row) => [
        { id: 'provenance', title: 'Provenance', body: <ProvenanceSection row={row} /> },
      ]}
      loading="Loading decision…"
      failed={<StateView state="failed" message="Failed to load this decision." />}
      notFound={
        <StateView state="not_found" message="This decision does not exist or you cannot see it." />
      }
    >
      {actions.dialog}
    </DetailPage>
  )
}
