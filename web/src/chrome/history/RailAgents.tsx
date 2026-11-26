import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext, useRouter } from '@tanstack/react-router'
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from 'react'
import { useAfterFrame } from '../../afterFrame'
import { rememberSessionHints } from '../../features/agents-list/sessionHints'
import type { ApiClient } from '../../api/client'
import { validationMessage } from '../../api/errorMessages'
import { AppLink } from '../../patterns/AppLink'
import {
  agentEntries,
  agentHref,
  agentInitials,
  AGENT_CHANNEL_LINE,
  channelLabel,
  channelsFlat,
  limitMessage,
  topicTitle,
  type AgentRow,
  type Channel,
  type ChannelGroup,
  type ClosedTopic,
  type Topic,
} from './model'
import { pluralize } from '../../patterns/pluralize'

export const RAIL_AGENTS_KEY = ['chat', 'rail'] as const
const CHANNELS_KEY = ['chat', 'channels', 'rail'] as const
const AGENT_OPTIONS_KEY = ['chat', 'channels', 'agent-options'] as const
const CLOSED_KEY = 'rail-closed-topics'
const REFRESH_MS = 60000
const NO_ROWS: AgentRow[] = []
const NO_GROUPS: ChannelGroup[] = []

type OpenHandler = (row: { agent_id: string }, topic?: { session_id: string }) => void
type ChannelHandler = (channelId: string) => void

const CHEVRON = (
  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path
      d="m6 9 6 6 6-6"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
)
const PLUS = (
  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path
      d="M12 5v14M5 12h14"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
)
const HASH = (
  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path
      d="M9 4 7 20M17 4l-2 16M4 9h16M3 15h16"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
)
const TOPIC = (
  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path
      d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-4 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
)

const plainClick = (e: MouseEvent) =>
  !e.defaultPrevented && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey

export function AvatarHost({
  className,
  agentId,
  kind,
  state,
  size,
  text,
}: {
  className: string
  agentId: string | null
  kind?: string
  state?: string
  size?: string
  text: string
}) {
  const ref = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (el && !el.dataset.agentAvatarPainted && !el.firstChild) el.textContent = text
  })
  return (
    <span
      ref={ref}
      className={className}
      aria-hidden="true"
      data-agent-avatar-size={size}
      data-agent-avatar={agentId ?? undefined}
      data-agent-avatar-kind={kind}
      data-agent-avatar-state={state}
    />
  )
}

function Avatar({ agentId, name }: { agentId: string; name: string }) {
  if (agentId)
    return <AvatarHost className="rail-agent-avatar" agentId={agentId} size="20" text="" />
  return (
    <span className="rail-agent-avatar" aria-hidden="true">
      {agentInitials(name)}
    </span>
  )
}

function Skeleton() {
  return (
    <>
      {[0, 1].map((i) => (
        <li key={i} className="rail-skel" aria-hidden="true">
          <span className="rail-skel-bar" />
        </li>
      ))}
    </>
  )
}

async function json(promise: Promise<{ data?: unknown; error?: unknown; response: Response }>) {
  const { data, error, response } = await promise
  return {
    ok: response.ok,
    body: (response.ok ? data : error) as Record<string, unknown> | undefined,
  }
}

function errorCode(body: Record<string, unknown> | undefined) {
  const detail = body?.detail
  return detail && typeof detail === 'object' ? (detail as Record<string, unknown>) : {}
}

function closedTopicsQuery(api: ApiClient, agentId: string, enabled: boolean) {
  return {
    queryKey: [CLOSED_KEY, agentId],
    enabled,
    retry: false,
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }: { pageParam: string | null }) => {
      const { data, response } = await api.GET('/api/v1/agents/{agent_id}/threads', {
        params: {
          path: { agent_id: agentId },
          query: { closed_only: true, limit: 50, ...(pageParam ? { cursor: pageParam } : {}) },
        },
      })
      if (!response.ok || !data) throw new Error(String(response.status))
      return data
    },
    getNextPageParam: (page: { has_more: boolean; next_cursor?: string | null }) =>
      page.has_more && page.next_cursor ? page.next_cursor : null,
  }
}

export interface RailAgentsProps {
  topicsOn: boolean
  channelsOn: boolean
  enabled: boolean
  activeSession: string | null
  onActiveSession: (id: string | null) => void
}

