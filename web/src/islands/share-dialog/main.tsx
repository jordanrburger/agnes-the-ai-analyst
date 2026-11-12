import '../../randomUuidPolyfill'
import '../../styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { ToastHost } from '../../patterns/toast'
import { ShareDialogIsland } from './ShareDialogIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="share-dialog"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <ShareDialogIsland mount={mount} api={createApiClient('')} />
        <ToastHost />
      </QueryClientProvider>
    </StrictMode>,
  )
}
