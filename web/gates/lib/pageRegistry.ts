import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const WEB_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
export const PAGES_DIR = resolve(WEB_DIR, 'pages')
export const GATE_CONFIG = resolve(WEB_DIR, 'gates', 'config.json')

type Record_ = Record<string, unknown>

export interface PageFragment {
  path: string
  status?: string
  route?: Record_
  gate?: Record_
  mirror?: Record_
  staged?: Record_
}

export interface RouteRecord {
  path: string
  spa: boolean
  chrome?: string
  legacy?: boolean
  admin?: boolean
  stylesheets?: string[]
  [key: string]: unknown
}

function segmentKey(segment: string): [number, string] {
  return [segment.startsWith('{') || segment === '$' ? 1 : 0, segment]
}

function comparePaths(a: string, b: string): number {
  const left = a.split('/').map(segmentKey)
  const right = b.split('/').map(segmentKey)
  for (const [i, [rank, segment]] of left.entries()) {
    const other = right[i]
    if (!other) return 1
    if (rank !== other[0]) return rank - other[0]
    if (segment !== other[1]) return segment < other[1] ? -1 : 1
  }
  return left.length - right.length
}

export function loadFragments(pagesDir: string = PAGES_DIR): PageFragment[] {
  if (!existsSync(pagesDir)) return []
  return readdirSync(pagesDir)
    .filter((name) => name.endsWith('.json'))
    .map((name) => JSON.parse(readFileSync(resolve(pagesDir, name), 'utf8')) as PageFragment)
    .sort((a, b) => comparePaths(a.path, b.path))
}

export function routeRecords(pagesDir: string = PAGES_DIR): RouteRecord[] {
  return loadFragments(pagesDir)
    .filter((f) => f.route)
    .map((f) => ({ path: f.path, ...f.route }) as RouteRecord)
}

export function gateDocument<Page>(
  pagesDir: string = PAGES_DIR,
  config: string = GATE_CONFIG,
): Record_ & { pages: Page[] } {
  const settings = JSON.parse(readFileSync(config, 'utf8')) as Record_
  const pages = loadFragments(pagesDir)
    .filter((f) => f.gate)
    .map((f) => ({ path: f.path, ...f.gate }) as Page)
  return { ...settings, pages }
}
