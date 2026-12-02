import { Button } from '@keboola/design'
import {
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatCardStage,
  ChatFold,
  StateView,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useComputer, useHand } from './api'
import {
  ComputerScreen,
  NO_AGENT_SCREEN_TO_TAKE,
  useScreenPick,
  type ScreenFollow,
} from './ComputerScreen'
import { handControl, isAsleep, type Computer } from './model'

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

export const browserClosedLine = (name: string): string =>
  `${name}'s browser closed while it waited, so the page is gone.`

export const HAND_LOADING = "Loading the agent's screen"
export const HAND_LOOKING = "Looking for the agent's screen"

export const HAND_OTHER_SCREEN_HELD =
  'You hold another screen on this computer. Hand it back on the computer first.'

function isOpen(computer: Computer, requestedAt: string | null): boolean {
  const request = computer.hand_request
  return Boolean(request) && (!requestedAt || request?.requested_at === requestedAt)
}

export function HandRequestStep({
  args,
  result,
  follow = {},
  asker = DEFAULT_ASKER,
  latest = false,
}: {
  args: Record<string, unknown>
  result?: unknown
  follow?: ScreenFollow
  asker?: HandAsker
  latest?: boolean
}) {
  const id = typeof args.computer_id === 'string' ? args.computer_id : undefined
  const reason = typeof args.reason === 'string' ? args.reason : ''
  const query = useComputer(id)
  const computer = query.data
  if (!computer) {
    if (query.isPending)
      return latest ? (
        <Loading asker={asker} reason={reason} />
      ) : (
        <Settled asker={asker} reason={reason} />
      )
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
  if (!isOpen(computer, askedAt(result))) return <Settled asker={asker} reason={reason} />
  return <Live computer={computer} follow={follow} asker={asker} reason={reason} />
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

function Loading({ asker, reason }: { asker: HandAsker; reason: string }) {
  return (
    <ChatCard label={`Hand request from ${asker.name}`}>
      <Head asker={asker} reason={reason} waiting />
      <ChatCardStage>
        <StateView state="loading" message={HAND_LOADING} />
      </ChatCardStage>
      <ChatCardActions note={HAND_CARD_NOTE}>
        <Button size="small" disabled disabledReason={HAND_LOADING}>
          Take control
        </Button>
      </ChatCardActions>
    </ChatCard>
  )
}

function Settled({ asker, reason }: { asker: HandAsker; reason: string }) {
  return (
    <ChatFold
      summary={
        <>
          <AgentAvatar seed={asker.seed} kind={asker.isDefault ? 'default' : 'named'} size={18} />
          <span>{`${asker.name} asked for your hand`}</span>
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
  follow,
  asker,
  reason,
}: {
  computer: Computer
  follow: ScreenFollow
  asker: HandAsker
  reason: string
}) {
  const hand = useHand()
  const pick = useScreenPick(computer, follow, true)
  const ownPick = useScreenPick(computer, follow, false)
  const shown = pick.shown?.display
  if (
    !computer.held &&
    (isAsleep(computer) ||
      computer.status === 'error' ||
      (computer.status === 'running' && computer.screens != null && !shown))
  )
    return (
      <ChatCard label={`Hand request from ${asker.name}`}>
        <Head asker={asker} reason={reason} waiting />
        <ChatCardActions note={browserClosedLine(asker.name)}>
          <Button
            size="small"
            disabled={hand.reopen.isPending}
            onClick={() => hand.reopen.mutate(computer)}
          >
            {hand.reopen.isPending ? 'Asking…' : `Ask ${asker.name} to open it again`}
          </Button>
        </ChatCardActions>
      </ChatCard>
    )
  const heldDisplay = computer.held_screen?.display
  const heldElsewhere = Boolean(computer.held) && heldDisplay != null && heldDisplay !== shown
  const held = Boolean(computer.held) && !heldElsewhere
  const blocked =
    handControl(computer).disabledReason ??
    (heldElsewhere ? HAND_OTHER_SCREEN_HELD : undefined) ??
    (shown ? undefined : NO_AGENT_SCREEN_TO_TAKE)
  return (
    <ChatCard label={`Hand request from ${asker.name}`}>
      <Head asker={asker} reason={reason} waiting={!held} />
      <ChatCardStage>
        {shown ? (
          <ComputerScreen computer={computer} pick={pick} />
        ) : held ? (
          <ComputerScreen computer={computer} pick={ownPick} />
        ) : (
          <StateView state="loading" message={HAND_LOOKING} />
        )}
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
            onClick={() => hand.take.mutate({ id: computer.id, display: shown })}
          >
            {hand.take.isPending ? 'Taking control…' : 'Take control'}
          </Button>
        )}
      </ChatCardActions>
    </ChatCard>
  )
}
