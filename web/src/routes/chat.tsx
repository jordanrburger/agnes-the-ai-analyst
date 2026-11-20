import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo } from 'react'
import { StateView } from '../patterns'
import { chatApi } from '../features/chat/api'
import { EARLIER_CONVERSATION_NOTE, useWorkflowSession } from '../features/chat/useWorkflowSession'
import type { DesignerConversation } from '../features/chat/workflowPropose'
import { ChannelScreen } from '../features/chat/ChannelScreen'
import { ChatHandoffPending } from '../features/chat/ChatHandoffPending'
import { ChatPage } from '../features/chat/ChatPage'
import type { DiscussSearch } from '../features/chat/discussLink'
import { StreamSealingContext } from '../features/chat/streamSealing'
import { useOpenChatEvent } from '../features/chat/useOpenChatEvent'

type ChatSearch = DiscussSearch & {
  preview?: string
  channel?: string
  channel_thread?: string
  workflow?: string
  propose?: string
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
  const { user, instance } = bootstrap
  const agentProfiles = bootstrap.flags?.guards.agent_profiles !== false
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
        viewerEmail={user.email ?? undefined}
        brand={instance.brand_short ?? instance.brand}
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
      brand={instance.brand_short ?? instance.brand}
      branded={instance.has_logo ?? false}
      brandMark={bootstrap.nav?.brand.logo_mark ?? null}
      landingPreview={preview ?? null}
      viewer={{ name: user.name ?? undefined, email: user.email ?? undefined }}
      embeddedAgent={framed ? (agent ?? null) : null}
      agentProfiles={agentProfiles}
      agentConversations={bootstrap.agent_conversations === true && agentProfiles}
      conversationPrewarm={bootstrap.switches?.copilot_conversation_prewarm === true}
      backgroundRuns={bootstrap.switches?.copilot_conversation_background_runs === true}
      link={search}
      readerOrigin={bootstrap.artifacts?.origin ?? ''}
      publicLinks={bootstrap.artifacts?.public_links ?? true}
      journeyMetrics={bootstrap.web_journey_metrics === true}
      admin={user.is_admin}
      userMemory={bootstrap.user_memory}
      mediaUpload={bootstrap.chat_media_upload}
      messageMaxChars={bootstrap.chat_message_max_chars}
      pinToHome={bootstrap.chat_pin_to_home === true}
      sendWhileAnswering={bootstrap.chat_merge_follow_ups === true}
      voice={bootstrap.voice}
      agentPanel={bootstrap.flags?.guards.agent_panel === true}
      agentFirstPrompts={bootstrap.switches?.agent_first_prompts === true}
      agentChatSetup={bootstrap.switches?.agent_chat_setup === true}
      handoffChains={bootstrap.flags?.guards.agent_handoff_chains === true}
      quickChoices={bootstrap.chat_quick_choices === true}
      approvalAskAgain={bootstrap.chat_approval_ask_again === true}
      questionOffers={bootstrap.chat_question_offers === true}
      onCreated={(id) => void navigate({ search: { session: id, ...paneAgent }, replace: true })}
      onOpen={(id) => void navigate({ search: { session: id, ...paneAgent } })}
      onClearLink={() => void navigate({ search: pane, replace: true })}
      onClearQuestion={() =>
        void navigate({ search: (prev) => withoutKeys(prev, ['q']), replace: true })
      }
      onClearAgent={() =>
        void navigate({ search: (prev) => withoutKeys(prev, ['agent', 'q']), replace: true })
      }
      onNewChat={() => void navigate({ search: { ...paneAgent } })}
    />
  )
}
