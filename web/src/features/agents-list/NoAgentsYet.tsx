import { Button } from '@keboola/design'
import { AskAgnesButton } from '../../patterns/AskAgnesButton'
import { StateView } from '../../patterns/StateView'
import { useBrand } from '../../brand'
import type { AgentView } from './model'

export const AGENT_ASK = 'Set up an agent that sends me a weekly revenue summary every Monday'

export function NoAgentsYet({ onNew, canChat = false }: { onNew: () => void; canChat?: boolean }) {
  const brand = useBrand()
  return (
    <StateView
      state="empty"
      message="No agents yet. Agents are assistants with their own data, skills and schedules."
      action={
        <>
          <Button type="button" variant="secondary" onClick={onNew}>
            New agent
          </Button>
          {canChat && (
            <AskAgnesButton prompt={AGENT_ASK} label={`Ask ${brand.full} to set one up`} />
          )}
        </>
      }
    />
  )
}

export function EmptyView({
  view,
  onNew,
  hasShared,
  canChat = false,
}: {
  view: AgentView
  onNew: () => void
  hasShared: boolean
  canChat?: boolean
}) {
  if (view === 'needs_you')
    return (
      <StateView
        state="empty"
        message="Nothing needs you. When an agent you own fails or asks something, it shows up here."
      />
    )
  if (view === 'scheduled')
    return (
      <StateView
        state="empty"
        message={
          hasShared
            ? "Schedules on agents you own show up here. Agents shared with you run on their owner's schedules."
            : 'Schedules on agents you own show up here.'
        }
      />
    )
  return <NoAgentsYet onNew={onNew} canChat={canChat} />
}
