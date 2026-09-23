import { createRouter } from '@tanstack/react-router'
import type { ApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { routeTree } from './routeTree.gen'

export interface RouterContext {
  bootstrap: Bootstrap
  api: ApiClient
}

export function createAppRouter(bootstrap: Bootstrap, api: ApiClient) {
  return createRouter({ routeTree, context: { bootstrap, api }, defaultPreload: false })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>
  }
}
