import { useQuery } from '@tanstack/react-query'
import { call } from '../people/api'
import type { AgentResponsibility } from '../people/model'
import { agentProposalsState, peopleAvailable, placeKey } from '../agent-panel/PlaceAbout'
import { ResponsibilitiesSection } from '../agent-panel/ResponsibilitiesSection'
import { PanelField } from './PanelField'

export function AboutResponsibilities({ agentId, canEdit }: { agentId: string; canEdit: boolean }) {
  const enabled = peopleAvailable()
  const query = useQuery({
    queryKey: placeKey(agentId),
    queryFn: () =>
      call<{ responsibilities?: AgentResponsibility[] }>(
        'GET',
        `/api/v1/agents/${encodeURIComponent(agentId)}`,
      ),
    enabled,
    retry: false,
  })
  if (!enabled || !query.data) return null
  const items = query.data.responsibilities ?? []
  if (items.length === 0 && !canEdit) return null
  const proposals = agentProposalsState()
  return (
    <ResponsibilitiesSection
      agentId={agentId}
      items={items}
      canEdit={canEdit}
      canPropose={proposals.available}
      isAdmin={proposals.isAdmin}
      missing={proposals.missing}
      frame={(body) => <PanelField label="Responsible for">{body}</PanelField>}
    />
  )
}
