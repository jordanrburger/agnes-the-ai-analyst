import { readFileSync, existsSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
export const WEB_DIR = resolve(HERE, '..', '..')
export const PAGES_JSON = resolve(WEB_DIR, 'gates', 'pages.json')
export const SPA_ROUTES_JSON = resolve(WEB_DIR, 'spa-routes.json')
export const OUTPUT_DIR = resolve(WEB_DIR, 'gates', 'output')

export interface PageEntry {
  path: string
  maxDiffRatio: number
  masks: string[]
  skip?: string
  reason?: string
  settleMs?: number
  waitFor?: string
  /** Runs before the page is rendered, via `runSeed`. Required when `path` is a template (holds
   *  a `{param}` segment): a parameterized route has no concrete path of its own, so the seed's
   *  job is to create the entity and return the one it made — see `runSeed` in `render.ts`. */
  seed?: string
  /** Excluded from the parity captures only — the axe audit still runs. For a page that renders
   *  correctly but cannot be PHOTOGRAPHED deterministically, which `skip` cannot express without
   *  also giving up its accessibility coverage. The one case today is a page so tall that
   *  Chromium drops a raster tile from `fullPage` at random, leaving a blank rectangle in one of
   *  the two renders — a capture artifact, not a live element, so no `masks` entry can stabilise
   *  it and `maxDiffRatio` is never the answer (the selftest tolerates zero by design). */
  skipParity?: string
  /** Written by scripts/list_web_routes.py, never by hand: the handler behind this path only
   *  redirects. Every such entry also carries a `skip` saying so, and the generator fails when
   *  the two stop agreeing — a path that starts rendering a page keeps its URL, so without this
   *  the stale skip would quietly hold the new page out of both gates. */
  redirectOnly?: boolean
}

export interface Manifest {
  viewport: { width: number; height: number }
  globalMasks: string[]
  pages: PageEntry[]
}

export interface SpaRoute {
  path: string
  spa: boolean
  chrome: 'admin' | 'app'
  legacy: boolean
}

export function loadManifest(): Manifest {
  return JSON.parse(readFileSync(PAGES_JSON, 'utf8')) as Manifest
}

/** Routes the SPA plan has flipped to React. Empty until web/spa-routes.json exists. */
export function loadSpaRoutes(): SpaRoute[] {
  if (!existsSync(SPA_ROUTES_JSON)) return []
  const parsed = JSON.parse(readFileSync(SPA_ROUTES_JSON, 'utf8')) as {
    routes?: Array<{ path: string; spa: boolean; chrome?: string; legacy?: boolean }>
  }
  return (parsed.routes ?? []).map((r) => ({
    path: r.path,
    spa: Boolean(r.spa),
    chrome: r.chrome === 'app' ? 'app' : 'admin',
    legacy: r.legacy !== false,
  }))
}

export function slugForPath(path: string): string {
  return path === '/' ? 'root' : path.replace(/^\//, '').replace(/[^a-zA-Z0-9]+/g, '-')
}
