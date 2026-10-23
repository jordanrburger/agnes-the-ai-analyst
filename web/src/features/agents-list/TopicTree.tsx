import { Button, ButtonInline } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState, type MouseEvent } from 'react'
import {
  BranchItem,
  BranchList,
  ListRow,
  ListSearch,
  matchesAllTerms,
  OverflowMenu,
  QUICK_FILTER_THRESHOLD,
  StatusMark,
} from '../../patterns'
import { conversationApi, DONE_TOPICS_KEY } from '../agent-conversation/api'
import type { TopicItem } from '../agent-conversation/model'

export const topicHref = (agentId: string, sessionId: string) =>
  `/agents?${new URLSearchParams({ open: agentId, session: sessionId })}`

export interface TopicActions {
  onRename: (topic: TopicItem) => void
  onDone: (topic: TopicItem) => void
  onReopen: (topic: TopicItem) => void
}

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

function TopicRow({
  agentId,
  topic,
  current,
  done,
  onOpen,
  actions,
}: {
  agentId: string
  topic: TopicItem
  current: boolean
  done?: boolean
  onOpen: (sessionId: string) => void
  actions: TopicActions
}) {
  const title = topic.title || 'Untitled topic'
  const unread = topic.unread && !done
  return (
    <ListRow
      href={topicHref(agentId, topic.session_id)}
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(topic.session_id)
      }}
      clamp={1}
      title={title}
      tooltip={title}
      selected={current}
      strong={unread}
      muted={done}
      trailing={unread ? <StatusMark tone="found" label="Unread" bare /> : undefined}
      actionReveal="hover"
      action={
        <OverflowMenu
          label={`More actions for ${title}`}
          variant="invisible"
          items={[
            { label: 'Rename…', onSelect: () => actions.onRename(topic) },
            done
              ? { label: 'Reopen', onSelect: () => actions.onReopen(topic) }
              : { label: 'Mark done', onSelect: () => actions.onDone(topic) },
          ]}
        />
      }
    />
  )
}

export function TopicTree({
  agentId,
  agentName,
  topics,
  sessionId,
  onOpen,
  onNew,
  actions,
}: {
  agentId: string
  agentName: string
  topics: TopicItem[]
  sessionId: string | null
  onOpen: (sessionId: string) => void
  onNew: () => void
  actions: TopicActions
}) {
  const [showDone, setShowDone] = useState(false)
  const done = useQuery({
    queryKey: [DONE_TOPICS_KEY, agentId],
    queryFn: () => conversationApi.doneTopics(agentId),
    retry: false,
  })
  const [term, setTerm] = useState('')
  const allOpen = topics.filter((t) => !t.closed_at)
  const allDone = done.data ?? []
  const [hiddenFor, setHiddenFor] = useState<string | null>(null)
  const needle = term.trim()
  const hit = (t: TopicItem) => matchesAllTerms(t.title || 'Untitled topic', needle)
  const open = allOpen.filter(hit)
  const doneTopics = allDone.filter(hit)
  const viewingDone = !!sessionId && allDone.some((t) => t.session_id === sessionId)
  const searchable =
    !!needle || allOpen.length + (showDone ? allDone.length : 0) > QUICK_FILTER_THRESHOLD
  const expanded = showDone || (!!needle && doneTopics.length > 0 && hiddenFor !== needle)
  useEffect(() => {
    if (viewingDone) setShowDone(true)
  }, [viewingDone])
  return (
    <div className="agents-topics">
      <BranchList label={`Topics with ${agentName}`}>
        {searchable ? (
          <BranchItem through>
            <div className="agents-topics__search">
              <ListSearch
                count={allOpen.length + (showDone || needle ? allDone.length : 0)}
                noun={{ one: 'topic', other: 'topics' }}
                value={term}
                onChange={setTerm}
              />
            </div>
          </BranchItem>
        ) : null}
        {needle && open.length === 0 && doneTopics.length === 0 ? (
          <BranchItem through>
            <p className="agents-topics__empty">No topics match</p>
          </BranchItem>
        ) : null}
        {open.map((t) => (
          <BranchItem key={t.session_id} current={t.session_id === sessionId}>
            <TopicRow
              agentId={agentId}
              topic={t}
              current={t.session_id === sessionId}
              onOpen={onOpen}
              actions={actions}
            />
          </BranchItem>
        ))}
        <BranchItem>
          <div className="agents-topics__actions">
            <Button type="button" variant="invisible" size="small" onClick={onNew}>
              <PlusIcon aria-hidden size={14} />
              New topic
            </Button>
            {doneTopics.length > 0 ? (
              <ButtonInline
                color="muted"
                aria-expanded={expanded}
                aria-label={expanded ? 'Hide done topics' : `Show ${doneTopics.length} done topics`}
                onClick={() => {
                  setShowDone(!expanded)
                  setHiddenFor(expanded && needle ? needle : null)
                }}
              >
                {expanded ? 'Hide done' : `${doneTopics.length} done`}
              </ButtonInline>
            ) : null}
          </div>
        </BranchItem>
      </BranchList>
      {expanded && doneTopics.length > 0 ? (
        <div className="agents-topics__done" role="group" aria-label="Done topics">
          <p className="agents-topics__label">Done</p>
          {doneTopics.map((t) => (
            <TopicRow
              key={t.session_id}
              agentId={agentId}
              topic={t}
              current={t.session_id === sessionId}
              done
              onOpen={onOpen}
              actions={actions}
            />
          ))}
        </div>
      ) : null}
    </div>
  )
}
