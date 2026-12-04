import './randomUuidPolyfill'
import { TooltipProvider } from '@keboola/design'
import { QueryClientProvider } from '@tanstack/react-query'
import { createQueryClient, reloadQueriesWhenServerIsBack } from './api/queryClient'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from './api/client'
import { refreshAgentOnWrite } from './features/agents-list/agentQueries'
import { prepareOpenedAgent } from './features/agents-list/activityQuery'
import { watchIdentity } from './api/identityChange'
import { watchNewVersion } from './api/newVersion'
import { reloadWhenServerIsBack } from './api/reloadWhenBack'
import { watchSessionExpiry } from './api/sessionExpiry'
import { readBootstrap } from './bootstrap'
import { navigateInApp, routeLinkClick, setAppNavigate } from './clientLinks'
import { mountChartMeasureHost } from './patterns/chartMeasureHost'
import { leavesShell } from './routePattern'
import { ToastHost, toast } from './patterns/toast'
import { createAppRouter } from './router'
import './styles.css'

const PRELOAD_RELOAD_KEY = 'agnes:preload-reload'

window.addEventListener('vite:preloadError', (event) => {
  try {
    const last = Number(sessionStorage.getItem(PRELOAD_RELOAD_KEY) ?? 0)
    if (Date.now() - last < 30_000) return
    sessionStorage.setItem(PRELOAD_RELOAD_KEY, String(Date.now()))
  } catch {
    return
  }
  event.preventDefault()
  void reloadWhenServerIsBack()
})

const bootstrap = readBootstrap()
const api = createApiClient(bootstrap.csrf_token)
if (bootstrap.user.id) watchSessionExpiry((href) => window.location.assign(href))
if (bootstrap.version)
  watchNewVersion(bootstrap.version, () =>
    toast.info(`${bootstrap.instance.brand} has been updated. Reload to use the new version.`, {
      timeout: Number.POSITIVE_INFINITY,
      action: { label: 'Reload', onClick: () => window.location.reload() },
    }),
  )
const queryClient = createQueryClient(bootstrap.instance.brand)
prepareOpenedAgent(queryClient, api, bootstrap.user.can_chat === true, bootstrap.user.id)
reloadQueriesWhenServerIsBack(queryClient)
api.use(refreshAgentOnWrite(queryClient))
watchIdentity(queryClient)
const router = createAppRouter(bootstrap, api)
window.addEventListener('click', (event) => routeLinkClick(event, bootstrap, router.history))
window.agnesNavigateInApp = (href: string) => navigateInApp(href)
setAppNavigate((href) => {
  if (leavesShell(bootstrap.routes, bootstrap.route, href, false)) return false
  if (router.history._getBlockers().length > 0) return false
  router.history.push(href)
  return true
})

mountChartMeasureHost()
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
