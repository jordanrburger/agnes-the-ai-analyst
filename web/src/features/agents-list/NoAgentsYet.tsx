import { Button } from '@keboola/design'
import { StateView } from '../../patterns/StateView'
import type { AgentView } from './model'

export function NoAgentsYet({ onNew }: { onNew: () => void }) {
  return (
    <StateView
      state="empty"
      message="No agents yet. Agents are assistants with their own data, skills and schedules."
      action={
        <Button type="button" variant="secondary" onClick={onNew}>
          New agent
        </Button>
      }
    />
  )
}

export function EmptyView({
  view,
  onNew,
  hasShared,
}: {
  view: AgentView
  onNew: () => void
  hasShared: boolean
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
  return <NoAgentsYet onNew={onNew} />
}
