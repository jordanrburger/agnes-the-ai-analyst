import { Button } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState, type MouseEvent } from 'react'
import { AppLink } from '../../patterns'
import { conversationApi } from '../agent-conversation/api'
import type { TopicItem } from '../agent-conversation/model'

export const topicHref = (agentId: string, sessionId: string) =>
  `/agents?${new URLSearchParams({ open: agentId, session: sessionId })}`

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

function TopicLink({
  agentId,
  topic,
  current,
  done,
  onOpen,
}: {
  agentId: string
  topic: TopicItem
  current: boolean
  done?: boolean
  onOpen: (sessionId: string) => void
}) {
  const title = topic.title || 'Untitled topic'
  return (
    <AppLink
      href={topicHref(agentId, topic.session_id)}
      className="agents-topic"
      aria-current={current ? 'true' : undefined}
      data-unread={(topic.unread && !done) || undefined}
      data-done={done || undefined}
      title={title}
      onClick={(e) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(topic.session_id)
      }}
    >
      <span className="agents-topic__name">{done ? `${title} · Done` : title}</span>
      {topic.unread && !done ? <span className="agents-topic__dot" aria-label="Unread" /> : null}
    </AppLink>
  )
}

export function TopicTree({
  agentId,
  agentName,
  topics,
  sessionId,
  onOpen,
  onNew,
}: {
  agentId: string
  agentName: string
  topics: TopicItem[]
  sessionId: string | null
  onOpen: (sessionId: string) => void
  onNew: () => void
}) {
  const [showDone, setShowDone] = useState(false)
  const done = useQuery({
    queryKey: ['agent-topics-done', agentId],
    queryFn: () => conversationApi.doneTopics(agentId),
    enabled: showDone,
    retry: false,
  })
  const open = topics.filter((t) => !t.closed_at)
  const doneShown = showDone ? (done.data ?? []) : []
  return (
    <div className="agents-topics" role="group" aria-label={`Topics with ${agentName}`}>
      {open.map((t) => (
        <TopicLink
          key={t.session_id}
          agentId={agentId}
          topic={t}
          current={t.session_id === sessionId}
          onOpen={onOpen}
        />
      ))}
      {doneShown.map((t) => (
        <TopicLink
          key={t.session_id}
          agentId={agentId}
          topic={t}
          current={t.session_id === sessionId}
          done
          onOpen={onOpen}
        />
      ))}
      <div className="agents-topics__actions">
        <Button type="button" variant="invisible" size="small" onClick={onNew}>
          <PlusIcon aria-hidden size={14} />
          New topic
        </Button>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-expanded={showDone}
          onClick={() => setShowDone((v) => !v)}
        >
          {showDone ? 'Hide done topics' : 'Done topics'}
        </Button>
      </div>
    </div>
  )
}
