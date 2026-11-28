import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext, useRouter } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState, type Ref } from 'react'
import { afterFrame, useAfterFrame } from '../../afterFrame'
import type { Nav } from '../../bootstrap'
import { validationMessage } from '../../api/errorMessages'
import { chatsApi } from '../../features/chats/api'
import { RenameField } from '../../features/chats/RenameField'
import { AppLink } from '../../patterns/AppLink'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { toast } from '../../patterns/toast'
import { AvatarHost, RailAgents } from './RailAgents'
import { RowMenuTrigger, useRowMenu, type RowAction } from './RowMenu'
import {
  agentMarkKind,
  CHATS_COLLAPSED_KEY,
  describeSession,
  RAIL_RECENT_LIMIT,
  railSessions,
  type Indicator,
  type RailPlace,
  type SessionRow,
} from './model'
import {
  absorbSessions,
  attention,
  indicatorFor,
  INDICATOR_LABEL,
  isPainted,
  markSeen,
  PAINT_DESTINATION,
  releasePaint,
  setBrand,
  setCurrent,
  setSessionOpener,
  startSessionStatus,
  useStatusVersion,
} from './sessionStatus'
import { pluralize } from '../../patterns/pluralize'

export const RAIL_SESSIONS_KEY = ['chat', 'sessions'] as const
const CHATS_OVERVIEW_KEY = ['chats', 'overview'] as const
const FRESH_MS = 2000

const AVATAR_STATE: Record<Indicator, string> = {
  running: 'working',
  attention: 'attention',
  done: 'success',
  error: 'error',
}
const INDICATOR_TONE: Record<Indicator, string> = {
  running: 'running',
  attention: 'needs-you',
  done: 'found',
  error: 'failed',
}
const INDICATOR_COLOR: Record<Indicator, string> = {
  running: 'info',
  attention: 'warning',
  done: 'neutral',
  error: 'destructive',
}
const INDICATOR_SHAPE: Partial<Record<Indicator, string>> = {
  running: 'loader-circle',
  attention: 'triangle-alert',
  error: 'octagon-alert',
}
const EMPTY: SessionRow[] = []

const SURFACE_BADGE = new Map<string, string>([
  ['slack_dm', 'Slack'],
  ['slack_thread', 'Slack'],
  ['teams_dm', 'Teams'],
  ['teams_thread', 'Teams'],
])

function storedChatsCollapsed() {
  try {
    return localStorage.getItem(CHATS_COLLAPSED_KEY) === '1'
  } catch {
    return false
  }
}

function useDesktop() {
  const [desktop, setDesktop] = useState(() => window.matchMedia('(min-width: 1025px)').matches)
  useEffect(() => {
    const query = window.matchMedia('(min-width: 1025px)')
    const apply = () => setDesktop(query.matches)
    query.addEventListener('change', apply)
    return () => query.removeEventListener('change', apply)
  }, [])
  return desktop
}

function StatusDot({ indicator, onAvatar }: { indicator: Indicator; onAvatar: boolean }) {
  const shape = INDICATOR_SHAPE[indicator]
  const label = INDICATOR_LABEL[indicator]
  return (
    <span
      className={`cloud-chat-list-status${onAvatar ? ' is-on-avatar' : ''}`}
      role="img"
      data-state={indicator}
      aria-label={label}
      title={label}
    >
      <span
        className="status-mark status-mark--compact"
        data-tone={INDICATOR_TONE[indicator]}
        data-color={INDICATOR_COLOR[indicator]}
        aria-hidden="true"
      >
        <span className="status-mark__box">
          {shape ? (
            <svg
              className={`ds-icon status-mark__shape${indicator === 'running' ? ' status-mark__spin' : ''}`}
              aria-hidden="true"
            >
              <use href={`#${shape}`} />
            </svg>
          ) : (
            <span className="status-mark__dot" aria-hidden="true" />
          )}
        </span>
      </span>
    </span>
  )
}

