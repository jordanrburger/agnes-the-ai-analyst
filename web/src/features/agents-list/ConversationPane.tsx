import { Button } from '@keboola/design'
import {
  lazy,
  memo,
  useCallback,
  Suspense,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentConversationHost, AgentMenuActions } from '../agent-conversation/host'
import type { PanelConversation, PanelFileAction } from '../agent-conversation/model'
import type { ScheduleHint } from './revealHints'
import { AGENT_PANEL_TOGGLE } from '../chat/AgentPanelButton'
import { BackToAgents } from '../chat/ThreadHeader'
import { StateView } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { DISCARD_EDITS } from './unsavedEdits'
import type { AgentIndexRow } from './model'
import { ConversationSkeleton, headerMetaFor, rememberHeaderMeta } from './skeletons'

const loadAgentChat = () => import('./AgentChat')
const REVEAL_HOLD_MS = 10_000
const VEIL_DELAY_MS = 160
const VEIL_MIN_MS = 360
const AgentChat = lazy(() => loadAgentChat().then((module) => ({ default: module.AgentChat })))

export const preloadAgentChat = () => {
  void loadAgentChat()
}

const FOCUS_SETTLE_MS = 600
const MAX_KEPT = 4
const NO_SCHEDULES: readonly ScheduleRow[] = []

export interface ConversationContext {
  agent: AgentIndexRow
  schedules: readonly ScheduleRow[]
  scheduleHint?: ScheduleHint | null
  topicsVersion: number
  schedulesReady?: boolean
}

type FileRequest = { n: number; request: PanelFileAction }

export interface ConversationPaneProps {
  api: ApiClient
  bootstrap: Bootstrap
  agentId: string
  agentName: string
  agentAliases?: string[]
  chatOff?: boolean
  keepsConversation?: (search: object) => boolean
  sessionId?: string
  mainSessionId?: string
  context?: ConversationContext
  question?: string
  fullScreen: boolean
  panelOpen: boolean
  onPanel: (open: boolean | 'toggle') => void
  onClose: () => void
  show?: { id: string; n: number } | null
  onRunDetails?: (runId: string, inChat: boolean) => void
  onSession?: (sessionId: string | null, pinned: boolean, picked?: boolean) => void
  onArtifacts?: (conversation: PanelConversation) => void
  onHistoryPainted?: () => void
  onRevealed?: () => void
  fileAction?: FileRequest | null
  connectionPick?: number
  onConnectionsChanged?: () => void
  onConnectionAvailable?: (available: boolean) => void
  onSaveTemplate?: () => void
  onChangeLook?: () => void
  onShare?: () => void
  onDuplicate?: () => void
  onDelete?: () => void
  onListing?: () => void
  onSchedulesChanged?: () => void
  onMarkHandled?: (schedule: ScheduleRow) => void
  onAgentCreated?: () => void
  onAgentDeleted?: (agentId: string) => void
  coldStart?: boolean
}

interface Kept {
  key: string
  agentRef: string
  startSession: string | null
  question?: string
  used: number
}

interface Replay {
  session?: { sessionId: string | null; pinned: boolean; picked?: boolean }
  artifacts?: PanelConversation
  connection?: { agentId: string; available: boolean }
}

interface PaneLink {
  panel: (key: string, open: boolean | 'toggle') => void
  runDetails: (key: string, runId: string, inChat: boolean) => void
  session: (key: string, sessionId: string | null, pinned: boolean, picked?: boolean) => void
  artifacts: (key: string, conversation: PanelConversation) => void
  painted: (key: string) => void
  revealed: (key: string) => void
  connectionAvailable: (key: string, agentId: string, available: boolean) => void
  connectionsChanged: (key: string, agentId: string | null) => void
  schedulesChanged: (key: string, agentId: string) => void
  markHandled: (key: string, schedule: ScheduleRow) => void
  agentCreated: (key: string) => void
  agentDeleted: (key: string, agentId: string) => void
  unsaved: (key: string, unsaved: boolean) => void
}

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

