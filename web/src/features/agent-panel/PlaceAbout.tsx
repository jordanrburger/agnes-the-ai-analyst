import { useQuery } from '@tanstack/react-query'
import { Note, SidePanelSection, StateView } from '../../patterns'
import { call } from '../people/api'
import type { AgentAccountability } from '../people/model'
import { PlaceSection } from '../people/PlaceSection'
import type { AgentPanel } from './api'

export const placeKey = (agentId: string) => ['agent-panel', 'place', agentId] as const

export function PlaceAbout({ panel }: { panel: AgentPanel }) {
  const query = useQuery({
    queryKey: placeKey(panel.agent_id),
    queryFn: () =>
      call<{ accountability?: AgentAccountability }>(
        'GET',
        `/api/v1/agents/${encodeURIComponent(panel.agent_id)}`,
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
  if (!accountability) return null
  return (
    <SidePanelSection title="Place">
      <PlaceSection
        agentId={panel.agent_id}
        accountability={accountability}
        canEdit={panel.relation === 'owner'}
      />
    </SidePanelSection>
  )
}
