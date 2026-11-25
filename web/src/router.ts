import { createRouter, type RouterHistory } from '@tanstack/react-router'
import { rememberVisits } from './features/artifact-viewer/backTarget'
import { RoutePending } from './RoutePending'
import type { ApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { createGateMemory, type GateMemory } from './routeGate'
import { routeTree } from './routeTree.gen'
import { parseSearch, stringifySearch } from './searchParams'

export interface RouterContext {
  bootstrap: Bootstrap
  api: ApiClient
  embedded?: boolean
  gateMemory?: GateMemory
}

// `history` is for tests: the browser supplies its own, but jsdom has one URL
// per page, so mounting at a path takes a memory history.
export function createAppRouter(bootstrap: Bootstrap, api: ApiClient, history?: RouterHistory) {
  const router = createRouter({
    routeTree,
    parseSearch,
    stringifySearch,
    context: { bootstrap, api, gateMemory: createGateMemory() },
    defaultPreload: false,
    scrollRestoration: true,
    defaultPendingComponent: RoutePending,
    defaultPendingMs: 0,
    defaultPendingMinMs: 0,
    history,
  })
  rememberVisits(router)
  const settle = router.subscribe('onResolved', () => {
    settle()
    router.update({ ...router.options, defaultPendingMs: 300, defaultPendingMinMs: 300 })
  })
  return router
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
