import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { CheckIcon, HistoryIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { conversationApi } from '../agent-conversation/api'
import { historyLabel, type ConversationListItem } from '../agent-conversation/model'

export const CONVERSATION_HISTORY_KEY = 'agent-conversations'

const ROW = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 16,
  width: '100%',
} as const

export function ConversationHistory({
  agentId,
  currentId,
  onPick,
}: {
  agentId: string
  currentId: string | null
  onPick: (item: ConversationListItem) => void
}) {
  const list = useQuery({
    queryKey: [CONVERSATION_HISTORY_KEY, agentId, currentId],
    queryFn: () => conversationApi.list(agentId),
    retry: false,
  })
  const items = list.data?.items ?? []
  if (!items.some((item) => item.id !== currentId)) return null
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" aria-label="Conversation history">
          <HistoryIcon aria-hidden />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {items.map((item) => (
          <DropdownMenu.Item key={item.id} onSelect={() => onPick(item)}>
            <span style={ROW}>
              {historyLabel(item)}
              {item.id === currentId ? <CheckIcon aria-hidden size={14} /> : null}
            </span>
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
