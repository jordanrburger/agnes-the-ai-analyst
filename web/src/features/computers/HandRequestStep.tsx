import { Note } from '../../patterns'
import { useComputer, useHand } from './api'
import { openDock } from './dock'
import { HandRequestCard } from './HandRequestCard'
import { handControl } from './model'

export const HAND_TOOL = 'computer_request_person'

export const isHandRequestTool = (tool: string): boolean =>
  (/^mcp__.+?__(.+)$/.exec(tool)?.[1] ?? tool) === HAND_TOOL

export function HandRequestStep({ args }: { args: Record<string, unknown> }) {
  const id = typeof args.computer_id === 'string' ? args.computer_id : undefined
  const reason = typeof args.reason === 'string' ? args.reason : ''
  const query = useComputer(id)
  const hand = useHand()
  const computer = query.data
  if (!computer)
    return query.isPending ? null : (
      <Note tone="neutral" heading="I need your hand">
        {reason}
      </Note>
    )
  if (computer.held) return <Note tone="neutral">You took control</Note>
  if (!computer.hand_request) return <Note tone="neutral">Handed back</Note>
  return (
    <HandRequestCard
      computer={computer}
      blockedReason={handControl(computer).disabledReason}
      onTake={() => hand.take.mutate(computer, { onSuccess: () => openDock(computer.id) })}
    />
  )
}
