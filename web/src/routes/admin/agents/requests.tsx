import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../../bootstrap'
import { IndexPage, SectionTabs } from '../../../patterns'
import { useMemo } from 'react'
import { adminAgentsApi } from '../../../features/admin-agents/api'
import { useAgentInventory, withRequestCount } from '../../../features/agent-sharing/api'
import { ShareRequestDecisions } from '../../../features/agent-sharing/ShareRequestDecisions'

const SUBTITLE =
  'Requests to share an agent with a group. Each one leaves this list once an admin decides.'

export const Route = createFileRoute('/admin/agents/requests')({
  component: AgentShareRequestsRoute,
})

function AgentShareRequestsRoute() {
  const { bootstrap, api } = Route.useRouteContext()
  const client = useMemo(() => adminAgentsApi(api), [api])
  const inventory = useAgentInventory(client)
  const tabs = withRequestCount(
    sectionTabsFor(bootstrap, '/admin/agents/requests'),
    inventory.data?.pending_total,
  )
  return (
    <IndexPage
      header={{ eyebrow: 'Content', title: 'Agents', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={tabs} />}
      sections={<ShareRequestDecisions />}
    />
  )
}
