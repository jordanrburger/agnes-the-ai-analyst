import type { QueryClient } from '@tanstack/react-query'
import { createRouter, type RouterHistory } from '@tanstack/react-router'
import { PageSkeleton } from './patterns/PageSkeleton'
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
  queryClient?: QueryClient
}

// `history` is for tests: the browser supplies its own, but jsdom has one URL
// per page, so mounting at a path takes a memory history.
export function createAppRouter(
  bootstrap: Bootstrap,
  api: ApiClient,
  history?: RouterHistory,
  queryClient?: QueryClient,
) {
  const router = createRouter({
    routeTree,
    parseSearch,
    stringifySearch,
    context: { bootstrap, api, gateMemory: createGateMemory(), queryClient },
    defaultPreload: false,
    scrollRestoration: true,
    defaultPendingComponent: PageSkeleton,
    defaultPendingMs: 0,
    defaultPendingMinMs: 0,
    history,
  })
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
