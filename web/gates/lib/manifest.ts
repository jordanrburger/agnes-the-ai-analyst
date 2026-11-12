import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gateDocument, routeRecords } from './pageRegistry'

const HERE = dirname(fileURLToPath(import.meta.url))
export const WEB_DIR = resolve(HERE, '..', '..')

export interface PageEntry {
  path: string
  skip?: string
  reason?: string
  settleMs?: number
  waitFor?: string
  /** Runs before the page is rendered, via `runSeed`. Required when `path` is a template (holds
   *  a `{param}` segment): a parameterized route has no concrete path of its own, so the seed's
   *  job is to create the entity and return the one it made — see `runSeed` in `render.ts`. */
  seed?: string
  /** Written by scripts/list_web_routes.py, never by hand: the handler behind this path only
   *  redirects. Every such entry also carries a `skip` saying so, and the generator fails when
   *  the two stop agreeing — a path that starts rendering a page keeps its URL, so without this
   *  the stale skip would quietly hold the new page out of both gates. */
  redirectOnly?: boolean
}

export interface Manifest {
  viewport: { width: number; height: number }
  pages: PageEntry[]
}

export interface SpaRoute {
  path: string
  spa: boolean
  chrome: 'admin' | 'app' | 'bare'
}

export function loadManifest(): Manifest {
  return gateDocument<PageEntry>() as unknown as Manifest
}

export function loadSpaRoutes(): SpaRoute[] {
  return routeRecords().map((r) => ({
    path: r.path,
    spa: Boolean(r.spa),
    chrome: r.chrome === 'app' || r.chrome === 'bare' ? r.chrome : 'admin',
  }))
}
