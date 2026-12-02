import { Button } from '@keboola/design'
import { ChatCard, ChatCardActions, ChatCardHead, ChatCardStage, ChatFold } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useComputer, useHand } from './api'
import {
  ComputerScreen,
  NO_AGENT_SCREEN_TO_TAKE,
  useScreenPick,
  type ScreenFollow,
} from './ComputerScreen'
import { handControl, type Computer } from './model'

export const HAND_TOOL = 'computer_request_person'
export const HAND_CARD_NOTE = 'Sent to your phone too'
export const HAND_CARD_HELD_NOTE = 'Your keyboard and mouse go to the screen'
export const HAND_CARD_FAILED = 'The computer could not be read'

export const isHandRequestTool = (tool: string): boolean =>
  (/^mcp__.+?__(.+)$/.exec(tool)?.[1] ?? tool) === HAND_TOOL

export interface HandAsker {
  name: string
  seed: string
  isDefault?: boolean
}

const DEFAULT_ASKER: HandAsker = { name: 'The agent', seed: 'agent' }

function parsed(result: unknown): unknown {
  if (typeof result !== 'string') return result
  try {
    return JSON.parse(result)
  } catch {
    return null
  }
}

export function askedAt(result: unknown): string | null {
  const value = parsed(result)
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = askedAt(item && typeof item === 'object' && 'text' in item ? item.text : item)
      if (found) return found
    }
    return null
  }
  if (!value || typeof value !== 'object') return null
  const request = (value as { hand_request?: { requested_at?: unknown } }).hand_request
  return typeof request?.requested_at === 'string' ? request.requested_at : null
}

type Phase = 'asking' | 'held' | 'done'

function phaseOf(computer: Computer, requestedAt: string | null, follow: ScreenFollow): Phase {
  const request = computer.hand_request
  const mine = Boolean(request) && (!requestedAt || request?.requested_at === requestedAt)
  if (computer.held) {
    const heldHere =
      mine ||
      (computer.held_screen?.session_id != null &&
        computer.held_screen.session_id === follow.sessionId)
    return heldHere ? 'held' : 'done'
  }
  return mine ? 'asking' : 'done'
}

export function HandRequestStep({
  args,
  result,
  follow = {},
  asker = DEFAULT_ASKER,
}: {
  args: Record<string, unknown>
  result?: unknown
  follow?: ScreenFollow
  asker?: HandAsker
}) {
  const id = typeof args.computer_id === 'string' ? args.computer_id : undefined
  const reason = typeof args.reason === 'string' ? args.reason : ''
  const query = useComputer(id)
  const computer = query.data
  if (!computer) {
    if (query.isPending) return null
    return (
      <ChatCard label={`Hand request from ${asker.name}`}>
        <Head asker={asker} reason={reason} waiting />
        <ChatCardActions note={HAND_CARD_FAILED}>
          <Button size="small" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </ChatCardActions>
      </ChatCard>
    )
  }
  const phase = phaseOf(computer, askedAt(result), follow)
  if (phase === 'done') return <Settled asker={asker} reason={reason} />
  return <Live computer={computer} phase={phase} follow={follow} asker={asker} reason={reason} />
}

function Head({ asker, reason, waiting }: { asker: HandAsker; reason: string; waiting: boolean }) {
  return (
    <ChatCardHead
      mark={
        <AgentAvatar
          seed={asker.seed}
          kind={asker.isDefault ? 'default' : 'named'}
          size={28}
          state={waiting ? 'attention' : undefined}
        />
      }
      title={`${asker.name} needs your hand`}
      sub={reason}
    />
  )
}

function Settled({ asker, reason }: { asker: HandAsker; reason: string }) {
  return (
    <ChatFold
      summary={
        <>
          <AgentAvatar seed={asker.seed} kind={asker.isDefault ? 'default' : 'named'} size={18} />
          <span>{`${asker.name} needed your hand · handed back`}</span>
        </>
      }
    >
      <ChatCard label={`Hand request from ${asker.name}`} settled>
        <Head asker={asker} reason={reason} waiting={false} />
      </ChatCard>
    </ChatFold>
  )
}

function Live({
  computer,
  phase,
  follow,
  asker,
  reason,
}: {
  computer: Computer
  phase: Exclude<Phase, 'done'>
  follow: ScreenFollow
  asker: HandAsker
  reason: string
}) {
  const hand = useHand()
  const pick = useScreenPick(computer, follow, true)
  const held = phase === 'held'
  const blocked =
    handControl(computer).disabledReason ?? (pick.shown ? undefined : NO_AGENT_SCREEN_TO_TAKE)
  return (
    <ChatCard label={`Hand request from ${asker.name}`}>
      <Head asker={asker} reason={reason} waiting={!held} />
      <ChatCardStage>
        <ComputerScreen computer={computer} pick={pick} />
      </ChatCardStage>
      <ChatCardActions note={held ? HAND_CARD_HELD_NOTE : HAND_CARD_NOTE}>
        {held ? (
          <Button
            size="small"
            disabled={hand.give.isPending}
            onClick={() => hand.give.mutate(computer)}
          >
            {hand.give.isPending ? 'Handing back…' : 'Hand back'}
          </Button>
        ) : (
          <Button
            size="small"
            disabled={hand.take.isPending}
            disabledReason={blocked}
            onClick={() => hand.take.mutate({ id: computer.id, display: pick.shown?.display })}
          >
            {hand.take.isPending ? 'Taking control…' : 'Take control'}
          </Button>
        )}
      </ChatCardActions>
    </ChatCard>
  )
}
