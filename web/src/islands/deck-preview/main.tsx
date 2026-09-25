// web/src/islands/deck-preview/main.tsx — widget island (ADR-FE-7).
// The Jinja chat page owns the mount; this entry only renders into it.
import '../../styles.css'
import './deck-preview.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { DeckPreviewIsland } from './DeckPreviewIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="deck-preview"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        {/* GET-only: the CSRF header carries nothing the server checks here. */}
        <DeckPreviewIsland mount={mount} api={createApiClient('')} />
      </QueryClientProvider>
    </StrictMode>,
  )
  // The host falls back to its text modal until it sees this (ADR-FE-7 rule 4).
  mount.dataset.ready = '1'
}
