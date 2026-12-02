import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { CheckIcon, HistoryIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { conversationApi, DONE_TOPICS_KEY } from '../agent-conversation/api'
import {
  historyLabel,
  type ConversationListItem,
  type TopicItem,
} from '../agent-conversation/model'
import { topicTitle } from './topicMenu'

export const CONVERSATION_HISTORY_KEY = 'agent-conversations'
const TOPICS_KEY = 'agent-topics-list'

const ROW = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 16,
  width: '100%',
} as const

const DOT = {
  width: 7,
  height: 7,
  borderRadius: '50%',
  background: 'currentColor',
  opacity: 0.7,
  flex: 'none',
} as const

const NO_TOPICS: TopicItem[] = []

export function ConversationHistory({
  agentId,
  currentId,
  onPick,
  topicsOn = false,
  onPickTopic,
}: {
  agentId: string
  currentId: string | null
  onPick: (item: ConversationListItem) => void
  topicsOn?: boolean
  onPickTopic?: (sessionId: string) => void
}) {
  const list = useQuery({
    queryKey: [CONVERSATION_HISTORY_KEY, agentId, currentId],
    queryFn: () => conversationApi.list(agentId),
    retry: false,
  })
  const withTopics = topicsOn && onPickTopic !== undefined
  const open = useQuery({
    queryKey: [TOPICS_KEY, agentId],
    queryFn: () => conversationApi.topics(agentId),
    enabled: withTopics,
    retry: false,
  })
  const done = useQuery({
    queryKey: [DONE_TOPICS_KEY, agentId],
    queryFn: () => conversationApi.doneTopics(agentId),
    enabled: withTopics,
    retry: false,
  })
  const items = list.data?.items ?? []
  const openTopics = withTopics ? (open.data ?? NO_TOPICS) : NO_TOPICS
  const doneTopics = withTopics ? (done.data ?? NO_TOPICS) : NO_TOPICS
  const hasTopics = openTopics.length + doneTopics.length > 0
  if (!hasTopics && !items.some((item) => item.id !== currentId)) return null
  const topicItem = (topic: TopicItem) => (
    <DropdownMenu.Item key={topic.session_id} onSelect={() => onPickTopic?.(topic.session_id)}>
      <span style={ROW}>
        {topicTitle(topic.title)}
        {topic.session_id === currentId ? (
          <CheckIcon aria-hidden size={14} />
        ) : topic.unread ? (
          <span style={DOT} aria-label="Unread" />
        ) : null}
      </span>
    </DropdownMenu.Item>
  )
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" aria-label="Conversation history">
          <HistoryIcon aria-hidden />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {openTopics.length > 0 ? (
          <DropdownMenu.Group>
            <DropdownMenu.Label>Topics</DropdownMenu.Label>
            {openTopics.map(topicItem)}
          </DropdownMenu.Group>
        ) : null}
        {doneTopics.length > 0 ? (
          <DropdownMenu.Group>
            <DropdownMenu.Label>Done topics</DropdownMenu.Label>
            {doneTopics.map(topicItem)}
          </DropdownMenu.Group>
        ) : null}
        {hasTopics ? <DropdownMenu.Separator /> : null}
        {items.map((item) => (
          <DropdownMenu.Item key={item.id} onSelect={() => onPick(item)}>
            <span style={ROW}>
              {item.live && hasTopics ? 'Main conversation' : historyLabel(item)}
              {item.id === currentId ? <CheckIcon aria-hidden size={14} /> : null}
            </span>
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
