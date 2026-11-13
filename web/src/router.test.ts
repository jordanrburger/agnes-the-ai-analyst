import { createMemoryHistory } from '@tanstack/react-router'
import { describe, expect, it } from 'vitest'
import { createApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { createAppRouter } from './router'

const bootstrap: Bootstrap = {
  user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
  csrf_token: 'tok',
  instance: { name: 'Agnes', brand: 'Agnes' },
  route: '/',
  routes: [],
}

function matchedRoute(path: string): string | undefined {
  const router = createAppRouter(
    bootstrap,
    createApiClient('tok', 'http://localhost'),
    createMemoryHistory({ initialEntries: [path] }),
  )
  return router.matchRoutes(router.state.location).at(-1)?.routeId
}

describe('a list address typed with a trailing slash', () => {
  it.each([
    ['/metric-catalog/', '/metric-catalog/'],
    ['/knowledge/definitions/', '/knowledge/definitions/'],
    ['/certified-queries/', '/certified-queries/'],
    ['/decisions/', '/decisions/'],
    ['/semantic-layer/acme/', '/semantic-layer/$slug/'],
  ])('opens the list at %s, not a record with no id', (path, list) => {
    expect(matchedRoute(path)).toBe(list)
  })

  it('still opens a record, and the catch-all when no list sits beside it', () => {
    expect(matchedRoute('/metric-catalog/revenue/mrr')).toBe('/metric-catalog/$')
    expect(matchedRoute('/knowledge/definitions/mrr/')).toBe('/knowledge/definitions/$')
    expect(matchedRoute('/artifacts/content-systems/')).toBe('/artifacts/content-systems/$')
  })
})
