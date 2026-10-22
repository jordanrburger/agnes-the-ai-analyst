import '../../styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { ArtifactReading } from '../../features/artifact-reading/ArtifactReading'
import type { ReadingBoot } from '../../features/artifact-reading/model'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="artifact-reading"]')
const source = document.getElementById('pd-reading-boot')
if (mount && source?.textContent) {
  const boot = JSON.parse(source.textContent) as ReadingBoot
  const client = new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
  })
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <ArtifactReading boot={boot} api={createApiClient('')} />
      </QueryClientProvider>
    </StrictMode>,
  )
}