export function RailAgents({
  topicsOn,
  channelsOn,
  enabled,
  activeSession,
  onActiveSession,
}: RailAgentsProps) {
  const { api, bootstrap } = useRouteContext({ from: '__root__' })
  const queryClient = useQueryClient()
  const router = useRouter()
  const afterFirst = useAfterFrame(1)
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const [closedOpen, setClosedOpen] = useState<Set<string>>(() => new Set())
  const [newTopicOpen, setNewTopicOpen] = useState<Set<string>>(() => new Set())
  const [newTopicError, setNewTopicError] = useState<Map<string, string>>(() => new Map())
  const [drafts, setDrafts] = useState<Map<string, string>>(() => new Map())
  const [pending, setPending] = useState<Set<string>>(() => new Set())
  const [focusAgent, setFocusAgent] = useState<string | null>(null)
  const [activeChannel, setActiveChannel] = useState<string | null>(null)
  const openHandler = useRef<OpenHandler | null>(null)
  const channelHandler = useRef<ChannelHandler | null>(null)
  const listRef = useRef<HTMLUListElement>(null)

  const agents = useQuery({
    queryKey: RAIL_AGENTS_KEY,
    enabled: enabled && afterFirst,
    queryFn: async () => {
      const { data, response } = await api.GET('/api/v1/agent-conversations')
      if (!response.ok) return [] as AgentRow[]
      const rows = Array.isArray(data) ? data : []
      if (bootstrap.user.id) rememberSessionHints(bootstrap.user.id, rows)
      return rows
    },
    refetchInterval: REFRESH_MS,
    meta: { errorShownInline: true },
  })
  const channels = useQuery({
    queryKey: CHANNELS_KEY,
    enabled: enabled && channelsOn && afterFirst,
    queryFn: async () => {
      const { data, response } = await api.GET('/api/v1/chat-channels/rail')
      return response.ok && Array.isArray(data?.data) ? data.data : ([] as ChannelGroup[])
    },
    refetchInterval: REFRESH_MS,
    meta: { errorShownInline: true },
  })
  const agentOptions = useQuery({
    queryKey: AGENT_OPTIONS_KEY,
    enabled: enabled && channelsOn && afterFirst,
    queryFn: async () => {
      const { data, response } = await api.GET('/api/v1/chat-channels/agent-options')
      return new Set(response.ok && data ? data.data.map((agent) => agent.id) : [])
    },
    refetchInterval: REFRESH_MS,
    meta: { errorShownInline: true },
  })

  const rows = agents.data ?? NO_ROWS
  const groups = channels.data ?? NO_GROUPS
  const railLoaded = agents.isFetched
  const channelsLoaded = channels.isFetched
  const entries = agentEntries(rows, groups)
  const rowFor = (agentId: string) => rows.find((r) => r.agent_id === agentId) ?? null
  const topicFor = (sessionId: string) => {
    for (const row of rows) {
      const hit = (row.topics ?? []).find((t) => t.session_id === sessionId)
      if (hit) return hit
    }
    return null
  }

  const reload = async () => {
    await Promise.all([
      queryClient.refetchQueries({ queryKey: RAIL_AGENTS_KEY }, { cancelRefetch: false }),
      channelsOn
        ? queryClient.refetchQueries({ queryKey: ['chat', 'channels'] }, { cancelRefetch: false })
        : null,
      queryClient.invalidateQueries({ queryKey: [CLOSED_KEY] }),
    ])
    return queryClient.getQueryData<AgentRow[]>(RAIL_AGENTS_KEY) ?? []
  }
  const latest = useRef({ reload, rowFor, topicFor, rows })
  latest.current = { reload, rowFor, topicFor, rows }

  useEffect(() => {
    document.dispatchEvent(
      new CustomEvent('agnes:agent-conversations-updated', { detail: { rows, channels: groups } }),
    )
  }, [rows, groups])

  useEffect(() => {
    const onUpdated = (e: Event) => {
      if (e instanceof CustomEvent && e.detail) return
      void latest.current.reload()
    }
    document.addEventListener('agnes:agent-conversations-updated', onUpdated)
    return () => document.removeEventListener('agnes:agent-conversations-updated', onUpdated)
  }, [])

  useEffect(() => {
    const markActive = (sessionId: string | null) => {
      onActiveSession(sessionId || null)
      if (!topicsOn || !sessionId) return
      const row = latest.current.rows.find((r) =>
        (r.topics ?? []).some((t) => t.session_id === sessionId),
      )
      if (row) setExpanded((was) => new Set(was).add(row.agent_id))
    }
    const markRead = async (agentId: string, seq: number) => {
      const row = latest.current.rowFor(agentId)
      if (row && Number(seq) <= row.read_seq) return
      const { response } = await api.POST('/api/v1/agents/{agent_id}/conversation/read', {
        params: { path: { agent_id: agentId } },
        body: { seq: Math.max(0, Number(seq) || 0) },
      })
      if (response.ok) await latest.current.reload()
    }
    const markThreadRead = async (sessionId: string, seq: number) => {
      const topic = latest.current.topicFor(sessionId)
      if (topic && Number(seq) <= topic.read_seq) return
      const { response } = await api.POST('/api/v1/agent-threads/{session_id}/read', {
        params: { path: { session_id: sessionId } },
        body: { seq: Math.max(0, Number(seq) || 0) },
      })
      if (response.ok) await latest.current.reload()
    }
    const host = window as unknown as Record<string, unknown>
    host.railAgents = {
      reload: () => latest.current.reload(),
      reloadChannels: () =>
        queryClient.refetchQueries({ queryKey: ['chat', 'channels'] }, { cancelRefetch: false }),
      markActiveChannel: (id: string | null) => setActiveChannel(id || null),
      onOpenChannel: (handler: unknown) => {
        channelHandler.current = typeof handler === 'function' ? (handler as ChannelHandler) : null
      },
      channelsEnabled: channelsOn,
      markRead: (agentId: string, seq: number) => markRead(agentId, seq).catch(() => undefined),
      markActive,
      markThreadRead: (sessionId: string, seq: number) =>
        markThreadRead(sessionId, seq).catch(() => undefined),
      rowForSession: (sessionId: string) =>
        latest.current.rows.find((r) => r.session_id === sessionId) ?? null,
      topicForSession: (sessionId: string) => latest.current.topicFor(sessionId),
      invalidateClosed: (agentId: string) =>
        void queryClient.invalidateQueries({ queryKey: [CLOSED_KEY, agentId] }),
      topicsEnabled: topicsOn,
      rows: () => latest.current.rows,
      onOpen: (handler: unknown) => {
        openHandler.current = typeof handler === 'function' ? (handler as OpenHandler) : null
      },
    }
    window.dispatchEvent(new Event('agnes:rail-agents-ready'))
    return () => {
      if (host.railAgents) delete host.railAgents
    }
  }, [api, queryClient, topicsOn, channelsOn, onActiveSession])

  const navigate = (href: string) => router.history.push(href)

  const openTopic = (row: AgentRow, topic: { session_id: string }) => {
    if (openHandler.current) openHandler.current(row, topic)
    else navigate(agentHref(row.agent_id, topic.session_id))
  }

  const toggleIn = (set: Set<string>, id: string) => {
    const next = new Set(set)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  }
  const withMap = (map: Map<string, string>, id: string, value: string | null) => {
    const next = new Map(map)
    if (value === null) next.delete(id)
    else next.set(id, value)
    return next
  }

  const startNewTopic = (row: AgentRow) => {
    setExpanded((was) => new Set(was).add(row.agent_id))
    setNewTopicOpen((was) => new Set(was).add(row.agent_id))
    setNewTopicError((was) => withMap(was, row.agent_id, null))
    setFocusAgent(row.agent_id)
  }

  const createTopic = async (row: AgentRow, raw: string) => {
    const title = raw.trim()
    if (!title || pending.has(row.agent_id)) return
    setPending((was) => new Set(was).add(row.agent_id))
    setNewTopicError((was) => withMap(was, row.agent_id, null))
    let result: { ok: boolean; body: Record<string, unknown> | undefined }
    try {
      result = await json(
        api.POST('/api/v1/agents/{agent_id}/topics', {
          params: { path: { agent_id: row.agent_id } },
          body: { title },
        }),
      )
    } catch {
      result = { ok: false, body: undefined }
    }
    setPending((was) => toggleIn(was, row.agent_id))
    if (!result.ok) {
      const detail = errorCode(result.body)
      setFocusAgent(row.agent_id)
      setNewTopicError((was) =>
        withMap(
          was,
          row.agent_id,
          detail.code === 'topic_limit_reached'
            ? limitMessage(detail.limit)
            : (validationMessage(result.body) ?? 'The topic could not be created. Try again.'),
        ),
      )
      return
    }
    setNewTopicOpen((was) => {
      const next = new Set(was)
      next.delete(row.agent_id)
      return next
    })
    setDrafts((was) => withMap(was, row.agent_id, null))
    setExpanded((was) => new Set(was).add(row.agent_id))
    const sessionId = String(result.body?.session_id ?? '')
    const fresh = (await reload()).find((r) => r.agent_id === row.agent_id) ?? row
    const created = (fresh.topics ?? []).find((t) => t.session_id === sessionId)
    openTopic(fresh, created ?? { session_id: sessionId })
  }

  const reopenTopic = async (row: AgentRow, topic: ClosedTopic) => {
    let result: { ok: boolean; body: Record<string, unknown> | undefined }
    try {
      result = await json(
        api.PATCH('/api/v1/agent-threads/{session_id}', {
          params: { path: { session_id: topic.session_id } },
          body: { closed: false },
        }),
      )
    } catch {
      result = { ok: false, body: undefined }
    }
    if (!result.ok) {
      const detail = errorCode(result.body)
      setExpanded((was) => new Set(was).add(row.agent_id))
      setNewTopicError((was) =>
        withMap(
          was,
          row.agent_id,
          detail.code === 'topic_limit_reached'
            ? limitMessage(detail.limit)
            : 'The topic could not be reopened. Try again.',
        ),
      )
      return
    }
    setNewTopicError((was) => withMap(was, row.agent_id, null))
    await reload()
  }

  const agentList = (): ReactNode[] => {
    const out: ReactNode[] = []
    for (const entry of entries) {
      if (!entry.row) {
        out.push(
          <li
            key={`agent-${entry.agentId}`}
            data-agent-id={entry.agentId}
            className="rail-agent-row"
          >
            <AppLink
              className="cloud-chat-list-link"
              href={agentHref(entry.agentId)}
              title={entry.agentName}
            >
              <Avatar agentId={entry.agentId} name={entry.agentName} />
              <span className="cloud-chat-list-label">{entry.agentName}</span>
            </AppLink>
          </li>,
        )
        continue
      }
      const row = entry.row
      out.push(
        <AgentConversationRow
          key={row.session_id}
          row={row}
          active={row.session_id === activeSession}
          topicsOn={topicsOn}
          expanded={expanded.has(row.agent_id)}
          canChannel={channelsOn && (agentOptions.data?.has(row.agent_id) ?? false)}
          onOpen={(e) => {
            if (!openHandler.current || !plainClick(e)) return
            e.preventDefault()
            openHandler.current(row)
          }}
          onToggle={() => setExpanded((was) => toggleIn(was, row.agent_id))}
          onNewTopic={() => startNewTopic(row)}
        />,
      )
      if (topicsOn && expanded.has(row.agent_id)) {
        out.push(
          <TopicsGroup
            key={`topics-${row.agent_id}`}
            api={api}
            row={row}
            activeSession={activeSession}
            closedOpen={closedOpen.has(row.agent_id)}
            newTopicOpen={newTopicOpen.has(row.agent_id)}
            error={newTopicError.get(row.agent_id) ?? null}
            draft={drafts.get(row.agent_id) ?? ''}
            pending={pending.has(row.agent_id)}
            focus={focusAgent === row.agent_id}
            onFocused={() => setFocusAgent(null)}
            onDraft={(value) => setDrafts((was) => withMap(was, row.agent_id, value))}
            onSubmit={(value) => void createTopic(row, value)}
            onCancel={() => {
              setNewTopicOpen((was) => {
                const next = new Set(was)
                next.delete(row.agent_id)
                return next
              })
              setNewTopicError((was) => withMap(was, row.agent_id, null))
              setDrafts((was) => withMap(was, row.agent_id, null))
            }}
            onToggleClosed={() => {
              if (!closedOpen.has(row.agent_id))
                queryClient.removeQueries({ queryKey: [CLOSED_KEY, row.agent_id] })
              setClosedOpen((was) => toggleIn(was, row.agent_id))
            }}
            onOpenTopic={(topic) => openTopic(row, topic)}
            openHandler={openHandler}
            onReopen={(topic) => void reopenTopic(row, topic)}
          />,
        )
      }
    }
    if (!railLoaded && entries.length === 0) out.push(<Skeleton key="skeleton" />)
    return out
  }

  const flat = channelsFlat(groups)
  const agentChannels = flat.filter(({ channel }) => channel.agent_channel)
  const channelRow = ({ group, channel }: (typeof flat)[number]) => (
    <ChannelRow
      key={channel.id}
      group={group}
      channel={channel}
      active={channel.id === activeChannel}
      onOpen={(e) => {
        if (!channelHandler.current || !plainClick(e)) return
        e.preventDefault()
        channelHandler.current(channel.id)
      }}
    />
  )

  return (
    <>
      <section
        className="rail-chatsec rail-agentsec"
        id="rail-agents"
        data-topics={topicsOn ? '1' : undefined}
        data-channels={channelsOn ? '1' : undefined}
        hidden={railLoaded && entries.length === 0}
      >
        <div className="rail-chatsec-hd">
          <h2 className="rail-chatsec-title">
            <span className="rail-agentsec-label">Agents</span>
          </h2>
          <AppLink
            className="rail-history-all"
            href="/agents"
            aria-current={router.state.location.pathname.startsWith('/agents') ? 'page' : undefined}
          >
            View all
          </AppLink>
        </div>
        <ul
          id="agent-conversation-list"
          className="cloud-chat-list"
          role="list"
          aria-label="Agents"
          ref={listRef}
        >
          {agentList()}
        </ul>
      </section>
      {channelsOn ? (
        <section className="rail-chatsec rail-channelsec" id="rail-channels">
          <div className="rail-chatsec-hd">
            <h2 className="rail-chatsec-title">
              <span className="rail-agentsec-label">Channels</span>
            </h2>
            <AppLink className="rail-history-all" href="/channels/new">
              New channel
            </AppLink>
          </div>
          <ul id="channel-list" className="cloud-chat-list" role="list" aria-label="Channels">
            {flat.filter(({ channel }) => !channel.agent_channel).map(channelRow)}
            {agentChannels.length ? (
              <li className="rail-agent-channels">
                <span className="rail-agent-channels-label" id="rail-agent-channels-label">
                  Agent channels
                </span>
                <ul
                  className="cloud-chat-list"
                  role="list"
                  aria-labelledby="rail-agent-channels-label"
                >
                  {agentChannels.map(channelRow)}
                </ul>
              </li>
            ) : null}
            {flat.length === 0 && !channelsLoaded ? <Skeleton /> : null}
            {flat.length === 0 && channelsLoaded ? (
              <li className="rail-channels-empty">No channels yet.</li>
            ) : null}
          </ul>
        </section>
      ) : null}
    </>
  )
}

