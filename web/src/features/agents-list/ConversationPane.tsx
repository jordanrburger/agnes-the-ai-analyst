import { Button } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'
import { StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useLookNext } from '../../patterns/look'
import type { ScheduleRow } from '../agent-schedules/types'
import type { TopicItem } from '../agent-conversation/model'
import type { AgentIndexRow } from './model'
import {
  AGENT_CONTEXT_MESSAGE,
  DELETE_MESSAGE,
  LIST_SHOWN_MESSAGE,
  DUPLICATE_MESSAGE,
  HEADER_SHOWN_MESSAGE,
  OPEN_AGENT_EVENT,
  OPEN_SESSION_EVENT,
  PANEL_FOCUS_MESSAGE,
  PREFETCH_HOVER_MS,
  PREFETCH_MESSAGE,
  RUN_DETAILS_MESSAGE,
  SAVE_TEMPLATE_MESSAGE,
  SCHEDULES_CHANGED_MESSAGE,
  LOOK_MESSAGE,
  SESSION_MESSAGE,
  SHARE_MESSAGE,
  SHOW_RUN_MESSAGE,
} from '../agent-conversation/model'
import { FramedPage } from '../notifications/FramedPage'

const PANEL_MESSAGE = 'agnes:agent-panel'
const PANEL_STATE_MESSAGE = 'agnes:agent-panel-state'
const PANEL_READY_MESSAGE = 'agnes:agent-panel-ready'
const COVER_MAX_MS = 6000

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
  sessionIsTopic = false,
  context,
  question,
  fullScreen,
  panelOpen,
  onPanel,
  onClose,
  show = null,
  onRunDetails,
  onSession,
  onSaveTemplate,
  onChangeLook,
  onShare,
  onDuplicate,
  onDelete,
  onSchedulesChanged,
}: {
  agentId: string
  agentName: string
  agentAliases?: string[]
  sessionId?: string
  sessionIsTopic?: boolean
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
  onSaveTemplate?: () => void
  onChangeLook?: () => void
  onShare?: () => void
  onDuplicate?: () => void
  onDelete?: () => void
  onSchedulesChanged?: () => void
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
    const target = frameWindow.current as Window | null
    if (target && !unavailable) {
      target.postMessage(
        sessionId
          ? { type: OPEN_SESSION_EVENT, sessionId, agentId, topic: sessionIsTopic }
          : { type: OPEN_AGENT_EVENT, agentRef: agentId },
        window.location.origin,
      )
      return
    }
    frameWindow.current = null
    setUnavailable(false)
    setFrame((current) => ({ src: conversationSrc(agentId, sessionId), epoch: current.epoch + 1 }))
  }, [agentId, sessionId, sessionIsTopic, unavailable])

  useEffect(() => {
    let timer: number | null = null
    const cancel = () => {
      if (timer !== null) window.clearTimeout(timer)
      timer = null
    }
    const schedule = (event: Event) => {
      if (event instanceof PointerEvent && event.pointerType === 'touch') return
      const row = (event.target as Element | null)?.closest?.('[data-agent-row]')
      const id = row?.getAttribute('data-agent-row')
      cancel()
      if (!id || id === agentId || aliasesRef.current.includes(id)) return
      timer = window.setTimeout(() => {
        timer = null
        ;(frameWindow.current as Window | null)?.postMessage(
          { type: PREFETCH_MESSAGE, agentId: id },
          window.location.origin,
        )
      }, PREFETCH_HOVER_MS)
    }
    document.addEventListener('pointerover', schedule)
    document.addEventListener('focusin', schedule)
    document.addEventListener('pointerout', cancel)
    document.addEventListener('focusout', cancel)
    return () => {
      cancel()
      document.removeEventListener('pointerover', schedule)
      document.removeEventListener('focusin', schedule)
      document.removeEventListener('pointerout', cancel)
      document.removeEventListener('focusout', cancel)
    }
  }, [agentId])

  const tell = useCallback((target: MessageEventSource | null, open: boolean) => {
    ;(target as Window | null)?.postMessage(
      { type: PANEL_STATE_MESSAGE, open },
      window.location.origin,
    )
  }, [])

  useEffect(() => tell(frameWindow.current, panelOpen), [panelOpen, tell])
  useEffect(() => {
    ;(frameWindow.current as Window | null)?.postMessage(
      { type: LIST_SHOWN_MESSAGE, shown: !fullScreen },
      window.location.origin,
    )
  }, [fullScreen])

  const root = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(panelOpen)
  useEffect(() => {
    const closed = wasOpen.current && !panelOpen
    wasOpen.current = panelOpen
    if (!closed) return
    const active = document.activeElement
    if (active && active !== document.body) return
    const target = frameWindow.current as Window | null
    const iframe = root.current?.querySelector('iframe')
    if (target && iframe) {
      iframe.focus()
      target.postMessage({ type: PANEL_FOCUS_MESSAGE }, window.location.origin)
    } else {
      document.querySelector<HTMLElement>(`[data-agent-row="${CSS.escape(agentId)}"]`)?.focus()
    }
  }, [panelOpen, agentId])

  const showRef = useRef(show)
  const showRun = useCallback((target: MessageEventSource | null, id: string) => {
    const frame = (target as Window | null) ?? root.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: SHOW_RUN_MESSAGE, runId: id }, window.location.origin)
  }, [])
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
        ;(source as Window | null)?.postMessage(
          { type: LIST_SHOWN_MESSAGE, shown: !fullScreen },
          window.location.origin,
        )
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
          onSession?.(reported, pinned)
        }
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
      } else if (message.type === PANEL_MESSAGE) {
        const open = message.open
        if (open === 'toggle' || typeof open === 'boolean') onPanel(open)
      }
    },
    [
      agentId,
      fullScreen,
      onDelete,
      onDuplicate,
      onPanel,
      onSchedulesChanged,
      onRunDetails,
      onSaveTemplate,
      onChangeLook,
      onSession,
      onShare,
      panelOpen,
      sendContext,
      showRun,
      tell,
    ],
  )

  const lookNext = useLookNext()
  const coverAgent = context?.agent
  const cover = !headerShown && coverAgent && !coverAgent.is_default ? coverAgent : null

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
          {cover ? (
            <div className="agents-conversation__cover" aria-hidden>
              <div className="agents-conversation__cover-head">
                <AgentAvatar
                  seed={cover.id}
                  kind="named"
                  size={40}
                  look={cover.avatar}
                  flat={cover.status === 'draft'}
                  outline={cover.status === 'draft'}
                />
                <p className="agents-conversation__cover-name">{agentName}</p>
              </div>
              <div className="agents-conversation__cover-body">
                <StateView state="loading" message="Opening the conversation" />
              </div>
            </div>
          ) : null}
        </div>
      )}
    </div>
  )
}
