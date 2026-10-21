import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { DetailPage, StateView } from '../../../patterns'
import { useProposalActions } from '../../../features/schedule-proposals/actions'
import {
  proposalStatusBadge,
  scheduleProposalsApi,
  type ScheduleProposal,
} from '../../../features/schedule-proposals/api'
import {
  ProposalFacts,
  ProposalNotes,
  PromptSection,
  TermsSection,
} from '../../../features/schedule-proposals/sections'

export const Route = createFileRoute('/agents/schedule-proposals/$proposal_id')({
  component: ScheduleProposalRoute,
})

function ScheduleProposalRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => scheduleProposalsApi(api), [api])
  const { proposal_id: proposalId } = Route.useParams()

  const query = useQuery({
    queryKey: ['schedule-proposals', proposalId],
    queryFn: () => client.detail(proposalId),
  })
  const actions = useProposalActions(client, query.data)

  return (
    <DetailPage<ScheduleProposal>
      query={query}
      header={(row) => ({
        eyebrow: 'Schedule proposal',
        title: row.name,
        back: { href: '/agents?view=scheduled', label: 'Scheduled runs' },
        status: proposalStatusBadge(row.status),
        primaryAction: actions.primaryAction,
        secondaryAction: actions.secondaryAction,
      })}
      notes={(row) => <ProposalNotes row={row} />}
      sections={(row) => [
        { id: 'when', title: 'When it runs', body: <TermsSection row={row} /> },
        {
          id: 'prompt',
          title: 'What the agent is asked each time',
          body: <PromptSection row={row} />,
        },
      ]}
      aside={(row) => [
        { id: 'facts', title: 'About this proposal', body: <ProposalFacts row={row} /> },
      ]}
      loading="Loading schedule proposal"
      failed={<StateView state="failed" message="Failed to load this proposal." />}
      notFound={
        <StateView state="not_found" message="This proposal does not exist or you cannot see it." />
      }
    />
  )
}
