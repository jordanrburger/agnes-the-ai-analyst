import { describe, expect, it } from 'vitest'
import manifest from '../spa-routes.json'
import { createApiClient } from './api/client'
import type { Bootstrap } from './bootstrap'
import { createAppRouter } from './router'

const BOOTSTRAP: Bootstrap = {
  user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
  csrf_token: 'tok',
  instance: { name: 'Agnes' },
  route: '/',
  routes: [],
}

/** The full paths the built router can actually render. */
const bundledPaths = () =>
  Object.keys(createAppRouter(BOOTSTRAP, createApiClient('tok', 'http://localhost')).routesByPath)

/** `spa: true` paths the bundle has no screen for. */
function unrouted(routes: { path: string; spa: boolean }[], bundled: Iterable<string>): string[] {
  const known = new Set(bundled)
  return routes.filter((r) => r.spa && !known.has(r.path)).map((r) => r.path)
}

describe('web/spa-routes.json', () => {
  it('every path starts with / and is unique', () => {
    const paths = manifest.routes.map((r) => r.path)
    for (const p of paths) expect(p.startsWith('/')).toBe(true)
    expect(new Set(paths).size).toBe(paths.length)
  })

  it('every spa: true path has a file route in the bundle', () => {
    // The server sends the shell for these paths whether or not React has a
    // screen for them. Without this check the disagreement surfaces only in the
    // browser, as __root.tsx's notice, on the page of whoever opened it first.
    expect(unrouted(manifest.routes, bundledPaths())).toEqual([])
  })

  it('names a spa: true path the bundle does not serve', () => {
    expect(unrouted([{ path: '/admin/ghost', spa: true }], bundledPaths())).toEqual([
      '/admin/ghost',
    ])
  })
})
