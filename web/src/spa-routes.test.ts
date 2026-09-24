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

/** Bundle screens no `spa: true` entry sends the shell for. */
function unserved(routes: { path: string; spa: boolean }[], bundled: Iterable<string>): string[] {
  const shelled = new Set(routes.filter((r) => r.spa).map((r) => r.path))
  return [...bundled].filter((p) => !shelled.has(p))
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

  it('every file route in the bundle has a spa: true path', () => {
    // The other direction of the same disagreement, and the one that hides
    // longer: a screen the server does not shell renders from React on a
    // client-side navigation and from Jinja — or not at all — on a direct load
    // or a reload, so whoever finds it found it by typing the URL.
    expect(unserved(manifest.routes, bundledPaths())).toEqual([])
  })

  it('names a bundled screen no spa: true path shells', () => {
    expect(unserved(manifest.routes, ['/admin/orphan'])).toEqual(['/admin/orphan'])
  })
})