const PIN_FLAG = (
  <span className="cloud-chat-pin-flag" aria-hidden="true">
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 17v5" />
      <path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.7l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z" />
    </svg>
  </span>
)

function ChatRow({
  s,
  brand,
  active,
  overLimit,
  actions,
  onMenu,
}: {
  s: SessionRow
  brand: string
  active: boolean
  overLimit: boolean
  actions: () => RowAction[]
  onMenu: (trigger: HTMLButtonElement, actions: RowAction[]) => void
}) {
  const indicator = indicatorFor(s.id)
  const kind = agentMarkKind(s)
  const markHost = kind === 'named' || kind === 'gone'
  const avatarKind = markHost && s.agent_id ? kind : undefined
  const title = s.title || 'Untitled chat'
  return (
    <li
      data-id={s.id}
      data-pinned={s.pinned ? '1' : undefined}
      className={
        [s.pinned ? 'is-pinned' : '', active ? 'is-active' : '', overLimit ? 'is-over-limit' : '']
          .filter(Boolean)
          .join(' ') || undefined
      }
    >
      <AppLink
        className="cloud-chat-list-link"
        href={`/chat?session=${encodeURIComponent(s.id)}`}
        title={describeSession(s, s.title || `Untitled · ${s.id}`, brand)}
        aria-label={describeSession(s, title, brand)}
        aria-current={active ? 'page' : undefined}
      >
        {markHost ? (
          <AvatarHost
            className={`agent-mark agent-mark--${kind}`}
            agentId={s.agent_id ? s.agent_id : null}
            kind={avatarKind}
            state={avatarKind ? (indicator ? AVATAR_STATE[indicator] : 'idle') : undefined}
            text={s.agent_initials}
          />
        ) : null}
        <span className="cloud-chat-list-label">{title}</span>
        {indicator ? <StatusDot indicator={indicator} onAvatar={!!avatarKind} /> : null}
        {s.surface && SURFACE_BADGE.has(s.surface) ? (
          <span className="cloud-chat-surface-badge" aria-hidden="true">
            {SURFACE_BADGE.get(s.surface)}
          </span>
        ) : s.unattended ? (
          <span className="chat-origin-badge" aria-hidden="true">
            Automated
          </span>
        ) : null}
        {s.pinned ? PIN_FLAG : null}
      </AppLink>
      <RowMenuTrigger
        sessionId={s.id}
        label={s.title || 'this conversation'}
        actions={actions}
        onToggle={onMenu}
      />
    </li>
  )
}

export interface ChatsFlyout {
  rootRef: Ref<HTMLElement>
  panelRef: Ref<HTMLDivElement>
  open: boolean
  onLinkClick: () => void
}

