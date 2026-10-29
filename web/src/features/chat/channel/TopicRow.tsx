import { ListRow } from '../../../patterns'
import type { ChannelThread } from './channelApi'

export const TopicRow = ({
  thread,
  selected,
  onSelect,
}: {
  thread: ChannelThread
  selected: boolean
  onSelect: (id: string) => void
}) => {
  const unread = !selected && thread.unread > 0
  const busy = thread.turn?.status === 'running'
  return (
    <li>
      <ListRow
        title={thread.title}
        selected={selected}
        aria-label={`${thread.title}${unread ? ', unread messages' : ''}${busy ? ', the agent is answering' : ''}`}
        onClick={() => onSelect(thread.id)}
        trailing={
          unread ? (
            <span aria-hidden className="tw:inline-block tw:size-2 tw:rounded-full tw:bg-primary" />
          ) : undefined
        }
      />
    </li>
  )
}
