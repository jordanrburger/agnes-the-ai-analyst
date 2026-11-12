import { useEffect, useMemo, useRef, useState } from 'react'
import { Note, StateView } from '../../../patterns'
import type { Channel, ChannelMember } from '../../channels/api'
import type { ChannelThread, ChannelViewClient } from './channelApi'
import { ChannelComposer } from './ChannelComposer'
import { LOAD_CHANNEL_FAILED, agentNameOf, failureText, isManager } from './channelCopy'
import { askStateOf } from './composerState'
import { NEW_HIGHLIGHT_MS, newDividerOf } from './divider'
import { earlierLabel, firstSeqOf, type Feed } from './feed'
import { mentionTargets } from './mentions'
import { MessageList } from './MessageList'
import { ThreadHead } from './ThreadHead'
import { freshUnreadFrom, initialNewFrom, rememberUnreadFrom } from './unreadFrom'
import { useDebouncedCall } from './useDebouncedCall'
import { useReadMarker } from './useReadMarker'
import { useScrollAnchor } from './useScrollAnchor'
import { useSeenTo } from './useSeenTo'
import { useThreadActions } from './useThreadActions'
import { WorkingLine } from './WorkingLine'

const RAIL_REFRESH_MS = 400

export const ThreadPane = ({
  client,
  channel,
  thread,
  feed,
  feedError,
  members,
  viewerEmail,
  deepLink,
  onRailChange,
  label,
  composerNote,
}: {
  client: ChannelViewClient
  channel: Channel
  thread: ChannelThread
  feed: Feed | undefined
  feedError: unknown
  members: readonly ChannelMember[]
  viewerEmail: string | undefined
  deepLink: boolean
  onRailChange: (() => void) | undefined
  label?: string
  composerNote?: string | null
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const actions = useThreadActions({ client, channelId: channel.id, thread })
  const viewerId = channel.viewer_user_id ?? null
  const messages = useMemo(() => feed?.messages ?? [], [feed])
  const firstSeq = feed ? firstSeqOf(feed) : 0
  const lastSeq = messages[messages.length - 1]?.seq ?? 0
  const { seenTo, register } = useSeenTo(scrollRef, lastSeq)
  const notifyRail = useDebouncedCall(onRailChange, RAIL_REFRESH_MS)
  useReadMarker({
    client,
    channelId: channel.id,
    threadId: thread.id,
    feed,
    seenTo,
    onMarked: notifyRail,
  })
  const onScroll = useScrollAnchor(scrollRef, firstSeq, lastSeq)

  const [newFrom] = useState(() =>
    initialNewFrom(thread.read_seq, deepLink ? freshUnreadFrom(thread.id) : null),
  )
  const [cap, setCap] = useState<number | null>(null)
  if (cap === null && feed) setCap(lastSeq)
  const [highlight, setHighlight] = useState(true)
  useEffect(() => {
    const timer = window.setTimeout(() => setHighlight(false), NEW_HIGHLIGHT_MS)
    return () => window.clearTimeout(timer)
  }, [])
  useEffect(() => {
    if (thread.message_count > thread.read_seq) rememberUnreadFrom(thread.id, thread.read_seq)
  }, [thread.id, thread.message_count, thread.read_seq])

  const divider = useMemo(
    () =>
      newDividerOf(
        messages.filter((m) => cap !== null && m.seq <= cap),
        newFrom,
        viewerId,
        new Date(),
      ),
    [messages, newFrom, viewerId, cap],
  )
  const targets = useMemo(
    () => mentionTargets(members, channel.agent_slug),
    [members, channel.agent_slug],
  )

  const closed = feed?.closed ?? Boolean(thread.closed_at)
  const turn = feed?.turn ?? null
  const archived = channel.status === 'archived'
  const ask = askStateOf(channel, turn !== null, closed)
  const agentName = agentNameOf(channel)
  const turnActor = turn && turn.actor_user_id === viewerId ? 'You' : turn?.actor_name || 'A member'

  return (
    <section
      aria-label="Thread"
      className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-3"
    >
      <ThreadHead
        title={label ?? thread.title}
        closed={closed}
        archived={archived}
        busy={actions.updating}
        fixed={label !== undefined}
        onRename={actions.rename}
        onSetClosed={actions.setClosed}
      />
      {feed ? (
        <MessageList
          scrollRef={scrollRef}
          onScroll={onScroll}
          messages={messages}
          earlierLabel={earlierLabel(feed)}
          loadingEarlier={actions.loadingEarlier}
          onLoadEarlier={() => void actions.loadEarlier(firstSeq)}
          divider={divider}
          highlight={highlight}
          agentName={agentName}
          agentId={channel.agent_id}
          viewerId={viewerId}
          viewerEmail={viewerEmail}
          targets={targets}
          register={register}
        />
      ) : feedError ? (
        <Note tone="danger">{failureText(feedError, LOAD_CHANNEL_FAILED)}</Note>
      ) : (
        <StateView state="loading" message="Loading messages" />
      )}
      {turn && (
        <WorkingLine
          text={`${turnActor} asked ${agentName}. It is working on an answer and will post it here when it is finished.`}
          canStop={turn.actor_user_id === viewerId || isManager(channel)}
          stopping={actions.stopping}
          onStop={() => void actions.stop(turn.id)}
        />
      )}
      {actions.error && <Note tone="danger">{actions.error}</Note>}
      {composerNote ? (
        <Note tone="neutral">{composerNote}</Note>
      ) : (
        <ChannelComposer
          channel={channel}
          members={members}
          ask={ask}
          closed={closed}
          sending={actions.sending}
          onSend={actions.send}
          onRefused={actions.reportError}
        />
      )}
    </section>
  )
}
