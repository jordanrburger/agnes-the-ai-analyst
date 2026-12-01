import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { Fragment, useEffect, useState, type MouseEvent } from 'react'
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
import { topicTitle } from '../chat/topicMenu'
import type { TopicItem } from '../agent-conversation/model'
import { useLookNext } from '../../patterns/look'
import { useUrlSearchTerm } from '../../patterns/listState'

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
  const title = topicTitle(topic.title)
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
          size="icon-xs"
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
  actions,
  doneMode = 'toggle',
}: {
  agentId: string
  agentName: string
  topics: TopicItem[]
  sessionId: string | null
  onOpen: (sessionId: string) => void
  actions: TopicActions
  doneMode?: 'toggle' | 'shown' | 'hidden'
}) {
  const lookNext = useLookNext()
  const [showDone, setShowDone] = useState(false)
  const done = useQuery({
    queryKey: [DONE_TOPICS_KEY, agentId],
    queryFn: () => conversationApi.doneTopics(agentId),
    enabled: doneMode !== 'hidden' || sessionId !== null,
    retry: false,
  })
  const { term, setTerm } = useUrlSearchTerm('topics_q', {
    count: done.isPending
      ? undefined
      : topics.filter((t) => !t.closed_at).length + (done.data?.length ?? 0),
  })
  const allOpen = topics.filter((t) => !t.closed_at)
  const allDone = done.data ?? []
  const [hiddenFor, setHiddenFor] = useState<string | null>(null)
  const needle = term.trim()
  const hit = (t: TopicItem) => matchesAllTerms(topicTitle(t.title), needle)
  const open = allOpen.filter(hit)
  const doneTopics = allDone.filter(hit)
  const viewingDone = !!sessionId && allDone.some((t) => t.session_id === sessionId)
  const found = !!needle && doneTopics.length > 0
  const expanded =
    doneMode === 'shown'
      ? true
      : doneMode === 'hidden'
        ? viewingDone || found
        : showDone || (found && hiddenFor !== needle)
  const searchable =
    (!!needle && allOpen.length + allDone.length > 0) ||
    allOpen.length + (expanded ? allDone.length : 0) > QUICK_FILTER_THRESHOLD
  useEffect(() => {
    if (viewingDone) setShowDone(true)
  }, [viewingDone])
  const searchNode = searchable ? (
    <div className="agents-topics__search">
      <ListSearch
        count={allOpen.length + (expanded || needle ? allDone.length : 0)}
        noun={{ one: 'topic', other: 'topics' }}
        value={term}
        onChange={setTerm}
      />
    </div>
  ) : null
  const emptyNode =
    needle &&
    allOpen.length + allDone.length > 0 &&
    open.length === 0 &&
    doneTopics.length === 0 ? (
      <p className="agents-topics__empty">No topics match</p>
    ) : null
  const topicRow = (t: TopicItem) => (
    <TopicRow
      agentId={agentId}
      topic={t}
      current={t.session_id === sessionId}
      onOpen={onOpen}
      actions={actions}
    />
  )
  const actionsNode =
    doneMode === 'toggle' && doneTopics.length > 0 ? (
      <div className="agents-topics__actions">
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
      </div>
    ) : null
  const doneNode =
    expanded && doneTopics.length > 0 ? (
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
    ) : null
  if (!searchNode && !emptyNode && open.length === 0 && !actionsNode && !doneNode) return null
  if (!lookNext)
    return (
      <div className="agents-topics" role="group" aria-label={`Topics with ${agentName}`}>
        {searchNode}
        {emptyNode}
        {open.map((t) => (
          <Fragment key={t.session_id}>{topicRow(t)}</Fragment>
        ))}
        {actionsNode}
        {doneNode}
      </div>
    )
  return (
    <div className="agents-topics">
      <BranchList label={`Topics with ${agentName}`}>
        {searchNode ? <BranchItem through>{searchNode}</BranchItem> : null}
        {emptyNode ? <BranchItem through>{emptyNode}</BranchItem> : null}
        {open.map((t) => (
          <BranchItem key={t.session_id} current={t.session_id === sessionId}>
            {topicRow(t)}
          </BranchItem>
        ))}
        {actionsNode ? <BranchItem>{actionsNode}</BranchItem> : null}
      </BranchList>
      {doneNode}
    </div>
  )
}