function AgentConversationRow({
  row,
  active,
  topicsOn,
  expanded,
  canChannel,
  onOpen,
  onToggle,
  onNewTopic,
}: {
  row: AgentRow
  active: boolean
  topicsOn: boolean
  expanded: boolean
  canChannel: boolean
  onOpen: (e: MouseEvent<HTMLAnchorElement>) => void
  onToggle: () => void
  onNewTopic: () => void
}) {
  const openTopics = (row.topics ?? []).length
  const className = [
    'rail-agent-row',
    row.unread ? 'is-unread' : '',
    active ? 'is-active' : '',
    topicsOn ? 'has-topics' : '',
    topicsOn && expanded ? 'is-expanded' : '',
  ]
    .filter(Boolean)
    .join(' ')
  const action = (cls: string, label: string, svg: ReactNode, run: () => void, extra = {}) => (
    <button
      type="button"
      className={`rail-agent-action ${cls}`}
      aria-label={label}
      title={label}
      onClick={(e) => {
        e.preventDefault()
        e.stopPropagation()
        run()
      }}
      {...extra}
    >
      {svg}
    </button>
  )
  return (
    <li data-id={row.session_id} data-agent-id={row.agent_id} className={className}>
      <AppLink
        className="cloud-chat-list-link"
        href={agentHref(row.agent_id)}
        title={row.agent_name}
        aria-label={row.unread ? `${row.agent_name}, unread messages` : row.agent_name}
        aria-current={active ? 'page' : undefined}
        onClick={onOpen}
      >
        <Avatar agentId={row.agent_id} name={row.agent_name} />
        <span className="cloud-chat-list-label">{row.agent_name}</span>
        {topicsOn && openTopics > 0 && !expanded ? (
          <span className="rail-agent-topic-count" title={pluralize(openTopics, 'open topic')}>
            {openTopics}
          </span>
        ) : null}
        {row.unread ? <span className="rail-agent-unread-dot" aria-hidden="true" /> : null}
      </AppLink>
      {topicsOn ? (
        <>
          {action(
            'rail-agent-toggle',
            expanded ? `Hide topics of ${row.agent_name}` : `Show topics of ${row.agent_name}`,
            CHEVRON,
            onToggle,
            { 'aria-expanded': expanded },
          )}
          {action('rail-agent-new-topic', `New topic with ${row.agent_name}`, PLUS, onNewTopic)}
        </>
      ) : null}
      {canChannel ? (
        <AppLink
          className="rail-agent-action rail-agent-new-channel"
          href={`/channels/new?agent=${encodeURIComponent(row.agent_id)}`}
          title={`New channel with ${row.agent_name}`}
          aria-label={`New channel with ${row.agent_name}`}
        >
          {HASH}
        </AppLink>
      ) : null}
    </li>
  )
}

