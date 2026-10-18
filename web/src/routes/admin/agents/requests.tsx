import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../../bootstrap'
import { IndexPage, SectionTabs } from '../../../patterns'
import { useMemo } from 'react'
import { adminAgentsApi } from '../../../features/admin-agents/api'
import { withRequestCount } from '../../../features/agent-sharing/api'
import { ShareRequestDecisions } from '../../../features/agent-sharing/ShareRequestDecisions'
import {
  useTemplateShareRequests,
  useWaitingRequestCount,
} from '../../../features/agent-sharing/TemplateShareRequests'

const SUBTITLE =
  'Requests to share an agent or an agent template with a group. Each one leaves this list once an admin decides.'

export const Route = createFileRoute('/admin/agents/requests')({
  component: AgentShareRequestsRoute,
})

function AgentShareRequestsRoute() {
  const { bootstrap, api } = Route.useRouteContext()
  const client = useMemo(() => adminAgentsApi(api), [api])
  const templates = useTemplateShareRequests(api)
  const tabs = withRequestCount(
    sectionTabsFor(bootstrap, '/admin/agents/requests'),
    useWaitingRequestCount(client, api),
  )
  return (
    <IndexPage
      header={{ eyebrow: 'Content', title: 'Agents', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={tabs} />}
      sections={
        <ShareRequestDecisions
          templates={templates.isPending ? null : (templates.data ?? [])}
          templatesFailed={templates.isError}
        />
      }
    />
  )
}
