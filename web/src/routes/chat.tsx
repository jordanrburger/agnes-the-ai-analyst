import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo } from 'react'
import { StateView } from '../patterns'
import { chatApi } from '../features/chat/api'
import { EARLIER_CONVERSATION_NOTE, useWorkflowSession } from '../features/chat/useWorkflowSession'
import type { DesignerConversation } from '../features/chat/workflowPropose'
import { ChannelScreen } from '../features/chat/ChannelScreen'
import { ChatHandoffPending } from '../features/chat/ChatHandoffPending'
import { ChatPage } from '../features/chat/ChatPage'
import { chatSettings } from '../features/chat/chatSettings'
import type { DiscussSearch } from '../features/chat/discussLink'
import { StreamSealingContext } from '../features/chat/streamSealing'
import { useOpenChatEvent } from '../features/chat/useOpenChatEvent'

type ChatSearch = DiscussSearch & {
  preview?: string
  channel?: string
  channel_thread?: string
  workflow?: string
  propose?: string
  send?: string
  fresh?: string
  earlier?: string
}

const KEYS: readonly (keyof ChatSearch)[] = [
  'session',
  'agent',
  'artifact',
  'data_app',
  'ask',
  'v',
  'comment',
  'action_preview',
  'action',
  'q',
  'preview',
  'channel',
  'channel_thread',
  'workflow',
  'propose',
  'send',
  'fresh',
  'earlier',
]

const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined)

const validateSearch = (raw: Record<string, unknown>): ChatSearch =>
  Object.fromEntries(
    KEYS.flatMap((key) => {
      const value = text(raw[key])
      return value === undefined ? [] : [[key, value]]
    }),
  )

const withoutKeys = (search: ChatSearch, drop: readonly string[]): ChatSearch =>
  Object.fromEntries(Object.entries(search).filter(([key]) => !drop.includes(key)))

export const Route = createFileRoute('/chat')({
  validateSearch,
  component: SealedChatRoute,
  pendingComponent: ChatHandoffPending,
  pendingMs: 0,
  pendingMinMs: 0,
})

function SealedChatRoute() {
  const { bootstrap } = Route.useRouteContext()
  return (
    <StreamSealingContext.Provider value={bootstrap.chat_stream_block_sealing !== false}>
      <ChatRoute />
    </StreamSealingContext.Provider>
  )
}

function ChatRoute() {
  const { api, bootstrap, embedded } = Route.useRouteContext()
  const framed = embedded === true || bootstrap.framed === true
  const search = Route.useSearch()
  const { session, agent, preview, channel, channel_thread: thread, workflow } = search
  const proposing = framed && !!workflow && search.propose === '1'
  const pane = workflow ? { workflow, ...(proposing ? { propose: '1' } : {}) } : {}
  const paneAgent = {
    ...(framed && agent ? { agent } : {}),
    ...pane,
  }
  const client = useMemo(() => chatApi(api), [api])
  const conversation: DesignerConversation =
    search.earlier === '1' ? 'earlier' : search.fresh === '1' ? 'new' : 'current'
  const { state: designer, startOver } = useWorkflowSession(client, workflow, conversation)
  const navigate = Route.useNavigate()
  const dropFresh = !!workflow && search.fresh !== undefined && designer.status !== 'resolving'
  useEffect(() => {
    if (dropFresh) void navigate({ search: (prev) => withoutKeys(prev, ['fresh']), replace: true })
  }, [dropFresh, navigate])
  const settings = chatSettings(bootstrap)
  const onThreadChange = useCallback(
    (id: string | null) => {
      if ((id ?? undefined) === thread) return
      void navigate({
        search: { ...(channel ? { channel } : {}), ...(id ? { channel_thread: id } : {}) },
        replace: true,
      })
    },
    [channel, thread, navigate],
  )
  useOpenChatEvent((id) => void navigate({ search: { session: id, ...paneAgent } }))
  if (channel || thread) {
    return (
      <ChannelScreen
        api={api}
        channelId={channel ?? ''}
        threadId={thread ?? null}
        viewerEmail={settings.viewer.email}
        brand={settings.brand}
        agentPanel={bootstrap.flags?.guards.agent_panel === true}
        channelsOn={bootstrap.flags?.guards.chat_channels !== false}
        onThreadChange={onThreadChange}
        onLeave={() => void navigate({ search: {} })}
      />
    )
  }
  if (workflow && designer.status !== 'ready') {
    return designer.status === 'refused' ? (
      <StateView state="blocked" message={designer.message} />
    ) : (
      <StateView state="loading" message="Opening the designer chat…" />
    )
  }
  return (
    <ChatPage
      api={api}
      workflow={workflow}
      proposeEdits={proposing}
      sendQuestion={proposing && search.send === '1'}
      chatId={workflow && designer.status === 'ready' ? designer.chatId : (session ?? null)}
      readOnlyReason={
        workflow && designer.status === 'ready' && designer.viewing === 'earlier'
          ? EARLIER_CONVERSATION_NOTE
          : undefined
      }
      sessionTitle={
        workflow && designer.status === 'ready' ? (designer.title ?? undefined) : undefined
      }
      onCannotContinue={workflow ? startOver : undefined}
      {...settings}
      landingPreview={preview ?? null}
      embeddedAgent={framed ? (agent ?? null) : null}
      link={search}
      onCreated={(id) => void navigate({ search: { session: id, ...paneAgent }, replace: true })}
      onOpen={(id) => void navigate({ search: { session: id, ...paneAgent } })}
      onClearLink={() => void navigate({ search: pane, replace: true })}
      onClearQuestion={() =>
        void navigate({ search: (prev) => withoutKeys(prev, ['q', 'send']), replace: true })
      }
      onClearAgent={() =>
        void navigate({ search: (prev) => withoutKeys(prev, ['agent', 'q']), replace: true })
      }
      onNewChat={() => void navigate({ search: { ...paneAgent } })}
    />
  )
}