function TopicRow({
  row,
  topic,
  closed,
  active,
  onOpen,
  onReopen,
}: {
  row: AgentRow
  topic: Topic | ClosedTopic
  closed: boolean
  active: boolean
  onOpen: (e: MouseEvent<HTMLAnchorElement>) => void
  onReopen?: () => void
}) {
  const unread = topic.unread && !closed
  const title = topicTitle(topic)
  return (
    <li
      data-id={topic.session_id}
      data-agent-id={row.agent_id}
      className={['rail-topic-row', unread ? 'is-unread' : '', active ? 'is-active' : '']
        .filter(Boolean)
        .join(' ')}
    >
      <AppLink
        className="cloud-chat-list-link"
        href={agentHref(row.agent_id, topic.session_id)}
        title={title}
        aria-label={unread ? `${title}, unread messages` : title}
        aria-current={active ? 'page' : undefined}
        onClick={onOpen}
      >
        <span className="rail-topic-icon" aria-hidden="true">
          {TOPIC}
        </span>
        <span className="cloud-chat-list-label">{title}</span>
        {unread ? <span className="rail-agent-unread-dot" aria-hidden="true" /> : null}
      </AppLink>
      {closed && onReopen ? (
        <button
          type="button"
          className="rail-topic-reopen"
          aria-label={`Reopen ${title}`}
          onClick={(e) => {
            e.preventDefault()
            e.stopPropagation()
            onReopen()
          }}
        >
          Reopen
        </button>
      ) : null}
    </li>
  )
}

