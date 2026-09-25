import { createRouter, type RouterHistory } from '@tanstack/react-router'
import type { ApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { routeTree } from './routeTree.gen'

export interface RouterContext {
  bootstrap: Bootstrap
  api: ApiClient
}

// `history` is for tests: the browser supplies its own, but jsdom has one URL
// per page, so mounting at a path takes a memory history.
export function createAppRouter(bootstrap: Bootstrap, api: ApiClient, history?: RouterHistory) {
  return createRouter({ routeTree, context: { bootstrap, api }, defaultPreload: false, history })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
