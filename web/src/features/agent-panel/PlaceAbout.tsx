import { useQuery } from '@tanstack/react-query'
import { Note, SidePanelSection, StateView } from '../../patterns'
import { call } from '../people/api'
import type { AgentAccountability, AgentResponsibility } from '../people/model'
import { PlaceSection } from '../people/PlaceSection'
import { readBootstrap } from '../../bootstrap'
import { ResponsibilitiesSection } from './ResponsibilitiesSection'
import { responsibilitiesKey } from './responsibilitiesApi'

export const placeKey = responsibilitiesKey

export function peopleAvailable(): boolean {
  try {
    return readBootstrap().nav?.can.can_people === true
  } catch {
    return false
  }
}

export function agentProposalsState(): { available: boolean; isAdmin: boolean } {
  try {
    const bootstrap = readBootstrap()
    return {
      available: bootstrap.flags?.guards.agent_chat_setup !== false,
      isAdmin: bootstrap.user.is_admin,
    }
  } catch {
    return { available: true, isAdmin: false }
  }
}

export function PlaceAbout({ agentId, canEdit }: { agentId: string; canEdit: boolean }) {
  const query = useQuery({
    queryKey: placeKey(agentId),
    queryFn: () =>
      call<{ accountability?: AgentAccountability; responsibilities?: AgentResponsibility[] }>(
        'GET',
        `/api/v1/agents/${encodeURIComponent(agentId)}`,
      ),
    retry: false,
  })
  if (query.isPending)
    return (
      <SidePanelSection title="Place">
        <StateView state="loading" message="Loading its place…" />
      </SidePanelSection>
    )
  if (query.isError)
    return (
      <SidePanelSection title="Place">
        <Note tone="danger" actions={[{ label: 'Try again', onClick: () => void query.refetch() }]}>
          Couldn’t load where this agent sits.
        </Note>
      </SidePanelSection>
    )
  const accountability = query.data.accountability
  const proposals = agentProposalsState()
  if (!accountability) return null
  return (
    <>
      <SidePanelSection title="Place">
        <PlaceSection agentId={agentId} accountability={accountability} canEdit={canEdit} />
      </SidePanelSection>
      <ResponsibilitiesSection
        agentId={agentId}
        items={query.data.responsibilities ?? []}
        canEdit={canEdit}
        canPropose={proposals.available}
        isAdmin={proposals.isAdmin}
      />
    </>
  )
}