function TopicsGroup({
  api,
  row,
  activeSession,
  closedOpen,
  newTopicOpen,
  error,
  draft,
  pending,
  focus,
  onFocused,
  onDraft,
  onSubmit,
  onCancel,
  onToggleClosed,
  onOpenTopic,
  openHandler,
  onReopen,
}: {
  api: ApiClient
  row: AgentRow
  activeSession: string | null
  closedOpen: boolean
  newTopicOpen: boolean
  error: string | null
  draft: string
  pending: boolean
  focus: boolean
  onFocused: () => void
  onDraft: (value: string) => void
  onSubmit: (value: string) => void
  onCancel: () => void
  onToggleClosed: () => void
  onOpenTopic: (topic: { session_id: string }) => void
  openHandler: { current: OpenHandler | null }
  onReopen: (topic: ClosedTopic) => void
}) {
  const closed = useInfiniteQuery(closedTopicsQuery(api, row.agent_id, closedOpen))
  const inputRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!focus || !inputRef.current || pending) return
    const input = inputRef.current
    input.focus()
    input.setSelectionRange(input.value.length, input.value.length)
    onFocused()
  }, [focus, pending, onFocused])

  const openClick = (topic: { session_id: string }) => (e: MouseEvent<HTMLAnchorElement>) => {
    if (!openHandler.current || !plainClick(e)) return
    e.preventDefault()
    onOpenTopic(topic)
  }
  const closedTopics = (closed.data?.pages ?? []).flatMap((page) =>
    page.data.filter((t) => t.kind === 'topic' && t.closed_at),
  )
  const failed = closed.isError
  const note = closed.isPending
    ? 'Loading...'
    : failed && closedTopics.length === 0
      ? ''
      : closedTopics.length === 0
        ? 'No done topics'
        : ''

  return (
    <li className="rail-topics-group" data-agent-id={row.agent_id}>
      <ul
        className="cloud-chat-list rail-topic-list"
        role="list"
        aria-label={`${row.agent_name} topics`}
      >
        {newTopicOpen ? (
          <li className="rail-topic-new">
            <form
              className="rail-topic-new-form"
              onSubmit={(e) => {
                e.preventDefault()
                onSubmit(inputRef.current?.value ?? '')
              }}
            >
              <input
                ref={inputRef}
                type="text"
                className="rail-topic-new-input"
                maxLength={400}
                placeholder="Topic title"
                data-agent-id={row.agent_id}
                disabled={pending}
                value={draft}
                onChange={(e) => onDraft(e.target.value)}
                aria-label={`New topic title for ${row.agent_name}`}
                onKeyDown={(e) => {
                  if (e.key !== 'Escape') return
                  e.preventDefault()
                  onCancel()
                }}
              />
            </form>
          </li>
        ) : null}
        {error ? (
          <li className="rail-topic-new-error" role="alert">
            {error}
          </li>
        ) : null}
        {(row.topics ?? []).map((topic) => (
          <TopicRow
            key={topic.session_id}
            row={row}
            topic={topic}
            closed={false}
            active={topic.session_id === activeSession}
            onOpen={openClick(topic)}
          />
        ))}
        <li className="rail-topics-closed">
          <button
            type="button"
            className="rail-topics-closed-toggle"
            aria-expanded={closedOpen}
            onClick={onToggleClosed}
          >
            {closedOpen ? 'Hide done topics' : 'Done topics'}
          </button>
        </li>
        {closedOpen && failed ? (
          <li className="rail-topics-note" role="alert">
            Done topics could not be loaded.{' '}
            <button
              type="button"
              className="rail-topics-closed-toggle"
              onClick={() => void closed.refetch()}
            >
              Retry
            </button>
          </li>
        ) : null}
        {closedOpen && note ? <li className="rail-topics-note">{note}</li> : null}
        {closedOpen && !note
          ? closedTopics.map((topic) => (
              <TopicRow
                key={topic.session_id}
                row={row}
                topic={topic}
                closed
                active={topic.session_id === activeSession}
                onOpen={openClick(topic)}
                onReopen={() => onReopen(topic)}
              />
            ))
          : null}
        {closedOpen && !note && closed.hasNextPage ? (
          <li className="rail-topics-closed">
            <button
              type="button"
              className="rail-topics-closed-toggle"
              onClick={() => void closed.fetchNextPage()}
            >
              Load more
            </button>
          </li>
        ) : null}
      </ul>
    </li>
  )
}

