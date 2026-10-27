import { ListRow, Note } from '../../../patterns'
import type { Channel, ChannelMember } from '../../channels/api'
import type { ChannelThread } from '../channel/channelApi'

const nameOf = (members: readonly ChannelMember[], userId: string): string => {
  const member = members.find((m) => m.user_id === userId)
  return member?.name || member?.email?.split('@')[0] || 'A member'
}

export const sessionThreadLabel = (
  channel: Channel,
  thread: ChannelThread,
  members: readonly ChannelMember[],
): string => {
  if (thread.id === channel.main_thread_id) return 'Main session'
  const owner = thread.member_session_user_id
  if (!owner) return thread.title
  return owner === channel.viewer_user_id ? 'Your session' : `${nameOf(members, owner)}'s session`
}

export const sessionComposerNote = (
  channel: Channel,
  thread: ChannelThread,
  members: readonly ChannelMember[],
): 'main' | { other: string } | null => {
  if (thread.id === channel.main_thread_id) return 'main'
  const owner = thread.member_session_user_id
  if (owner && owner !== channel.viewer_user_id) return { other: nameOf(members, owner) }
  return null
}

const order = (channel: Channel, threads: readonly ChannelThread[]): ChannelThread[] => {
  const rank = (t: ChannelThread) =>
    t.id === channel.main_thread_id
      ? 0
      : t.member_session_user_id === channel.viewer_user_id
        ? 1
        : 2
  return [...threads].sort((a, b) => rank(a) - rank(b))
}

export const SessionsAside = ({
  channel,
  threads,
  members,
  loadError,
  selectedId,
  onSelect,
}: {
  channel: Channel
  threads: readonly ChannelThread[]
  members: readonly ChannelMember[]
  loadError: string | null
  selectedId: string | null
  onSelect: (id: string) => void
}) => (
  <aside
    aria-label="Sessions"
    className="tw:flex tw:w-64 tw:shrink-0 tw:flex-col tw:gap-2 tw:overflow-y-auto"
  >
    <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Sessions</h3>
    {loadError && <Note tone="danger">{loadError}</Note>}
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
      {order(channel, threads).map((thread) => {
        const label = sessionThreadLabel(channel, thread, members)
        const unread = thread.id !== selectedId && thread.unread > 0
        return (
          <li key={thread.id}>
            <ListRow
              title={label}
              sub={thread.id === channel.main_thread_id ? 'The shared work' : undefined}
              selected={thread.id === selectedId}
              aria-label={`${label}${unread ? ', unread messages' : ''}`}
              onClick={() => onSelect(thread.id)}
              trailing={
                unread ? (
                  <span
                    data-unread-dot
                    aria-hidden
                    className="tw:inline-block tw:size-2 tw:rounded-full tw:bg-primary"
                  />
                ) : undefined
              }
            />
          </li>
        )
      })}
    </ul>
  </aside>
)
