import { Button } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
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
import { claimNewChatDraft } from '../chat/useComposerDraft'

const PANEL_MESSAGE = 'agnes:agent-panel'
const PANEL_STATE_MESSAGE = 'agnes:agent-panel-state'
const PANEL_READY_MESSAGE = 'agnes:agent-panel-ready'
const COVER_MAX_MS = 6000
const FOCUS_SETTLE_MS = 600
const MAX_FRAMES = 2
const REPLAYED = [SESSION_MESSAGE, ARTIFACTS_MESSAGE, CONNECTION_AVAILABLE_MESSAGE] as const

type FrameMessage = { message: Record<string, unknown>; source: MessageEventSource | null }

interface KeptConversation {
  key: string
  src: string
  used: number
  openedAt: number
  headerShown: boolean
  unavailable: boolean
}

interface FrameStore {
  count: number
  windows: Map<string, MessageEventSource | null>
  identities: Map<string, string>
  replays: Map<string, Map<string, FrameMessage>>
}

const keepFrame = (store: FrameStore, src: string): KeptConversation => {
  store.count += 1
  return {
    key: `conversation-${store.count}`,
    src,
    used: store.count,
    openedAt: Date.now(),
    headerShown: false,
    unavailable: false,
  }
}

const forgetFrame = (store: FrameStore, key: string) => {
  store.windows.delete(key)
  store.identities.delete(key)
  store.replays.delete(key)
}

const windowOf = (store: FrameStore, key: string): Window | null =>
  (store.windows.get(key) as Window | null | undefined) ?? null

const sameConversation = (
  identity: string | undefined,
  agentId: string,
  sessionId: string | undefined,
  aliases: readonly string[],
): boolean => {
  if (identity === undefined) return false
  const [agent = '', ...session] = identity.split(':')
  return (agent === agentId || aliases.includes(agent)) && session.join(':') === (sessionId ?? '')
}

function KeptFrame({
  frameKey,
  src,
  title,
  active,
  boxRef,
  onFrameMessage,
  onFrameUnavailable,
}: {
  frameKey: string
  src: string
  title: string
  active: boolean
  boxRef?: RefObject<HTMLDivElement | null>
  onFrameMessage: (
    key: string,
    message: Record<string, unknown>,
    source: MessageEventSource | null,
  ) => void
  onFrameUnavailable: (key: string) => void
}) {
  const ignore = useCallback(() => undefined, [])
  const onMessage = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) =>
      onFrameMessage(frameKey, message, source),
    [frameKey, onFrameMessage],
  )
  const onUnavailable = useCallback(
    () => onFrameUnavailable(frameKey),
    [frameKey, onFrameUnavailable],
  )
  return (
    <div
      ref={boxRef}
      className={
        active
          ? 'agents-conversation__frame'
          : 'agents-conversation__frame agents-conversation__frame--kept'
      }
      inert={!active}
    >
      <FramedPage
        src={src}
        title={title}
        onLocation={ignore}
        onEscape={ignore}
        onUnavailable={onUnavailable}
        onMessage={onMessage}
      />
    </div>
  )
}

export function conversationSrc(agentId: string, sessionId?: string, question?: string): string {
  const params = new URLSearchParams({ agent: agentId })
  if (sessionId) params.set('session', sessionId)
  if (question) params.set('q', question)
  params.set('embedded', '1')
  return `/chat?${params.toString()}`
}

const openingSrc = (
  agentId: string,
  sessionId: string | undefined,
  question: string | undefined,
  main: string | undefined,
  email: string | undefined,
): string => {
  const known = sessionId ?? (question ? undefined : main)
  if (!sessionId && known && email) claimNewChatDraft(email, known)
  return conversationSrc(agentId, known, question)
}