function ChannelRow({
  group,
  channel,
  active,
  onOpen,
}: {
  group: ChannelGroup
  channel: Channel
  active: boolean
  onOpen: (e: MouseEvent<HTMLAnchorElement>) => void
}) {
  const label = channelLabel(channel, group.agent_name)
  return (
    <li
      data-channel-id={channel.id}
      className={[
        'rail-channel-row',
        channel.agent_channel ? 'is-agent-channel' : '',
        channel.mentioned || (channel.unread > 0 && !channel.agent_channel) ? 'is-unread' : '',
        active ? 'is-active' : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <AppLink
        className="cloud-chat-list-link"
        href={`/chat?channel=${encodeURIComponent(channel.id)}`}
        title={label}
        aria-label={label}
        aria-current={active ? 'page' : undefined}
        onClick={onOpen}
      >
        <span className="rail-channel-hash" aria-hidden="true">
          {HASH}
        </span>
        <span className="rail-channel-text">
          <span className="cloud-chat-list-label rail-channel-name">{channel.name}</span>
          <span className="rail-channel-agent">
            {channel.agent_channel ? AGENT_CHANNEL_LINE : `with ${group.agent_name}`}
          </span>
        </span>
        {channel.sealed || (channel.blocked && !channel.agent_channel) ? (
          <span className="rail-channel-state">{channel.sealed ? 'hidden' : 'paused'}</span>
        ) : null}
        {channel.mentioned ? (
          <span className="rail-channel-mention" aria-hidden="true">
            @
          </span>
        ) : channel.unread > 0 && !channel.agent_channel ? (
          <span className="rail-agent-unread-dot" aria-hidden="true" />
        ) : null}
      </AppLink>
    </li>
  )
}
