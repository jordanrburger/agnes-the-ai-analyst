import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Note, StateView } from '../../../patterns'
import { MAIN_SESSION_NOTE, otherSessionNote } from '../collab/collabCopy'
import { InvitationView } from '../collab/InvitationView'
import { SessionHeaderActions } from '../collab/SessionHeaderActions'
import { SessionsAside, sessionComposerNote, sessionThreadLabel } from '../collab/SessionsAside'
import { channelViewApi, type ChannelThread } from './channelApi'
import { ChannelBanner } from './ChannelBanner'
import {
  LOAD_CHANNEL_FAILED,
  LOAD_DONE_TOPICS_FAILED,
  LOAD_TOPICS_FAILED,
  NO_TOPICS,
  failureText,
  firstLockCode,
  statusBannerOf,
} from './channelCopy'
import { ChannelHeader } from './ChannelHeader'
import type { ChannelViewProps } from './ChannelView.types'
import { LockedView } from './LockedView'
import { ThreadPane } from './ThreadPane'
import { TopicsAside } from './TopicsAside'
import { useChannelData } from './useChannelData'
import { useThread, useThreadFeed } from './useThreadFeed'

const HIDDEN_SETTINGS = new Set(['channel_not_found', 'not_a_member'])
const COLLABORATIVE = 'collaborative_session'

export const ChannelSection = ({ children }: { children: ReactNode }) => (
  <section
    aria-label="Channel"
    className="tw:flex tw:h-full tw:min-h-0 tw:w-full tw:flex-col tw:gap-3 tw:p-4"
  >
    {children}
  </section>
)

export const ChannelBody = ({
  api,
  channelId,
  viewerEmail,
  agentPanel,
  onLeave,
  threadId: initialThreadId = null,
  onThreadChange,
  onRailChange,
}: ChannelViewProps) => {
  const client = useMemo(() => channelViewApi(api), [api])
  const [initialThread] = useState(initialThreadId)
  const [picked, setPicked] = useState<string | null>(initialThreadId)
  const [linked, setLinked] = useState<string | null>(initialThreadId)
  if (initialThreadId !== linked) {
    setLinked(initialThreadId)
    if (initialThreadId !== null) setPicked(initialThreadId)
  }
  const [doneOpen, setDoneOpen] = useState(false)
  const data = useChannelData(client, channelId, doneOpen, agentPanel)
  const first = data.threads?.[0]?.id ?? null
  if (picked === null && first !== null) setPicked(first)
  const threadId = picked
  const thread = useThread(client, threadId)
  const feed = useThreadFeed(client, thread.data)
  const lock = firstLockCode([data.channelError, data.threadsError, thread.error, feed.error])

  useEffect(() => {
    onThreadChange?.(threadId)
  }, [threadId, onThreadChange])
  useEffect(() => {
    if (lock) onRailChange?.()
  }, [lock, onRailChange])

  const channel = data.channel
  const banner = channel && !lock ? statusBannerOf(channel) : null
  const collaborative = channel?.kind === COLLABORATIVE
  const noteFor = (open: ChannelThread): string | null => {
    if (!channel || !collaborative) return null
    const note = sessionComposerNote(channel, open, data.members)
    if (note === 'main') return MAIN_SESSION_NOTE
    return note ? otherSessionNote(note.other) : null
  }

  const main = () => {
    if (lock) {
      const locked = <LockedView code={lock} onLeave={onLeave} />
      return HIDDEN_SETTINGS.has(lock) ? (
        <InvitationView api={api} channelId={channelId} fallback={locked} onLeave={onLeave} />
      ) : (
        locked
      )
    }
    if (!channel) {
      return data.channelError ? (
        <Note tone="danger">{failureText(data.channelError, LOAD_CHANNEL_FAILED)}</Note>
      ) : (
        <StateView state="loading" message="Loading channel" />
      )
    }
    return (
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:gap-4">
        {collaborative ? (
          <SessionsAside
            channel={channel}
            threads={data.threads ?? []}
            members={data.members}
            loadError={data.threadsError && !data.threads ? LOAD_TOPICS_FAILED : null}
            selectedId={threadId}
            onSelect={setPicked}
          />
        ) : (
          <TopicsAside
            client={client}
            channelId={channelId}
            threads={data.threads ?? []}
            doneThreads={data.doneThreads}
            doneOpen={doneOpen}
            loadError={data.threadsError && !data.threads ? LOAD_TOPICS_FAILED : null}
            doneError={
              doneOpen && data.doneThreadsError && !data.doneThreads
                ? LOAD_DONE_TOPICS_FAILED
                : null
            }
            selectedId={threadId}
            onSelect={setPicked}
            onToggleDone={() => setDoneOpen((open) => !open)}
          />
        )}
        {thread.data ? (
          <ThreadPane
            key={thread.data.id}
            client={client}
            channel={channel}
            thread={thread.data}
            feed={feed.data}
            feedError={feed.error}
            members={data.members}
            viewerEmail={viewerEmail}
            deepLink={initialThread !== null && thread.data.id === initialThread}
            onRailChange={onRailChange}
            label={
              collaborative ? sessionThreadLabel(channel, thread.data, data.members) : undefined
            }
            composerNote={noteFor(thread.data)}
          />
        ) : thread.error ? (
          <Note tone="danger">{failureText(thread.error, LOAD_CHANNEL_FAILED)}</Note>
        ) : data.threads && data.threads.length === 0 ? (
          <StateView state="empty" message={NO_TOPICS} />
        ) : (
          <StateView state="loading" message="Loading messages" />
        )}
      </div>
    )
  }

  return (
    <ChannelSection>
      {channel && (
        <ChannelHeader
          channel={channel}
          members={data.members}
          panelAllowed={data.panelAllowed}
          showSettings={!collaborative && (!lock || !HIDDEN_SETTINGS.has(lock))}
          onMembersOpen={data.refetchMembers}
          kindLabel={collaborative ? 'Collaborative Session with ' : undefined}
          actions={
            collaborative && !lock ? (
              <SessionHeaderActions api={api} channel={channel} />
            ) : undefined
          }
        />
      )}
      {banner && <ChannelBanner banner={banner} />}
      {main()}
    </ChannelSection>
  )
}
