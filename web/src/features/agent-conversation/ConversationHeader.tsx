import { Button, DropdownMenu } from '@keboola/design'
import { CheckIcon, ChevronDownIcon, PanelRightIcon } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { OverflowMenu, StatusMark, useNarrow, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useLookNext } from '../../patterns/look'
import { useAvatarLife } from '../../patterns/motion'
import {
  agentDisplayName,
  agentStatus,
  builderHref,
  faceState,
  rowStatus,
  isRecipient,
  isUnpublished,
  runOutcome,
  type AgentIndexRow,
} from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { canChangeLook } from '../agents-list/AgentLookDialog'
import { conversationApi, DONE_TOPICS_KEY } from './api'
import {
  historyLabel,
  openLive,
  openSession,
  openTopic,
  statusLine,
  topicAction,
  topicsEnabled,
  type ConversationDetail,
  type ConversationListItem,
  type TopicItem,
} from './model'

export const HISTORY_KEY = 'agent-conversations'
export const TOPICS_KEY = 'agent-topics'

function topicLimitWords(err: unknown): string {
  const detail =
    err instanceof ApiError
      ? (err.detail as { code?: string; limit?: number } | undefined)
      : undefined
  if (detail?.code === 'topic_limit_reached')
    return detail.limit
      ? `You already have ${detail.limit} open topics with this agent. Mark one done to open another.`
      : 'You already have the most open topics allowed with this agent. Mark one done to open another.'
  return 'The topic could not be started. Try again.'
}

export async function startTopic(agentId: string, onCreated: (topic: TopicItem) => void) {
  const prompt = (
    window as unknown as {
      promptModal?: (o: Record<string, string>) => Promise<string | null>
    }
  ).promptModal
  if (typeof prompt !== 'function') return
  const raw = await prompt({
    title: 'New topic',
    message: 'A topic keeps its own history next to your main conversation with this agent.',
    placeholder: 'Topic title',
    confirmText: 'Start topic',
  })
  if (raw === null || raw === undefined) return
  const title = raw.trim()
  if (!title) {
    toast('Give the topic a title to start it.', 'info')
    return
  }
  try {
    onCreated(await conversationApi.newTopic(agentId, title))
  } catch (err) {
    toast(topicLimitWords(err), 'error')
  }
}

