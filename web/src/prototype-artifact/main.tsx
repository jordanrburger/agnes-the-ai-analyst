import './jitless'
import '../randomUuidPolyfill'
import { TooltipProvider } from '@keboola/design'
import { QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider, createMemoryHistory } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../api/client'
import { createQueryClient } from '../api/queryClient'
import { readBootstrap } from '../bootstrap'
import { navigateInApp, routeLinkClick, setAppNavigate } from '../clientLinks'
import { ToastHost } from '../patterns/toast'
import { createAppRouter } from '../router'
import '../styles.css'
import type { PrototypeHost } from './host'
import { stayOnLinks } from './stayOnLinks'

const host: PrototypeHost = window.agnesPrototype ?? { start: '/' }
const bootstrap = { ...readBootstrap(), route: host.start }
const api = createApiClient(bootstrap.csrf_token)
const queryClient = createQueryClient(bootstrap.instance.brand)
const history = createMemoryHistory({ initialEntries: [host.start] })
const router = createAppRouter(bootstrap, api, history)

window.addEventListener('click', (event) => routeLinkClick(event, bootstrap, router.history, true))
window.addEventListener(
  'click',
  stayOnLinks((href) => router.history.push(href)),
)
window.agnesNavigateInApp = (href: string) => navigateInApp(href)
setAppNavigate((href) => {
  router.history.push(href)
  return true
})
host.navigate = (href) => router.history.push(href)
host.back = () => router.history.back()
host.refresh = () => void queryClient.invalidateQueries()
router.subscribe('onResolved', (event) => host.at?.(event.toLocation.href))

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
