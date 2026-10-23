import { createFileRoute } from '@tanstack/react-router'
import { ChatPage } from '../features/chat/ChatPage'

type ChatSearch = { session?: string; agent?: string; preview?: string }

const text = (value: unknown) => (typeof value === 'string' && value ? value : undefined)

const validateSearch = (raw: Record<string, unknown>): ChatSearch => {
  const session = text(raw.session)
  const agent = text(raw.agent)
  const preview = text(raw.preview)
  return {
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
  const { session, agent, preview } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { user, instance } = bootstrap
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
