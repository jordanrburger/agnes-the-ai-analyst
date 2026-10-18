import '../../styles.css'
import './agent-panel.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { agentPanelApi } from '../../features/agent-panel/api'
import { AgentPanelIsland } from './AgentPanelIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="agent-panel"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <AgentPanelIsland mount={mount} api={agentPanelApi(createApiClient(''))} />
      </QueryClientProvider>
    </StrictMode>,
  )
}