export function ConversationPane({
  agentId,
  agentName,
  agentAliases = [],
  sessionId,
  mainSessionId,
  viewerEmail,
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
  mainSessionId?: string
  viewerEmail?: string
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
  const store = useRef<FrameStore>({
    count: 0,
    windows: new Map(),
    identities: new Map(),
    replays: new Map(),
  })
  const [pane, setPane] = useState(() => {
    const first = keepFrame(
      store.current,
      openingSrc(agentId, sessionId, question, mainSessionId, viewerEmail),
    )
    store.current.identities.set(first.key, `${agentId}:${sessionId ?? ''}`)
    return { frames: [first], active: first.key }
  })
  const framesRef = useRef(pane.frames)
  framesRef.current = pane.frames
  const activeKey = useRef(pane.active)
  const aliasesRef = useRef(agentAliases)
  aliasesRef.current = agentAliases
  const mainSessionRef = useRef(mainSessionId)
  mainSessionRef.current = mainSessionId
  const emailRef = useRef(viewerEmail)
  emailRef.current = viewerEmail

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

  useLayoutEffect(() => {
    const ids = store.current.identities
    const next = `${agentId}:${sessionId ?? ''}`
    const current = activeKey.current
    const aliases = aliasesRef.current
    if (sameConversation(ids.get(current), agentId, sessionId, aliases)) {
      ids.set(current, next)
      return
    }
    const frames = framesRef.current
    const kept = frames.find(
      (f) =>
        f.key !== current &&
        !f.unavailable &&
        sameConversation(ids.get(f.key), agentId, sessionId, aliases),
    )
    let target: KeptConversation
    if (kept) {
      store.current.count += 1
      target = { ...kept, used: store.current.count }
    } else {
      target = keepFrame(
        store.current,
        openingSrc(agentId, sessionId, undefined, mainSessionRef.current, emailRef.current),
      )
    }
    ids.set(target.key, next)
    activeKey.current = target.key
    const others = frames
      .filter((f) => f.key !== target.key && !(f.key === current && f.unavailable))
      .sort((a, b) => b.used - a.used)
    const dropped = new Set([
      ...others.slice(MAX_FRAMES - 1).map((f) => f.key),
      ...frames.filter((f) => f.key === current && f.unavailable).map((f) => f.key),
    ])
    for (const key of dropped) forgetFrame(store.current, key)
    setPane((pending) => ({
      frames: (kept
        ? pending.frames.map((f) => (f.key === target.key ? { ...f, used: target.used } : f))
        : [...pending.frames, target]
      ).filter((f) => !dropped.has(f.key)),
      active: target.key,
    }))
  }, [agentId, sessionId])

  useEffect(() => {
    sendContext(windowOf(store.current, activeKey.current))
  }, [context?.agent, context?.schedules, context?.topics?.items, sendContext])

  const tell = useCallback((target: MessageEventSource | null, open: boolean) => {
    ;(target as Window | null)?.postMessage(
      { type: PANEL_STATE_MESSAGE, open },
      window.location.origin,
    )
  }, [])

  useEffect(() => tell(windowOf(store.current, activeKey.current), panelOpen), [panelOpen, tell])

  const activeBox = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(panelOpen)
  useEffect(() => {
    const closed = wasOpen.current && !panelOpen
    wasOpen.current = panelOpen
    if (!closed) return
    const target = windowOf(store.current, activeKey.current)
    const iframe = activeBox.current?.querySelector('iframe') ?? null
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
    const frame =
      (target as Window | null) ?? activeBox.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: SHOW_RUN_MESSAGE, runId: id }, window.location.origin)
  }, [])
  useEffect(() => {
    if (!fileAction) return
    const frame =
      windowOf(store.current, activeKey.current) ??
      activeBox.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: FILE_ACTION_MESSAGE, ...fileAction.request }, window.location.origin)
  }, [fileAction])
  useEffect(() => {
    if (connectionPick === 0) return
    const frame =
      windowOf(store.current, activeKey.current) ??
      activeBox.current?.querySelector('iframe')?.contentWindow
    frame?.postMessage({ type: CONNECTION_PICK_MESSAGE }, window.location.origin)
  }, [connectionPick])
  useEffect(() => {
    showRef.current = show
    if (show) showRun(windowOf(store.current, activeKey.current), show.id)
  }, [show, showRun])

  const onMessage = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (message.type === PANEL_READY_MESSAGE) {
        sendContext(source)
        tell(source, panelOpen)
        if (showRef.current) showRun(source, showRef.current.id)
      } else if (message.type === RUN_DETAILS_MESSAGE) {
        if (typeof message.runId === 'string' && message.runId)
          onRunDetails?.(message.runId, message.inChat === true)
      } else if (message.type === SESSION_MESSAGE) {
        if (message.agentId === agentId) {
          const reported = typeof message.sessionId === 'string' ? message.sessionId : null
          const pinned = message.pinned === true
          store.current.identities.set(
            activeKey.current,
            `${agentId}:${pinned ? (reported ?? '') : ''}`,
          )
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
  const onMessageRef = useRef(onMessage)
  onMessageRef.current = onMessage
  const panelOpenRef = useRef(panelOpen)
  panelOpenRef.current = panelOpen

  const markShown = useCallback((key: string) => {
    setPane((current) =>
      current.frames.some((f) => f.key === key && !f.headerShown)
        ? {
            ...current,
            frames: current.frames.map((f) => (f.key === key ? { ...f, headerShown: true } : f)),
          }
        : current,
    )
  }, [])

  const onFrameMessage = useCallback(
    (key: string, message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (message.type === PANEL_READY_MESSAGE) store.current.windows.set(key, source)
      if (message.type === HEADER_SHOWN_MESSAGE) {
        markShown(key)
        return
      }
      if (REPLAYED.some((type) => type === message.type)) {
        const stored = store.current.replays.get(key) ?? new Map<string, FrameMessage>()
        stored.set(String(message.type), { message, source })
        store.current.replays.set(key, stored)
      }
      if (key === activeKey.current) onMessageRef.current(message, source)
    },
    [markShown],
  )

  const onFrameUnavailable = useCallback((key: string) => {
    if (key === activeKey.current) {
      setPane((current) => ({
        ...current,
        frames: current.frames.map((f) => (f.key === key ? { ...f, unavailable: true } : f)),
      }))
      return
    }
    forgetFrame(store.current, key)
    setPane((current) => ({ ...current, frames: current.frames.filter((f) => f.key !== key) }))
  }, [])

  useEffect(() => {
    const target = windowOf(store.current, pane.active)
    if (!target) return
    sendContext(target)
    tell(target, panelOpenRef.current)
    const stored = store.current.replays.get(pane.active)
    for (const type of REPLAYED) {
      const kept = stored?.get(type)
      if (kept) onMessageRef.current(kept.message, kept.source)
    }
  }, [pane.active, sendContext, tell])

  const active = pane.frames.find((f) => f.key === pane.active)
  const activeShown = active?.headerShown ?? true
  const activeOpenedAt = active?.openedAt ?? 0
  useEffect(() => {
    if (activeShown) return
    const key = pane.active
    const timer = window.setTimeout(
      () => markShown(key),
      Math.max(0, COVER_MAX_MS - (Date.now() - activeOpenedAt)),
    )
    return () => window.clearTimeout(timer)
  }, [pane.active, activeShown, activeOpenedAt, markShown])

  const lookNext = useLookNext()
  const covered =
    lookNext &&
    active !== undefined &&
    !active.unavailable &&
    !active.headerShown &&
    context?.agent !== undefined &&
    !context.agent.is_default
  const title = agentName ? `Conversation with ${agentName}` : 'Conversation'

  return (
    <div className="agent-detail agents-conversation" data-pane="conversation">
      {fullScreen ? (
        <div className="agent-detail__back">
          <Button variant="invisible" size="small" onClick={onClose}>
            <ChevronLeftIcon aria-hidden size={18} />
            Agents
          </Button>
        </div>
      ) : null}
      {active?.unavailable ? (
        <StateView state="failed" message="This conversation could not be opened here." />
      ) : null}
      <div className="agents-conversation__stack">
        {pane.frames.map((f) =>
          f.unavailable ? null : (
            <KeptFrame
              key={f.key}
              frameKey={f.key}
              src={f.src}
              title={f.key === pane.active ? title : 'Conversation'}
              active={f.key === pane.active}
              boxRef={f.key === pane.active ? activeBox : undefined}
              onFrameMessage={onFrameMessage}
              onFrameUnavailable={onFrameUnavailable}
            />
          ),
        )}
        {covered ? <div className="agents-conversation__cover" aria-hidden /> : null}
      </div>
    </div>
  )
}
