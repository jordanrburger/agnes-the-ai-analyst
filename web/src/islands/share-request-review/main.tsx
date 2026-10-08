// web/src/islands/share-request-review/main.tsx — widget island (ADR-FE-7).
// The Jinja Access page owns the mount; this entry only renders into it.
import '../../styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { ShareRequestReviewIsland } from './ShareRequestReviewIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="share-request-review"]')
if (mount) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        {/* Mutations are gated by the Origin check (app/middleware/csrf_origin.py),
            not by this header — the same as admin_access.js's own writes. */}
        <ShareRequestReviewIsland mount={mount} api={createApiClient('')} />
      </QueryClientProvider>
    </StrictMode>,
  )
}
