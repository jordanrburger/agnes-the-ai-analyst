import '../../styles.css'
import '../../features/agent-conversation/agent-conversation.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { AgentConversation } from '../../features/agent-conversation/AgentConversation'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="agent-conversation"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <AgentConversation api={createApiClient('')} brand={mount.dataset.brand || undefined} />
      </QueryClientProvider>
    </StrictMode>,
  )
}
