import { ButtonInline, Card } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, ChatFold, KindTile, Note } from '../../patterns'
import { undoErrorCode, type ConversationalAgentsClient } from '../conversational-agents/api'
import type { CreatedAgentResult } from './createdAgentResult'
import { useAgentConversationHost } from '../agent-conversation/host'
import { toast } from '../../patterns/toast'
import { reloadRail, sameOriginParent } from './railBridge'

type Phase = 'live' | 'undone' | 'gone'
type Failure = 'in-use' | 'expired' | 'failed' | null

const UNDO_WINDOW_MS = 24 * 60 * 60 * 1000

const announced = new Set<string>()

const IN_USE = 'The agent has been used since, so Undo left it alone. Delete it from its page.'
const EXPIRED = 'Undo is no longer available for this agent. Delete it from its page.'
const FAILED = 'Could not undo creating the agent. Try again, or delete it from its page.'
const UNDONE = 'Undone · the agent was deleted'
const GONE = 'No longer available'

const isPlainClick = (event: MouseEvent<HTMLAnchorElement>) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)

const failureOf = (error: unknown): Exclude<Failure, null> | 'gone' => {
  if (error instanceof ApiError && error.status === 404) return 'gone'
  const code = undoErrorCode(error)
  if (code === 'agent_in_use') return 'in-use'
  if (code === 'creation_not_undoable') return 'expired'
  return 'failed'
}

const withinUndoWindow = (madeAt: string | undefined) => {
  if (madeAt === undefined) return true
  const made = Date.parse(madeAt)
  return Number.isNaN(made) || Date.now() - made < UNDO_WINDOW_MS
}

const announcementOf = (phase: Phase, failure: Failure) => {
  if (phase === 'undone') return UNDONE
  if (phase === 'gone') return GONE
  if (failure === 'in-use') return IN_USE
  if (failure === 'expired') return EXPIRED
  if (failure === 'failed') return FAILED
  return ''
}

export const CreatedAgentLink = ({
  agent,
  client,
  madeAt,
  onTry,
  live = false,
}: {
  agent: CreatedAgentResult
  client?: ConversationalAgentsClient
  madeAt?: string
  onTry?: (text: string) => void
  live?: boolean
}) => {
  const queryClient = useQueryClient()
  const parent = sameOriginParent()
  const currentHost = useAgentConversationHost()
  const host = useRef(currentHost)
  host.current = currentHost
  const section = useRef<HTMLElement>(null)
  const settled = useRef(false)
  const bornLive = useRef(live)
  const [phase, setPhase] = useState<Phase>('live')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<Failure>(null)
  const [errorText, setErrorText] = useState('')
  const [held, setHeld] = useState(false)
  if (failure !== null && !held) setHeld(true)

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
    reloadRail()
    host.current?.onAgentCreated()
  }, [queryClient])

  useEffect(() => {
    if (!bornLive.current || announced.has(agent.agentId)) return
    announced.add(agent.agentId)
    refresh()
  }, [refresh, agent.agentId])

  useEffect(() => {
    if (!settled.current) return
    settled.current = false
    section.current?.focus()
  }, [phase, failure])

  const openInParent = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!parent || !isPlainClick(event)) return
    event.preventDefault()
    parent.location.assign(agent.href)
  }

  const undo = async () => {
    if (!client) return
    setBusy(true)
    setFailure(null)
    try {
      await client.undo(agent.agentId)
      settled.current = true
      host.current?.onAgentDeleted(agent.agentId)
      setPhase('undone')
      refresh()
    } catch (error) {
      const next = failureOf(error)
      settled.current = true
      if (next === 'gone') {
        setPhase('gone')
        refresh()
      } else {
        setErrorText(error instanceof Error ? error.message : String(error))
        setFailure(next)
        if (next === 'in-use')
          toast.info(`${agent.name} has been used since. Delete it from its panel instead.`)
      }
    } finally {
      setBusy(false)
    }
  }

  const offersUndo =
    phase === 'live' &&
    agent.undoAvailable &&
    client !== undefined &&
    withinUndoWindow(madeAt) &&
    failure !== 'in-use' &&
    failure !== 'expired'

  const name = <span className="tw:text-sm tw:font-medium tw:wrap-anywhere">{agent.name}</span>

  const view = (
    <section
      ref={section}
      tabIndex={-1}
      aria-label="Agent created in this conversation"
      className="tw:flex tw:flex-col tw:gap-2"
    >
      <span role="status" className="tw:sr-only">
        {announcementOf(phase, failure)}
      </span>
      {phase !== 'live' ? (
        <Card
          bordered
          padding="small"
          className="tw:flex-row tw:items-center tw:justify-start tw:gap-3 tw:text-left"
        >
          <KindTile kind="agent" size={28} />
          <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
            {name}
            <span className="tw:text-xs tw:text-muted-foreground">
              {phase === 'undone' ? UNDONE : GONE}
            </span>
          </span>
        </Card>
      ) : offersUndo ? (
        <Card
          bordered
          padding="small"
          className="tw:flex-row tw:items-center tw:justify-between tw:gap-3 tw:text-left"
        >
          <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-3">
            <KindTile kind="agent" size={28} />
            <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
              <span className="tw:text-sm tw:font-medium tw:wrap-anywhere">
                Created {agent.name}
              </span>
              <AppLink href={agent.href} onClick={openInParent} className="tw:text-xs">
                Open
              </AppLink>
            </span>
          </span>
          <span className="tw:flex tw:items-center tw:gap-3">
            {onTry && (
              <ButtonInline
                color="link"
                onClick={() => onTry(`Try ${agent.name} with one real question from its job.`)}
              >
                Try it
              </ButtonInline>
            )}
            <ButtonInline
              color="link"
              disabled={busy}
              title="Delete this agent. Works for 24 hours, until someone writes to it or it runs."
              onClick={() => void undo()}
            >
              Undo
            </ButtonInline>
          </span>
        </Card>
      ) : (
        <Card
          asChild
          bordered
          padding="small"
          className="card-lift tw:flex-row tw:items-center tw:justify-start tw:gap-3 tw:text-left"
        >
          <AppLink href={agent.href} onClick={openInParent}>
            <KindTile kind="agent" size={28} />
            <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
              {name}
              <span className="tw:text-xs tw:text-muted-foreground">
                Open the agent’s conversation
              </span>
            </span>
          </AppLink>
        </Card>
      )}
      {failure === 'in-use' && <Note tone="neutral">{IN_USE}</Note>}
      {failure === 'expired' && <Note tone="neutral">{EXPIRED}</Note>}
      {failure === 'failed' && (
        <Note
          tone="neutral"
          icon="danger"
          actions={[{ label: 'Retry', onClick: () => void undo() }]}
          details={{ summary: 'Technical details', body: errorText }}
        >
          {FAILED}
        </Note>
      )}
    </section>
  )
  if (held || failure !== null) return view
  return (
    <ChatFold
      summary={
        <>
          <KindTile kind="agent" size={18} />
          <span>
            {phase === 'live'
              ? `Created ${agent.name}`
              : `${agent.name}: ${phase === 'undone' ? UNDONE : GONE}`}
          </span>
        </>
      }
    >
      {view}
    </ChatFold>
  )
}
