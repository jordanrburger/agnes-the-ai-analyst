import '../../randomUuidPolyfill'
import '../../styles.css'
import './agent-panel.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { handoffsApi } from '../../features/agent-handoffs/api'
import { agentPanelApi } from '../../features/agent-panel/api'
import { standingApi } from '../../features/personal-agent/standing'
import { agentSchedulesApi } from '../../features/agent-schedules/api'
import { ToastHost } from '../../patterns/toast'
import { AgentPanelIsland } from './AgentPanelIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="agent-panel"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  const http = createApiClient('')
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <AgentPanelIsland
          mount={mount}
          api={{
            panel: agentPanelApi(http),
            schedules: agentSchedulesApi(http),
            standing: standingApi(http),
            handoffs: handoffsApi(http),
          }}
        />
        {mount.dataset.toasts === 'own' ? <ToastHost /> : null}
      </QueryClientProvider>
    </StrictMode>,
  )
}