const KeptConversation = memo(function KeptConversation({
  api,
  bootstrap,
  entry,
  active,
  title,
  view,
  panelOpen,
  showRun,
  fileAction,
  connectionPick,
  actions,
  link,
  onBack,
  coldStart,
  behind,
  onShown,
  boxRef,
}: {
  api: ApiClient
  bootstrap: Bootstrap
  entry: Kept
  active: boolean
  title: string
  view: ConversationContext | null
  panelOpen: boolean
  showRun: { id: string; n: number } | null
  fileAction: FileRequest | null
  connectionPick: { n: number } | null
  actions: AgentMenuActions
  link: PaneLink
  onBack?: () => void
  coldStart: boolean
  behind: boolean
  onShown: (key: string) => void
  boxRef?: RefObject<HTMLDivElement | null>
}) {
  const { key } = entry
  const [painted, setPainted] = useState(false)
  const [revealed, setRevealed] = useState(false)
  const known = view?.agent != null && view.schedulesReady !== false
  const [veiled, setVeiled] = useState(coldStart)
  useEffect(() => {
    if (revealed || veiled) return
    const timer = window.setTimeout(() => setVeiled(true), VEIL_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [revealed, veiled])
  const frameRef = useRef<HTMLDivElement | null>(null)
  const agentId = view?.agent?.id ?? null
  const ready = painted && known
  const [veiledAt, setVeiledAt] = useState<number | null>(null)
  useEffect(() => {
    if (veiled && veiledAt === null && !revealed) setVeiledAt(Date.now())
  }, [veiled, veiledAt, revealed])
  useEffect(() => {
    if (revealed || !ready) return
    const wait = veiledAt === null || coldStart ? 0 : veiledAt + VEIL_MIN_MS - Date.now()
    if (wait <= 0) {
      setRevealed(true)
      return
    }
    const timer = window.setTimeout(() => setRevealed(true), wait)
    return () => window.clearTimeout(timer)
  }, [revealed, ready, veiledAt, coldStart])
  useEffect(() => {
    if (!revealed || !ready || !active) return
    const has = frameRef.current?.querySelector('.chat-thread-header__sub') != null
    rememberHeaderMeta([entry.agentRef, ...(agentId ? [agentId] : [])], has)
  }, [revealed, ready, active, entry.agentRef, agentId])
  useEffect(() => {
    if (revealed) link.revealed(key)
  }, [revealed, link, key])
  useEffect(() => {
    if (revealed) return
    const timer = window.setTimeout(() => setRevealed(true), REVEAL_HOLD_MS)
    return () => window.clearTimeout(timer)
  }, [revealed])
  useEffect(() => {
    if (revealed || veiled) onShown(key)
  }, [revealed, veiled, onShown, key])
  const live = active && revealed
  const [calm, setCalm] = useState(false)
  useEffect(() => {
    if (!live) {
      setCalm(false)
      return
    }
    let frame = window.requestAnimationFrame(() => {
      frame = window.requestAnimationFrame(() => setCalm(true))
    })
    return () => window.cancelAnimationFrame(frame)
  }, [live])
  useEffect(() => {
    if (!revealed || !active || !window.matchMedia?.('(pointer: fine)').matches) return
    if (document.activeElement && document.activeElement !== document.body) return
    frameRef.current?.querySelector<HTMLTextAreaElement>('textarea[aria-label="Message"]')?.focus()
  }, [revealed, active])
  const callbacks = useMemo(
    () => ({
      onPanel: (open: boolean | 'toggle') => link.panel(key, open),
      onRunDetails: (runId: string, inChat: boolean) => link.runDetails(key, runId, inChat),
      onSession: (sessionId: string | null, pinned: boolean, picked?: boolean) =>
        link.session(key, sessionId, pinned, picked),
      onArtifacts: (conversation: PanelConversation) => link.artifacts(key, conversation),
      onHistoryPainted: () => {
        setPainted(true)
        link.painted(key)
      },
      onConnectionAvailable: (agentId: string, available: boolean) =>
        link.connectionAvailable(key, agentId, available),
      onConnectionsChanged: (agentId: string | null) => link.connectionsChanged(key, agentId),
      onSchedulesChanged: (agentId: string) => link.schedulesChanged(key, agentId),
      onMarkHandled: (schedule: ScheduleRow) => link.markHandled(key, schedule),
      onAgentCreated: () => link.agentCreated(key),
      onAgentDeleted: (agentId: string) => link.agentDeleted(key, agentId),
      onUnsavedChange: (unsaved: boolean) => link.unsaved(key, unsaved),
    }),
    [key, link],
  )
  const host = useMemo<AgentConversationHost>(
    () => ({
      ...callbacks,
      active,
      revealed,
      agent: view?.agent ?? null,
      schedules: view?.schedules ?? NO_SCHEDULES,
      scheduleHint: view?.scheduleHint ?? null,
      schedulesReady: view?.schedulesReady ?? true,
      topicsVersion: view?.topicsVersion ?? 0,
      panelOpen,
      showRun,
      fileAction,
      connectionPick,
      actions,
      onBack,
    }),
    [
      callbacks,
      active,
      revealed,
      view,
      panelOpen,
      showRun,
      fileAction,
      connectionPick,
      actions,
      onBack,
    ],
  )
  return (
    <div
      ref={(el) => {
        frameRef.current = el
        if (boxRef) boxRef.current = el
      }}
      role="region"
      aria-label={title}
      className={
        active
          ? 'agents-conversation__frame'
          : behind
            ? 'agents-conversation__frame agents-conversation__frame--behind'
            : 'agents-conversation__frame agents-conversation__frame--kept'
      }
      inert={!active}
      data-veiled={revealed ? undefined : ''}
      data-settling={live && calm ? undefined : ''}
    >
      {revealed || !veiled ? null : (
        <div className="agents-conversation__veil">
          <ConversationSkeleton meta={headerMetaFor(agentId ?? entry.agentRef)} />
        </div>
      )}
      <Suspense fallback={null}>
        <AgentChat
          api={api}
          bootstrap={bootstrap}
          agentRef={entry.agentRef}
          startSession={entry.startSession}
          question={entry.question}
          host={host}
        />
      </Suspense>
    </div>
  )
})

export function ConversationPane(props: ConversationPaneProps) {
  const {
    api,
    bootstrap,
    agentId,
    agentName,
    sessionId,
    question,
    context,
    onSession,
    fullScreen,
    coldStart = false,
    panelOpen,
    onPanel,
    onClose,
    chatOff = false,
    keepsConversation,
    show = null,
    fileAction = null,
    connectionPick = 0,
  } = props
  const latest = useRef(props)
  latest.current = props
  const count = useRef(1)
  const identities = useRef(new Map<string, string>())
  const replays = useRef(new Map<string, Replay>())
  const views = useRef(new Map<string, ConversationContext>())
  const [unsavedKeys, setUnsavedKeys] = useState<ReadonlySet<string>>(() => new Set())
  const unsavedRef = useRef(unsavedKeys)
  unsavedRef.current = unsavedKeys
  const [pane, setPane] = useState(() => {
    const first: Kept = {
      key: 'conversation-1',
      agentRef: agentId,
      startSession: sessionId ?? (question ? null : (props.mainSessionId ?? null)),
      question,
      used: 1,
    }
    identities.current.set(first.key, `${agentId}:${sessionId ?? ''}`)
    return { kept: [first], active: first.key }
  })
  const [track, setTrack] = useState<{ active: string; previous: string | null }>(() => ({
    active: pane.active,
    previous: null,
  }))
  if (track.active !== pane.active) setTrack({ active: pane.active, previous: track.active })
  const [shown, setShown] = useState<ReadonlySet<string>>(() => new Set())
  const markShown = useCallback(
    (key: string) =>
      setShown((current) => (current.has(key) ? current : new Set(current).add(key))),
    [],
  )
  const keptRef = useRef(pane.kept)
  keptRef.current = pane.kept
  const activeKey = useRef(pane.active)
  const missedSession = useRef<Replay['session'] | null>(null)

  const link = useMemo<PaneLink>(() => {
    const live = (key: string) => key === activeKey.current
    const ours = (agent: string | null) => {
      const now = latest.current
      return agent !== null && (agent === now.agentId || (now.agentAliases ?? []).includes(agent))
    }
    const remember = (key: string, part: Replay) =>
      replays.current.set(key, { ...replays.current.get(key), ...part })
    return {
      panel: (key, open) => {
        if (live(key)) latest.current.onPanel(open)
      },
      runDetails: (key, runId, inChat) => {
        if (live(key)) latest.current.onRunDetails?.(runId, inChat)
      },
      session: (key, sessionId, pinned, picked) => {
        remember(key, { session: { sessionId, pinned } })
        if (!live(key)) return
        const now = latest.current
        identities.current.set(key, `${now.agentId}:${pinned ? (sessionId ?? '') : ''}`)
        if (now.onSession) now.onSession(sessionId, pinned, picked)
        else missedSession.current = { sessionId, pinned, picked }
      },
      artifacts: (key, conversation) => {
        remember(key, { artifacts: conversation })
        if (live(key)) latest.current.onArtifacts?.(conversation)
      },
      painted: (key) => {
        if (live(key)) latest.current.onHistoryPainted?.()
      },
      revealed: (key) => {
        if (live(key)) latest.current.onRevealed?.()
      },
      connectionAvailable: (key, agent, available) => {
        remember(key, { connection: { agentId: agent, available } })
        if (live(key) && ours(agent)) latest.current.onConnectionAvailable?.(available)
      },
      connectionsChanged: (key, agent) => {
        if (live(key) && ours(agent)) latest.current.onConnectionsChanged?.()
      },
      schedulesChanged: (key, agent) => {
        if (live(key) && ours(agent)) latest.current.onSchedulesChanged?.()
      },
      markHandled: (key, schedule) => {
        if (live(key)) latest.current.onMarkHandled?.(schedule)
      },
      agentCreated: (key) => {
        if (live(key)) latest.current.onAgentCreated?.()
      },
      unsaved: (key, unsaved) =>
        setUnsavedKeys((current) => {
          if (current.has(key) === unsaved) return current
          const next = new Set(current)
          if (unsaved) next.add(key)
          else next.delete(key)
          return next
        }),
      agentDeleted: (key, agent) => {
        if (live(key)) latest.current.onAgentDeleted?.(agent)
      },
    }
  }, [])

  const listable = Boolean(props.onListing)
  const actions = useMemo<AgentMenuActions>(
    () => ({
      share: () => latest.current.onShare?.(),
      changeLook: () => latest.current.onChangeLook?.(),
      saveTemplate: () => latest.current.onSaveTemplate?.(),
      duplicate: () => latest.current.onDuplicate?.(),
      remove: () => latest.current.onDelete?.(),
      ...(listable ? { listing: () => latest.current.onListing?.() } : {}),
    }),
    [listable],
  )

  useLayoutEffect(() => {
    const ids = identities.current
    const next = `${agentId}:${sessionId ?? ''}`
    const current = activeKey.current
    const aliases = latest.current.agentAliases ?? []
    if (sameConversation(ids.get(current), agentId, sessionId, aliases)) {
      ids.set(current, next)
      return
    }
    const kept = keptRef.current.find(
      (k) => k.key !== current && sameConversation(ids.get(k.key), agentId, sessionId, aliases),
    )
    count.current += 1
    const target: Kept = kept
      ? { ...kept, used: count.current }
      : {
          key: `conversation-${count.current}`,
          agentRef: agentId,
          startSession: sessionId ?? latest.current.mainSessionId ?? null,
          used: count.current,
        }
    ids.set(target.key, next)
    activeKey.current = target.key
    const others = keptRef.current
      .filter((k) => k.key !== target.key)
      .sort((a, b) => b.used - a.used)
    const unsaved = others.filter((k) => unsavedRef.current.has(k.key))
    const clean = others.filter((k) => !unsavedRef.current.has(k.key))
    const dropped = new Set(
      clean.slice(Math.max(0, MAX_KEPT - 1 - unsaved.length)).map((k) => k.key),
    )
    for (const key of dropped) {
      ids.delete(key)
      replays.current.delete(key)
      views.current.delete(key)
    }
    setPane((pending) => ({
      kept: (kept
        ? pending.kept.map((k) => (k.key === target.key ? target : k))
        : [...pending.kept, target]
      ).filter((k) => !dropped.has(k.key)),
      active: target.key,
    }))
  }, [agentId, sessionId])

  useEffect(() => {
    const missed = missedSession.current
    if (!onSession || !missed) return
    missedSession.current = null
    onSession(missed.sessionId, missed.pinned, missed.picked)
  }, [onSession])

  useEffect(() => {
    const stored = replays.current.get(pane.active)
    if (!stored) return
    if (stored.session) link.session(pane.active, stored.session.sessionId, stored.session.pinned)
    if (stored.artifacts) link.artifacts(pane.active, stored.artifacts)
    if (stored.connection)
      link.connectionAvailable(pane.active, stored.connection.agentId, stored.connection.available)
  }, [pane.active, link])

  const viewAgent = context?.agent
  const viewSchedules = context?.schedules
  const viewTopics = context?.topicsVersion ?? 0
  const viewReady = context?.schedulesReady ?? true
  const viewHint = context?.scheduleHint ?? null
  const view = useMemo<ConversationContext | null>(
    () =>
      viewAgent && viewSchedules
        ? {
            agent: viewAgent,
            schedules: viewSchedules,
            scheduleHint: viewHint,
            topicsVersion: viewTopics,
            schedulesReady: viewReady,
          }
        : null,
    [viewAgent, viewSchedules, viewHint, viewTopics, viewReady],
  )
  const viewFor = (entry: Kept): ConversationContext | null =>
    view && (view.agent.id === entry.agentRef || view.agent.slug === entry.agentRef) ? view : null
  useEffect(() => {
    const entry = pane.kept.find((k) => k.key === pane.active)
    if (view && entry && (view.agent.id === entry.agentRef || view.agent.slug === entry.agentRef))
      views.current.set(pane.active, view)
  }, [view, pane.active, pane.kept])

  const fileTarget = useRef<{ request: FileRequest | null; key: string }>({
    request: fileAction,
    key: '',
  })
  if (fileTarget.current.request !== fileAction)
    fileTarget.current = { request: fileAction, key: pane.active }
  const pick = useMemo(() => (connectionPick > 0 ? { n: connectionPick } : null), [connectionPick])
  const pickTarget = useRef<{ request: { n: number } | null; key: string }>({
    request: pick,
    key: '',
  })
  if (pickTarget.current.request !== pick) pickTarget.current = { request: pick, key: pane.active }

  const activeBox = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(panelOpen)
  useEffect(() => {
    const closed = wasOpen.current && !panelOpen
    wasOpen.current = panelOpen
    if (!closed) return
    const lost = () => {
      const focused = document.activeElement
      return !focused || focused === document.body || !focused.isConnected
    }
    const handBack = () => {
      const toggle = activeBox.current?.querySelector<HTMLElement>(AGENT_PANEL_TOGGLE)
      if (toggle) toggle.focus()
      else document.querySelector<HTMLElement>(`[data-agent-row="${CSS.escape(agentId)}"]`)?.focus()
    }
    if (lost()) {
      handBack()
      return
    }
    const timer = window.setTimeout(() => {
      if (lost()) handBack()
    }, FOCUS_SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [panelOpen, agentId])

  const title = agentName ? `Conversation with ${agentName}` : 'Conversation'

  return (
    <div className="agent-detail agents-conversation" data-pane="conversation">
      <LeaveGuard
        dirty={unsavedKeys.size > 0}
        allows={(current, next) =>
          current.pathname === next.pathname && (keepsConversation?.(next.search) ?? false)
        }
        copy={DISCARD_EDITS}
      />
      {chatOff && fullScreen ? (
        <div className="agent-detail__back">
          <BackToAgents onBack={onClose} />
        </div>
      ) : null}
      {chatOff ? (
        <StateView
          state="blocked"
          size="page"
          title="Chat isn't available"
          message="You can still see and manage this agent in its panel."
          action={
            panelOpen ? undefined : (
              <Button variant="secondary" size="small" onClick={() => onPanel(true)}>
                Open agent panel
              </Button>
            )
          }
        />
      ) : (
        <div className="agents-conversation__stack">
          {pane.kept.map((entry) => {
            const active = entry.key === pane.active
            return (
              <KeptConversation
                key={entry.key}
                api={api}
                bootstrap={bootstrap}
                entry={entry}
                active={active}
                title={active ? title : 'Conversation'}
                view={(active ? viewFor(entry) : null) ?? views.current.get(entry.key) ?? null}
                panelOpen={active && panelOpen}
                showRun={active ? show : null}
                fileAction={
                  active && fileTarget.current.key === entry.key ? fileTarget.current.request : null
                }
                connectionPick={
                  active && pickTarget.current.key === entry.key ? pickTarget.current.request : null
                }
                actions={actions}
                link={link}
                onBack={active && fullScreen ? onClose : undefined}
                coldStart={coldStart}
                behind={!active && entry.key === track.previous && !shown.has(pane.active)}
                onShown={markShown}
                boxRef={active ? activeBox : undefined}
              />
            )
          })}
        </div>
      )}
    </div>
  )
}
