import { createFileRoute } from '@tanstack/react-router'
import { ChannelScreen } from '../features/chat/ChannelScreen'
import { ChatPage } from '../features/chat/ChatPage'

type ChatSearch = {
  session?: string
  agent?: string
  preview?: string
  channel?: string
  channel_thread?: string
}

const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined)

const validateSearch = (raw: Record<string, unknown>): ChatSearch => {
  const session = text(raw.session)
  const agent = text(raw.agent)
  const preview = text(raw.preview)
  const channel = text(raw.channel)
  const thread = text(raw.channel_thread)
  return {
    ...(channel ? { channel } : {}),
    ...(thread ? { channel_thread: thread } : {}),
    ...(session ? { session } : {}),
    ...(agent ? { agent } : {}),
    ...(preview ? { preview } : {}),
  }
}

export const Route = createFileRoute('/chat')({
  validateSearch,
  component: ChatRoute,
})

function ChatRoute() {
  const { api, bootstrap, embedded } = Route.useRouteContext()
  const { session, agent, preview, channel, channel_thread: thread } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { user, instance } = bootstrap
  if (channel || thread) {
    return (
      <ChannelScreen
        api={api}
        channelId={channel ?? ''}
        threadId={thread ?? null}
        viewerEmail={user.email ?? undefined}
        brand={instance.brand_short ?? instance.brand}
        onThreadChange={(id) =>
          void navigate({
            search: { ...(channel ? { channel } : {}), ...(id ? { channel_thread: id } : {}) },
            replace: true,
          })
        }
        onLeave={() => void navigate({ search: {} })}
      />
    )
  }
  return (
    <ChatPage
      api={api}
      chatId={session ?? null}
      brand={instance.brand_short ?? instance.brand}
      branded={instance.has_logo ?? false}
      preview={preview ?? null}
      viewer={{ name: user.name ?? undefined, email: user.email ?? undefined }}
      embeddedAgent={embedded === true ? (agent ?? null) : null}
      journeyMetrics={bootstrap.web_journey_metrics === true}
      userMemory={bootstrap.user_memory}
      mediaUpload={bootstrap.chat_media_upload}
      onCreated={(id) => void navigate({ search: { session: id }, replace: true })}
      onOpen={(id) => void navigate({ search: { session: id } })}
      onNewChat={() => void navigate({ search: {} })}
    />
  )
}
