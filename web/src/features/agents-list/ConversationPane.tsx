import { Button } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'
import { StateView } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import type { ScheduleRow } from '../agent-schedules/types'
import type { TopicItem } from '../agent-conversation/model'
import type { AgentIndexRow } from './model'
import {
  AGENT_CONTEXT_MESSAGE,
  AGENT_CREATED_MESSAGE,
  AGENT_DELETED_MESSAGE,
  DELETE_MESSAGE,
  DUPLICATE_MESSAGE,
  HEADER_SHOWN_MESSAGE,
  PANEL_FOCUS_MESSAGE,
  RUN_DETAILS_MESSAGE,
  SAVE_TEMPLATE_MESSAGE,
  SCHEDULES_CHANGED_MESSAGE,
  LOOK_MESSAGE,
  SESSION_MESSAGE,
  ARTIFACTS_MESSAGE,
  FILE_ACTION_MESSAGE,
  CONNECTION_PICK_MESSAGE,
  CONNECTIONS_CHANGED_MESSAGE,
  CONNECTION_AVAILABLE_MESSAGE,
  panelConversationOf,
  type PanelConversation,
  type PanelFileAction,
  SHARE_MESSAGE,
  SHOW_RUN_MESSAGE,
} from '../agent-conversation/model'
import { FramedPage } from '../notifications/FramedPage'

const PANEL_MESSAGE = 'agnes:agent-panel'
const PANEL_STATE_MESSAGE = 'agnes:agent-panel-state'
const PANEL_READY_MESSAGE = 'agnes:agent-panel-ready'
const COVER_MAX_MS = 6000
const FOCUS_SETTLE_MS = 600

export function conversationSrc(agentId: string, sessionId?: string, question?: string): string {
  const params = new URLSearchParams({ agent: agentId })
  if (sessionId) params.set('session', sessionId)
  if (question) params.set('q', question)
  params.set('embedded', '1')
  return `/chat?${params.toString()}`
}

