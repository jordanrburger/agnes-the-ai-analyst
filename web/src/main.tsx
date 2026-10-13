import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from './api/client'
import { readBootstrap } from './bootstrap'
import { ToastHost } from './patterns/toast'
import { createAppRouter } from './router'
import './styles.css'

const bootstrap = readBootstrap()
const api = createApiClient(bootstrap.csrf_token)
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 5_000 } } })
const router = createAppRouter(bootstrap, api)

const mount = document.getElementById('agnes-spa')
if (!mount) throw new Error('#agnes-spa mount point missing')
createRoot(mount).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <RouterProvider router={router} />
        <ToastHost />
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
)
