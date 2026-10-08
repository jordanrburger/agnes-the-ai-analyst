import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../../bootstrap'
import { IndexPage, SectionTabs } from '../../../patterns'
import { ShareRequestDecisions } from '../../../features/agent-sharing/ShareRequestDecisions'

const SUBTITLE =
  'Requests to share an agent with a group. Each one leaves this list once an admin decides.'

export const Route = createFileRoute('/admin/agents/requests')({
  component: AgentShareRequestsRoute,
})

function AgentShareRequestsRoute() {
  const { bootstrap } = Route.useRouteContext()
  return (
    <IndexPage
      header={{ eyebrow: 'Content', title: 'Agents', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/agents/requests')} />}
      sections={<ShareRequestDecisions />}
    />
  )
}