export function ConversationPane({
  agentId,
  agentName,
  agentAliases = [],
  sessionId,
  context,
  question,
  fullScreen,
  panelOpen,
  onPanel,
  onClose,
  show = null,
  onRunDetails,
  onSession,
  onArtifacts,
  fileAction = null,
  connectionPick = 0,
  onConnectionsChanged,
  onConnectionAvailable,
  onSaveTemplate,
  onChangeLook,
  onShare,
  onDuplicate,
  onDelete,
  onSchedulesChanged,
  onAgentCreated,
  onAgentDeleted,
}: {
  agentId: string
  agentName: string
  agentAliases?: string[]
  sessionId?: string
  context?: {
    agent: AgentIndexRow
    schedules: ScheduleRow[]
    topics?: { managed: boolean; items: TopicItem[] | null | undefined }
  }
  question?: string
  fullScreen: boolean
  panelOpen: boolean
  onPanel: (open: boolean | 'toggle') => void
  onClose: () => void
  show?: { id: string; n: number } | null
  onRunDetails?: (runId: string, inChat: boolean) => void
  onSession?: (sessionId: string | null, pinned: boolean) => void
  onArtifacts?: (conversation: PanelConversation) => void
  fileAction?: { n: number; request: PanelFileAction } | null
  connectionPick?: number
  onConnectionsChanged?: () => void
  onConnectionAvailable?: (available: boolean) => void
  onSaveTemplate?: () => void
  onChangeLook?: () => void
  onShare?: () => void
  onDuplicate?: () => void
  onDelete?: () => void
  onSchedulesChanged?: () => void
  onAgentCreated?: () => void
  onAgentDeleted?: (agentId: string) => void
}) {
  const [unavailable, setUnavailable] = useState(false)
  const [frame, setFrame] = useState(() => ({
    src: conversationSrc(agentId, sessionId, question),
    epoch: 0,
  }))
  const ignore = useCallback(() => undefined, [])
  const [headerShown, setHeaderShown] = useState(false)
  useEffect(() => {
    setHeaderShown(false)
    const timer = window.setTimeout(() => setHeaderShown(true), COVER_MAX_MS)
    return () => window.clearTimeout(timer)
  }, [frame.epoch])
  const frameWindow = useRef<MessageEventSource | null>(null)
  const aliasesRef = useRef(agentAliases)
  aliasesRef.current = agentAliases
  const shown = useRef(`${agentId}:${sessionId ?? ''}`)

  const contextRef = useRef(context)
  contextRef.current = context
  const sendContext = useCallback((target: MessageEventSource | null) => {
    const current = contextRef.current
    if (!current) return
    ;(target as Window | null)?.postMessage(
      {
        type: AGENT_CONTEXT_MESSAGE,
        agent: current.agent,
        schedules: current.schedules,
        topicsManaged: current.topics?.managed === true,
        topics: current.topics?.items,
      },
      window.location.origin,
    )
  }, [])
  useEffect(() => {
    sendContext(frameWindow.current)
  }, [context?.agent, context?.schedules, context?.topics?.items, sendContext])

  useEffect(() => {
    const next = `${agentId}:${sessionId ?? ''}`
    if (shown.current === next) return
    const [shownAgent, ...shownSession] = shown.current.split(':')
    const sameAgent = shownAgent !== agentId && aliasesRef.current.includes(shownAgent ?? '')
    shown.current = next
    if (sameAgent && shownSession.join(':') === (sessionId ?? '')) return
    frameWindow.current = null
    setUnavailable(false)
    setFrame((current) => ({ src: conversationSrc(agentId, sessionId), epoch: current.epoch + 1 }))
  }, [agentId, sessionId])

  const tell = useCallback((target: MessageEventSource | null, open: boolean) => {
    ;(target as Window | null)?.postMessage(
      { type: PANEL_STATE_MESSAGE, open },
      window.location.origin,
    )
  }, [])

  useEffect(() => tell(frameWindow.current, panelOpen), [panelOpen, tell])

  const root = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(panelOpen)
  useEffect(() => {
    const closed = wasOpen.current && !panelOpen
    wasOpen.current = panelOpen
    if (!closed) return
    const target = frameWindow.current as Window | null
    const iframe = root.current?.querySelector('iframe')
    const settled = () => {
      const active = document.activeElement
      return !active || active === document.body || active === iframe
    }
    if (!target || !iframe) {
      if (settled())
        document.querySelector<HTMLElement>(`[data-agent-row="${CSS.escape(agentId)}"]`)?.focus()
      return
    }
    let timer = 0
    const stop = () => {
      window.clearTimeout(timer)
      iframe.removeEventListener('focus', handBack)
    }
    const handBack = () => {
      stop()
      iframe.focus()
      target.postMessage({ type: PANEL_FOCUS_MESSAGE }, window.location.origin)
    }
    if (settled()) {
      handBack()
      return
    }
    timer = window.setTimeout(() => {
      if (settled()) handBack()
      else stop()
    }, FOCUS_SETTLE_MS)
    iframe.addEventListener('focus', handBack)
    return stop
  }, [panelOpen, agentId])

  const missedSession = useRef<{ sessionId: string | null; pinned: boolean } | null>(null)
  useEffect(() => {
    const missed = missedSession.current
    if (!onSession || !missed) return
    missedSession.current = null
    onSession(missed.sessionId, missed.pinned)
  }, [onSession])

  const showRef = useRef(show)
  const showRun = useCallback((target: MessageEventSource | null, id: string) => {
    const frame = (target as Window | null) ?? root.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: SHOW_RUN_MESSAGE, runId: id }, window.location.origin)
  }, [])
  useEffect(() => {
    if (!fileAction) return
    const frame =
      (frameWindow.current as Window | null) ?? root.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: FILE_ACTION_MESSAGE, ...fileAction.request }, window.location.origin)
  }, [fileAction])
  useEffect(() => {
    if (connectionPick === 0) return
    const frame =
      (frameWindow.current as Window | null) ?? root.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: CONNECTION_PICK_MESSAGE }, window.location.origin)
  }, [connectionPick])
  useEffect(() => {
    showRef.current = show
    if (show) showRun(frameWindow.current, show.id)
  }, [show, showRun])

  const onMessage = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (message.type === PANEL_READY_MESSAGE) {
        frameWindow.current = source
        sendContext(source)
        tell(source, panelOpen)
        if (showRef.current) showRun(source, showRef.current.id)
      } else if (message.type === HEADER_SHOWN_MESSAGE) {
        setHeaderShown(true)
      } else if (message.type === RUN_DETAILS_MESSAGE) {
        if (typeof message.runId === 'string' && message.runId)
          onRunDetails?.(message.runId, message.inChat === true)
      } else if (message.type === SESSION_MESSAGE) {
        if (message.agentId === agentId) {
          const reported = typeof message.sessionId === 'string' ? message.sessionId : null
          const pinned = message.pinned === true
          shown.current = `${agentId}:${pinned ? (reported ?? '') : ''}`
          sendContext(source)
          if (onSession) onSession(reported, pinned)
          else missedSession.current = { sessionId: reported, pinned }
        }
      } else if (message.type === ARTIFACTS_MESSAGE) {
        if (message.agentId === agentId) onArtifacts?.(panelConversationOf(message))
      } else if (message.type === SAVE_TEMPLATE_MESSAGE) {
        if (message.agentId === agentId) onSaveTemplate?.()
      } else if (message.type === LOOK_MESSAGE) {
        if (message.agentId === agentId) onChangeLook?.()
      } else if (message.type === SHARE_MESSAGE) {
        if (message.agentId === agentId) onShare?.()
      } else if (message.type === DUPLICATE_MESSAGE) {
        if (message.agentId === agentId) onDuplicate?.()
      } else if (message.type === DELETE_MESSAGE) {
        if (message.agentId === agentId) onDelete?.()
      } else if (message.type === SCHEDULES_CHANGED_MESSAGE) {
        if (message.agentId === agentId) onSchedulesChanged?.()
      } else if (message.type === CONNECTION_AVAILABLE_MESSAGE) {
        if (message.agentId === agentId) onConnectionAvailable?.(message.available === true)
      } else if (message.type === CONNECTIONS_CHANGED_MESSAGE) {
        if (message.agentId === agentId) onConnectionsChanged?.()
      } else if (message.type === AGENT_CREATED_MESSAGE) {
        onAgentCreated?.()
      } else if (message.type === AGENT_DELETED_MESSAGE) {
        if (typeof message.agentId === 'string') onAgentDeleted?.(message.agentId)
      } else if (message.type === PANEL_MESSAGE) {
        const open = message.open
        if (open === 'toggle' || typeof open === 'boolean') onPanel(open)
      }
    },
    [
      agentId,
      onDelete,
      onDuplicate,
      onPanel,
      onSchedulesChanged,
      onAgentCreated,
      onAgentDeleted,
      onConnectionsChanged,
      onConnectionAvailable,
      onRunDetails,
      onSaveTemplate,
      onChangeLook,
      onSession,
      onArtifacts,
      onShare,
      panelOpen,
      sendContext,
      showRun,
      tell,
    ],
  )

  const lookNext = useLookNext()
  const covered = !headerShown && context?.agent !== undefined && !context.agent.is_default

  return (
    <div ref={root} className="agent-detail agents-conversation" data-pane="conversation">
      {fullScreen ? (
        <div className="agent-detail__back">
          <Button variant="invisible" size="small" onClick={onClose}>
            <ChevronLeftIcon aria-hidden size={18} />
            Agents
          </Button>
        </div>
      ) : null}
      {unavailable ? (
        <StateView state="failed" message="This conversation could not be opened here." />
      ) : !lookNext ? (
        <FramedPage
          key={frame.epoch}
          src={frame.src}
          title={agentName ? `Conversation with ${agentName}` : 'Conversation'}
          onLocation={ignore}
          onEscape={ignore}
          onUnavailable={() => setUnavailable(true)}
          onMessage={onMessage}
        />
      ) : (
        <div className="agents-conversation__frame">
          <FramedPage
            key={frame.epoch}
            src={frame.src}
            title={agentName ? `Conversation with ${agentName}` : 'Conversation'}
            onLocation={ignore}
            onEscape={ignore}
            onUnavailable={() => setUnavailable(true)}
            onMessage={onMessage}
          />
          {covered ? <div className="agents-conversation__cover" aria-hidden /> : null}
        </div>
      )}
    </div>
  )
}