export function RailHistory({
  nav,
  place,
  iconMode,
  flyout,
}: {
  nav: Nav
  place: RailPlace & { pathname: string; searchStr: string }
  iconMode: boolean
  flyout: ChatsFlyout
}) {
  const { api } = useRouteContext({ from: '__root__' })
  const router = useRouter()
  const queryClient = useQueryClient()
  const client = useMemo(() => chatsApi(api), [api])
  const can = nav.can
  const agentsOn = can.can_agent_conversations === true
  const desktop = useDesktop()
  const [collapsed, setCollapsed] = useState(storedChatsCollapsed)
  const [renaming, setRenaming] = useState<SessionRow | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [archiving, setArchiving] = useState<SessionRow | null>(null)
  const [busy, setBusy] = useState(false)
  const [agentActive, setAgentActive] = useState<string | null>(null)
  const menu = useRowMenu()
  const bodyRef = useRef<HTMLDivElement>(null)
  const [fade, setFade] = useState({ top: false, bottom: false })
  useStatusVersion()
  const painted = isPainted()
  const afterFirst = useAfterFrame(1)
  const firstDestination = useRef(PAINT_DESTINATION(place.pathname, place.searchStr))

  const look = document.documentElement.dataset.look === 'next'
  const sessions = useQuery({
    queryKey: RAIL_SESSIONS_KEY,
    enabled: painted && afterFirst,
    queryFn: async () => {
      const pending = (async () => {
        const { data, error, response } = await api.GET('/api/chat/sessions', {
          params: { query: look ? { collapse: true } : {} },
        })
        if (!response.ok || error !== undefined) throw new Error(String(response.status))
        return Array.isArray(data) ? data : (data?.sessions ?? [])
      })()
      const seen = { at: 0, promise: pending }
      window.agnesSessionsSeen = seen
      try {
        const rows = await pending
        seen.at = Date.now()
        return rows
      } catch (err) {
        if (window.agnesSessionsSeen === seen) window.agnesSessionsSeen = null
        throw err
      }
    },
    meta: { errorShownInline: true },
  })
  const rows = sessions.data ?? EMPTY

  useEffect(() => {
    absorbSessions(rows)
  }, [rows])

  useEffect(() => {
    let mounted = true
    void import('../agentAvatars').then(({ installAgentAvatars }) => {
      if (mounted) installAgentAvatars()
    })
    return () => {
      mounted = false
    }
  }, [])

  useEffect(() => {
    setBrand(nav.brand.short)
    setSessionOpener((chatId) => router.history.push(`/chat?session=${encodeURIComponent(chatId)}`))
    startSessionStatus(api, async () => {
      await afterFrame(1)
      return queryClient.fetchQuery<SessionRow[]>({
        queryKey: RAIL_SESSIONS_KEY,
        staleTime: 5000,
      })
    })
  }, [api, queryClient, router, nav.brand.short])

  useEffect(() => {
    if (PAINT_DESTINATION(place.pathname, place.searchStr) !== firstDestination.current)
      releasePaint()
  }, [place.pathname, place.searchStr])

  useEffect(() => {
    setCurrent(place.chatId)
    if (place.chatId) markSeen(place.chatId)
  }, [place.chatId])

  const reload = useCallback(
    () => queryClient.refetchQueries({ queryKey: RAIL_SESSIONS_KEY }, { cancelRefetch: false }),
    [queryClient],
  )

  const reloadAfterAction = () =>
    Promise.all([reload(), queryClient.invalidateQueries({ queryKey: CHATS_OVERVIEW_KEY })])

  useEffect(() => {
    const host = window as unknown as Record<string, unknown>
    host.railChatHistory = {
      reload: () => {
        const updated = queryClient.getQueryState(RAIL_SESSIONS_KEY)?.dataUpdatedAt ?? 0
        return Date.now() - updated < FRESH_MS ? Promise.resolve() : reload()
      },
    }
    host.railChatSections = { sync: () => undefined }
    return () => {
      delete host.railChatHistory
      delete host.railChatSections
    }
  }, [reload, queryClient])

  const attentionCount = attention()
  useEffect(() => {
    const strip = (title: string) => title.replace(/^\(\d+\) /, '')
    const apply = () => {
      const base = strip(document.title)
      const next = attentionCount > 0 ? `(${attentionCount}) ${base}` : base
      if (document.title !== next) document.title = next
    }
    apply()
    const titleEl = document.querySelector('title')
    if (!titleEl) return
    const observer = new MutationObserver(apply)
    observer.observe(titleEl, { childList: true, characterData: true, subtree: true })
    return () => observer.disconnect()
  }, [attentionCount])

  const { pinned, recent, shown } = railSessions(rows, agentsOn)
  const recentShown = recent.slice(0, RAIL_RECENT_LIMIT)
  const failed = sessions.isError && !sessions.isFetching
  const emptyShown = sessions.isSuccess && shown === 0

  const syncFade = useCallback(() => {
    const body = bodyRef.current
    if (!body) return
    const max = body.scrollHeight - body.clientHeight
    const next = { top: body.scrollTop > 1, bottom: max > 1 && body.scrollTop < max - 1 }
    setFade((was) => (was.top === next.top && was.bottom === next.bottom ? was : next))
  }, [])

  useEffect(() => {
    const body = bodyRef.current
    if (!body || typeof ResizeObserver !== 'function') return
    const observer = new ResizeObserver(syncFade)
    observer.observe(body)
    for (const id of ['chat-list', 'pinned-chat-list']) {
      const list = document.getElementById(id)
      if (list) observer.observe(list)
    }
    syncFade()
    return () => observer.disconnect()
  }, [syncFade])

  useEffect(syncFade, [collapsed, rows, syncFade])

  const announce = (change: Record<string, unknown>) =>
    document.dispatchEvent(new CustomEvent('agnes:chat-session-changed', { detail: change }))

  const failedToast = (what: string, err: unknown) =>
    toast.error(
      `${what}: ${validationMessage(err) ?? (err instanceof Error ? err.message : String(err))}`,
    )

  const setPinned = async (s: SessionRow, next: boolean) => {
    try {
      await client.setPinned(s.id, next)
    } catch (err) {
      failedToast(`Could not ${next ? 'pin' : 'unpin'}`, err)
      return
    }
    announce({ id: s.id, pinned: next })
    await reloadAfterAction()
  }

  const confirmRename = async () => {
    const s = renaming
    if (!s) return
    const title = renameValue.trim()
    if (!title || title === (s.title ?? '')) {
      setRenaming(null)
      return
    }
    setBusy(true)
    try {
      await client.rename(s.id, title)
    } catch (err) {
      failedToast('Could not rename', err)
      return
    } finally {
      setBusy(false)
      setRenaming(null)
    }
    announce({ id: s.id, title })
    await reloadAfterAction()
  }

  const confirmArchive = async () => {
    const s = archiving
    if (!s) return
    setBusy(true)
    try {
      await client.setArchived(s.id, true)
    } catch (err) {
      failedToast('Could not archive', err)
      return
    } finally {
      setBusy(false)
      setArchiving(null)
    }
    announce({ id: s.id, archived: true })
    await reloadAfterAction()
  }

  const actionsFor = (s: SessionRow) => (): RowAction[] => [
    { id: 'pin', label: s.pinned ? 'Unpin' : 'Pin', run: () => setPinned(s, !s.pinned) },
    {
      id: 'rename',
      label: 'Rename',
      run: () => {
        setRenameValue(s.title ?? '')
        setRenaming(s)
      },
    },
    { id: 'archive', label: 'Archive', run: () => setArchiving(s) },
  ]

  const strip = iconMode && desktop
  const attentionAttr = attentionCount > 0 ? String(attentionCount) : undefined
  const onChats = place.chatId === null && router.state.location.pathname.startsWith('/chats')
  const activeSession = agentActive ?? place.chatId
  let index = 0
  const row = (s: SessionRow) => {
    const over = index >= RAIL_RECENT_LIMIT
    index += 1
    return (
      <ChatRow
        key={s.id}
        s={s}
        brand={nav.brand.short}
        active={s.id === place.chatId}
        overLimit={over}
        actions={actionsFor(s)}
        onMenu={menu.toggle}
      />
    )
  }

  return (
    <section
      className={`rail-history${flyout.open ? ' is-open' : ''}`}
      id="rail-history"
      ref={flyout.rootRef}
    >
      <div
        className="rail-history-panel"
        id="rail-history-panel"
        ref={flyout.panelRef}
        onClickCapture={(e) => {
          if (flyout.open && (e.target as Element).closest('.cloud-chat-list-link'))
            flyout.onLinkClick()
        }}
      >
        <div
          className={[
            'rail-history-body',
            fade.top ? 'is-fade-top' : '',
            fade.bottom ? 'is-fade-bottom' : '',
          ]
            .filter(Boolean)
            .join(' ')}
          id="rail-history-body"
          ref={bodyRef}
          onScroll={syncFade}
        >
          {agentsOn ? (
            <RailAgents
              topicsOn={can.can_agent_topics === true}
              channelsOn={can.can_chat_channels === true}
              enabled={painted}
              activeSession={activeSession}
              onActiveSession={setAgentActive}
            />
          ) : null}
          <section className={`rail-chatsec${collapsed ? ' is-collapsed' : ''}`} id="rail-chats">
            <div className="rail-chatsec-hd">
              <h2 className="rail-chatsec-title">
                <button
                  type="button"
                  className="rail-chatsec-toggle"
                  id="rail-chats-toggle"
                  aria-expanded={strip ? undefined : !collapsed}
                  aria-controls="rail-chats-body"
                  tabIndex={strip ? -1 : 0}
                  data-attention={attentionAttr}
                  aria-label={
                    attentionCount > 0
                      ? `Chats, ${pluralize(attentionCount, 'needs', 'need')} you`
                      : undefined
                  }
                  onClick={() => {
                    if (strip) return
                    const next = !collapsed
                    setCollapsed(next)
                    try {
                      if (next) localStorage.setItem(CHATS_COLLAPSED_KEY, '1')
                      else localStorage.removeItem(CHATS_COLLAPSED_KEY)
                    } catch {
                      return
                    }
                  }}
                >
                  Chats
                  <svg
                    className="rail-chatsec-chev"
                    viewBox="0 0 24 24"
                    fill="none"
                    aria-hidden="true"
                  >
                    <path
                      d="m6 9 6 6 6-6"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
              </h2>
              <AppLink
                className="rail-history-all"
                href="/chats"
                aria-current={onChats ? 'page' : undefined}
              >
                View all
              </AppLink>
            </div>
            <div className="rail-chatsec-body" id="rail-chats-body">
              <ul id="pinned-chat-list" className="cloud-chat-list" role="list" aria-label="Pinned">
                {pinned.map(row)}
              </ul>
              <ul id="chat-list" className="cloud-chat-list" role="list" aria-label="Recent">
                {recentShown.map(row)}
              </ul>
              <p id="cloud-chat-empty-state" className="rail-history-empty" hidden={!emptyShown}>
                No conversations yet.
              </p>
              <div
                className="state-panel state-panel--danger state-panel--compact"
                data-state-kind="failed"
                id="cloud-chat-failed-state"
                hidden={!failed}
              >
                <span className="state-panel__icon" aria-hidden="true">
                  <svg
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    aria-hidden="true"
                  >
                    <path d="M12 3.5l9.5 16.5H2.5L12 3.5Z" strokeLinejoin="round" />
                    <path d="M12 10v4M12 17.2h.01" strokeLinecap="round" />
                  </svg>
                </span>
                <div className="state-panel__body">
                  <p className="state-panel__title">Couldn&apos;t load your conversations</p>
                </div>
                <button
                  type="button"
                  className="state-panel__cta cc-btn"
                  data-state-retry=""
                  onClick={() => void sessions.refetch()}
                >
                  Retry
                </button>
              </div>
            </div>
          </section>
        </div>
        <AppLink
          className="rail-history-foot"
          href="/chats"
          data-chats-flyout-all=""
          aria-current={onChats ? 'page' : undefined}
        >
          <span>View all chats</span>
          <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="M5 12h14M13 6l6 6-6 6"
              stroke="currentColor"
              strokeWidth="1.9"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </AppLink>
      </div>
      {menu.panel}
      <ConfirmAction
        open={renaming !== null}
        title="Rename conversation"
        body="This is the name shown in your Chats list."
        confirmLabel="Rename"
        busyLabel="Renaming…"
        busy={busy}
        tone="primary"
        initialFocusId="chat-rename"
        onCancel={() => setRenaming(null)}
        onConfirm={() => void confirmRename()}
      >
        <RenameField value={renameValue} onChange={setRenameValue} />
      </ConfirmAction>
      <ConfirmAction
        open={archiving !== null}
        title="Archive conversation?"
        body={`"${archiving?.title || 'this conversation'}" moves out of your conversation list. You can restore it from Chats → Archived.`}
        confirmLabel="Archive"
        busyLabel="Archiving…"
        busy={busy}
        tone="primary"
        onCancel={() => setArchiving(null)}
        onConfirm={() => void confirmArchive()}
      />
    </section>
  )
}
