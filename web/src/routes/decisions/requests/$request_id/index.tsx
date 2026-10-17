import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { DetailPage, StateView } from '../../../../patterns'
import { useRequestActions } from '../../../../features/decisions/request-actions'
import {
  QuestionSection,
  RequestFacts,
  RequestNotes,
} from '../../../../features/decisions/request-sections'
import {
  decisionRequestsApi,
  REQUESTS_PATH,
  requestStatusBadge,
  type DecisionRequest,
} from '../../../../features/decisions/requests'
import { improvementApi } from '../../../../features/improvement/api'

export const Route = createFileRoute('/decisions/requests/$request_id/')({
  component: DecisionRequestRoute,
})

function DecisionRequestRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => decisionRequestsApi(api), [api])
  const memory = useMemo(() => improvementApi(api), [api])
  const { request_id: requestId } = Route.useParams()

  const query = useQuery({
    queryKey: ['decision-requests', 'detail', requestId],
    queryFn: () => client.detail(requestId),
  })
  const domains = useQuery({ queryKey: ['memory', 'domains'], queryFn: () => memory.domains() })
  const names = new Map((domains.data ?? []).map((d) => [d.id, d.name]))
  const actions = useRequestActions(client, query.data)

  return (
    <DetailPage<DecisionRequest>
      query={query}
      header={(row) => ({
        eyebrow: 'Decision request',
        title: row.question,
        back: { href: REQUESTS_PATH, label: 'Decision requests' },
        status: requestStatusBadge(row),
        primaryAction: actions.primaryAction,
        secondaryAction: actions.secondaryAction,
        menu: actions.menu,
      })}
      notes={(row) => <RequestNotes row={row} />}
      sections={(row) => [
        { id: 'question', title: 'What needs deciding', body: <QuestionSection row={row} /> },
      ]}
      aside={(row) => [
        {
          id: 'facts',
          title: 'About this request',
          body: (
            <RequestFacts
              row={row}
              domainName={row.domain_id ? (names.get(row.domain_id) ?? null) : null}
            />
          ),
        },
      ]}
      loading="Loading decision request"
      failed={<StateView state="failed" message="Failed to load this request." />}
      notFound={
        <StateView state="not_found" message="This request does not exist or you cannot see it." />
      }
    >
      {actions.dialog}
    </DetailPage>
  )
}