function Switcher({
  detail,
  topics,
  done,
  history,
  onTopicsChanged,
}: {
  detail: ConversationDetail
  topics: TopicItem[] | null | undefined
  done: TopicItem[]
  history: ConversationListItem[]
  onTopicsChanged: () => void
}) {
  const topic = detail.topic
  const open = (topics ?? []).filter((t) => !t.closed_at)
  const earlier = history.filter((item) => !item.live)
  const label = topic
    ? topic.closed
      ? `${topic.title} · Done`
      : topic.title
    : detail.readOnly
      ? 'Earlier chat'
      : 'Main conversation'
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" className="agent-conv-switch">
          <span className="agent-conv-switch__label">{label}</span>
          <ChevronDownIcon aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        <DropdownMenu.Item onSelect={() => openLive(detail.agentId)}>
          <span className="agent-conv-menu__row">
            Main conversation
            {!topic && !detail.readOnly ? <CheckIcon aria-hidden size={14} /> : null}
          </span>
        </DropdownMenu.Item>
        {open.map((t) => (
          <DropdownMenu.Item key={t.session_id} onSelect={() => openTopic(detail.agentId, t)}>
            <span className="agent-conv-menu__row">
              <span className={t.unread ? 'agent-conv-menu__unread' : undefined}>
                {t.title || 'Untitled topic'}
              </span>
              {t.session_id === detail.sessionId ? <CheckIcon aria-hidden size={14} /> : null}
            </span>
          </DropdownMenu.Item>
        ))}
        {topics ? (
          <DropdownMenu.Item
            onSelect={() =>
              void startTopic(detail.agentId, (created) => {
                onTopicsChanged()
                openTopic(detail.agentId, created)
              })
            }
          >
            New topic…
          </DropdownMenu.Item>
        ) : null}
        {topic ? (
          <>
            <DropdownMenu.Separator />
            <DropdownMenu.Item onSelect={() => topicAction('rename')}>
              Rename topic…
            </DropdownMenu.Item>
            <DropdownMenu.Item onSelect={() => topicAction(topic.closed ? 'reopen' : 'close')}>
              {topic.closed ? 'Reopen topic' : 'Mark topic done'}
            </DropdownMenu.Item>
          </>
        ) : null}
        {done.length > 0 ? (
          <>
            <DropdownMenu.Separator />
            {done.map((t) => (
              <DropdownMenu.Item key={t.session_id} onSelect={() => openTopic(detail.agentId, t)}>
                <span className="agent-conv-menu__row agent-conv-menu__done">
                  {`${t.title || 'Untitled topic'} · Done`}
                  {t.session_id === detail.sessionId ? <CheckIcon aria-hidden size={14} /> : null}
                </span>
              </DropdownMenu.Item>
            ))}
          </>
        ) : null}
        {earlier.length > 0 ? (
          <>
            <DropdownMenu.Separator />
            {earlier.map((item) => (
              <DropdownMenu.Item key={item.id} onSelect={() => pickConversation(detail, item)}>
                <span className="agent-conv-menu__row">
                  {historyLabel(item)}
                  {item.id === detail.sessionId ? <CheckIcon aria-hidden size={14} /> : null}
                </span>
              </DropdownMenu.Item>
            ))}
          </>
        ) : null}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function History({ detail, items }: { detail: ConversationDetail; items: ConversationListItem[] }) {
  const current = detail.sessionId
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small">
          History
          <ChevronDownIcon aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {items.map((item) => (
          <DropdownMenu.Item key={item.id} onSelect={() => pickConversation(detail, item)}>
            <span className="agent-conv-menu__row">
              {historyLabel(item)}
              {item.id === current ? <CheckIcon aria-hidden size={14} /> : null}
            </span>
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function pickConversation(detail: ConversationDetail, item: ConversationListItem) {
  if (item.live) openLive(detail.agentId)
  else openSession(item.id, detail.agentId, item.archived)
}

function historyPainted(sessionId: string | null): boolean {
  return (
    window.parent === window ||
    sessionId === null ||
    (window as { __agnesPaintedChat?: string }).__agnesPaintedChat === sessionId
  )
}

function useHistoryPainted(sessionId: string | null): boolean {
  const [paintedId, setPaintedId] = useState<string | null>(null)
  useEffect(() => {
    const onRendered = (e: Event) => {
      if ((e as CustomEvent<{ chatId?: string }>).detail?.chatId === sessionId)
        setPaintedId(sessionId)
    }
    document.addEventListener('agnes:history-rendered', onRendered)
    const fallback = window.setTimeout(() => setPaintedId(sessionId), 4000)
    return () => {
      document.removeEventListener('agnes:history-rendered', onRendered)
      window.clearTimeout(fallback)
    }
  }, [sessionId])
  return historyPainted(sessionId) || paintedId === sessionId
}

function useNewestMessage() {
  const newest = useRef<HTMLElement | null>(null)
  const [key, setKey] = useState<string | undefined>(undefined)
  useEffect(() => {
    const list = document.getElementById('chat-messages')
    if (!list) return
    const read = () => {
      const all = list.querySelectorAll<HTMLElement>('article.msg')
      const last = all[all.length - 1] ?? null
      newest.current = last
      setKey(last ? (last.dataset.messageId ?? String(all.length)) : undefined)
    }
    read()
    const observer = new MutationObserver(read)
    observer.observe(list, { childList: true })
    return () => observer.disconnect()
  }, [])
  return { newest, key }
}

function pageDocument(): Document | null {
  try {
    return window.parent !== window ? window.parent.document : null
  } catch {
    return null
  }
}

export function ConversationHeader({
  agent,
  brand,
  schedules,
  detail,
  listShown = false,
  panelOpen,
  onShare,
  onSaveTemplate,
  onDuplicate,
  onDelete,
  onTogglePanel,
  onChangeLook,
  parentTopics,
}: {
  agent: AgentIndexRow
  brand: string
  schedules: ScheduleRow[]
  detail: ConversationDetail
  listShown?: boolean
  panelOpen: boolean
  onShare: () => void
  onSaveTemplate: () => void
  onDuplicate: () => void
  onDelete: () => void
  onTogglePanel?: () => void
  onChangeLook?: () => void
  parentTopics?: { items: TopicItem[] | null | undefined }
}) {
  const recipient = isRecipient(agent)
  const owner = !recipient && agent.mine && agent.ownership.kind === 'mine'
  const phone = useNarrow()
  const lookNext = useLookNext()
  const message = useNewestMessage()
  const life = useAvatarLife({
    running: agent.running,
    outcome: runOutcome(agent),
    lookAt: message.newest,
    lookKey: message.key,
  })
  const painted = useHistoryPainted(detail.sessionId)
  const list = useQuery({
    queryKey: [HISTORY_KEY, detail.agentId],
    queryFn: () => conversationApi.list(detail.agentId),
    enabled: painted,
    retry: false,
  })
  const conversations: ConversationListItem[] = list.data?.items ?? []
  const withTopics = topicsEnabled()
  const queryClient = useQueryClient()
  const topicsQuery = useQuery({
    queryKey: [
      TOPICS_KEY,
      detail.agentId,
      detail.sessionId,
      detail.topic?.title ?? null,
      detail.topic?.closed ?? null,
    ],
    queryFn: () => conversationApi.topics(detail.agentId),
    enabled: withTopics && painted && !parentTopics,
    retry: false,
  })
  const doneQuery = useQuery({
    queryKey: [DONE_TOPICS_KEY, detail.agentId, detail.sessionId, detail.topic?.closed ?? null],
    queryFn: () => conversationApi.doneTopics(detail.agentId),
    enabled: withTopics && painted,
    retry: false,
  })
  useEffect(() => {
    if (!withTopics) return
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: [TOPICS_KEY, detail.agentId] })
      void queryClient.invalidateQueries({ queryKey: [DONE_TOPICS_KEY, detail.agentId] })
    }
    const docs = [document, pageDocument()].filter((d): d is Document => !!d)
    for (const d of docs) d.addEventListener('agnes:agent-conversations-updated', refresh)
    return () => {
      for (const d of docs) d.removeEventListener('agnes:agent-conversations-updated', refresh)
    }
  }, [withTopics, queryClient, detail.agentId])
  const topics = !withTopics
    ? null
    : parentTopics
      ? parentTopics.items
      : topicsQuery.isSuccess
        ? topicsQuery.data
        : topicsQuery.isPending
          ? undefined
          : null
  const hasHistory = conversations.some((item) => item.id !== detail.sessionId)
  const showSwitcher = (withTopics || hasHistory) && !listShown
  const topic = detail.topic

  const named = !agent.is_default
  const topicItems: OverflowMenuItem[] =
    listShown && topic
      ? [
          { label: 'Rename topic…', onSelect: () => topicAction('rename') },
          topic.closed
            ? { label: 'Reopen topic', onSelect: () => topicAction('reopen') }
            : { label: 'Mark topic done', onSelect: () => topicAction('close') },
        ]
      : []
  const items: OverflowMenuItem[] = [
    ...topicItems,
    ...(owner && named && agent.editable
      ? [{ label: 'Edit agent', href: builderHref(agent) }]
      : []),
    ...(owner && onChangeLook && canChangeLook(agent)
      ? [{ label: 'Change look…', onSelect: onChangeLook }]
      : []),
    ...(owner && named ? [{ label: 'Save as template…', onSelect: onSaveTemplate }] : []),
    ...(named ? [{ label: 'Duplicate', onSelect: onDuplicate }] : []),
    ...(phone && hasHistory && !showSwitcher
      ? conversations
          .filter((item) => item.id !== detail.sessionId)
          .map((item) => ({
            label: `History: ${historyLabel(item)}`,
            onSelect: () => pickConversation(detail, item),
          }))
      : []),
    ...(owner && named && agent.deletable
      ? [{ label: 'Delete…', danger: true, onSelect: onDelete }]
      : []),
  ]
  if (topicItems.length > 0 && items.length > topicItems.length)
    items[topicItems.length] = { ...items[topicItems.length]!, separator: true }

  const name = agentDisplayName(agent, brand)
  const line = statusLine(agent, schedules, new Date(), phone)
  const loud = isRecipient(agent) ? null : rowStatus(agent)
  const said = line ? (
    <>
      {loud ? <StatusMark tone={loud.tone} bare /> : null}
      {loud ? ' ' : null}
      {line}
    </>
  ) : null
  return (
    <div className="agent-conv-header" data-tone={agentStatus(agent).tone}>
      {lookNext ? (
        <span ref={life.ref} className={life.className}>
          <AgentAvatar
            seed={agent.id}
            kind={agent.is_default ? 'default' : 'named'}
            size={40}
            state={faceState(agentStatus(agent))}
            flat={isUnpublished(agent)}
            outline={isUnpublished(agent)}
            look={agent.avatar}
          />
        </span>
      ) : (
        <AgentAvatar
          seed={agent.id}
          kind={agent.is_default ? 'default' : 'named'}
          size={32}
          state={agentStatus(agent).avatar}
          flat={isUnpublished(agent)}
          outline={isUnpublished(agent)}
          look={agent.avatar}
        />
      )}
      <div className="agent-conv-header__who">
        <h2 className="agent-conv-header__name">{name}</h2>
        {showSwitcher ? (
          <div className="agent-conv-header__sub">
            <Switcher
              detail={detail}
              topics={topics}
              done={doneQuery.data ?? []}
              history={conversations}
              onTopicsChanged={() => {
                void queryClient.invalidateQueries({ queryKey: [TOPICS_KEY, detail.agentId] })
                pageDocument()?.dispatchEvent(new CustomEvent('agnes:agent-conversations-updated'))
              }}
            />
            {line && !detail.topic ? <p className="agent-conv-header__line">{said}</p> : null}
          </div>
        ) : topic ? (
          <p className="agent-conv-header__line agent-conv-header__topic">
            {topic.closed ? `${topic.title} · Done` : topic.title}
          </p>
        ) : line ? (
          <p className="agent-conv-header__line">{said}</p>
        ) : null}
      </div>
      {detail.readOnly && !showSwitcher ? (
        <span className="agent-conv-header__earlier">Earlier conversation</span>
      ) : null}
      <div className="agent-conv-header__actions">
        {hasHistory && !phone && !showSwitcher ? (
          <History detail={detail} items={conversations} />
        ) : null}
        {detail.topic?.closed ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => topicAction('reopen')}
          >
            Reopen topic
          </Button>
        ) : null}
        {owner && named ? (
          <Button type="button" variant="secondary" size="small" onClick={onShare}>
            Share…
          </Button>
        ) : null}
        <OverflowMenu label="More actions" items={items} variant="invisible" />
        {onTogglePanel ? (
          <Button
            type="button"
            variant="invisible"
            size="icon"
            aria-label={panelOpen ? 'Hide agent panel' : 'Show agent panel'}
            aria-pressed={panelOpen}
            data-panel-toggle=""
            onClick={onTogglePanel}
          >
            <PanelRightIcon aria-hidden size={16} />
          </Button>
        ) : null}
      </div>
    </div>
  )
}
