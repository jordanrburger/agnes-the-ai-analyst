import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useAccessDecisionPage } from '../../../features/artifact-access-decision/AccessDecisionPage'
import { requestRole } from '../../../features/artifact-detail/shareTargets'
import type { AccessRequestDetail } from '../../../features/artifact-detail/api'
import { DetailPage } from '../../../patterns'
import { useValidatedSearch } from '../../../useValidatedSearch'

type DecisionSearch = { role?: string; decision?: string }

export const Route = createFileRoute('/artifacts/access-requests/$request_id')({
  validateSearch: (raw: Record<string, unknown>): DecisionSearch => ({
    ...(typeof raw.role === 'string' && raw.role !== '' ? { role: raw.role } : {}),
    ...(raw.decision === 'decline' ? { decision: 'decline' } : {}),
  }),
  remountDeps: ({ params }) => params.request_id,
  component: AccessDecisionRoute,
})

function AccessDecisionRoute() {
  const { request_id } = Route.useParams()
  const { role, decision } = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  useEffect(() => {
    document.title = `Access request — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])
  const page = useAccessDecisionPage({
    api,
    requestId: request_id,
    role: requestRole(role),
    intent: decision === 'decline' ? 'decline' : 'share',
  })
  return <DetailPage<AccessRequestDetail> {...page} />
}
