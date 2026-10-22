import { createFileRoute } from '@tanstack/react-router'
import { ChatPage } from '../features/chat/ChatPage'

type ChatSearch = { session?: string }

const validateSearch = (raw: Record<string, unknown>): ChatSearch =>
  typeof raw.session === 'string' && raw.session ? { session: raw.session } : {}

export const Route = createFileRoute('/chat')({
  validateSearch,
  component: ChatRoute,
})

function ChatRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { session } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { user, instance } = bootstrap
  return (
    <ChatPage
      key={session ? 'thread' : 'new'}
      api={api}
      chatId={session ?? null}
      brand={instance.brand_short ?? instance.brand}
      viewer={{ name: user.name ?? undefined, email: user.email ?? undefined }}
      onCreated={(id) => void navigate({ search: { session: id }, replace: true })}
    />
  )
}
