import { KIND_ORDER, ownerName } from './display'
import type { ReactNode } from 'react'
import {
  SHARING_LABELS,
  type FacetSelection,
  type IndexGrouping,
  type IndexOrdering,
} from '../../patterns'
import {
  AGENTS_ALWAYS,
  AGENTS_OFF,
  AGENTS_ON,
  FLEA_MARKET,
  LEGACY_AGENTS_VALUES,
  TRUST_COMMUNITY,
  TRUST_VERIFIED,
} from './facets'
import { accessLabel } from './sharing'
import {
  IN_STACK,
  isFolder,
  type Entry,
  type LibrarySection,
  type Surface,
  type ViewId,
} from './types'

export const VIEW_IDS: readonly ViewId[] = [
  'data',
  'files',
  'memory',
  'skills',
  'plugins',
  'connections',
]

export const SURFACE_VIEWS: Record<Surface, readonly ViewId[]> = {
  library: ['data', 'files', 'memory'],
  plugins: ['skills', 'plugins', 'connections'],
}
export const SURFACE_PATHS: Record<Surface, string> = { library: '/library', plugins: '/plugins' }

const TAB_OF_SECTION: Record<string, ViewId> = {
  data_package: 'data',
  recipe: 'data',
  data_app_table: 'data',
  files: 'files',
  memory_domain: 'memory',
  skill: 'skills',
  plugin: 'plugins',
  mcp_source: 'connections',
}

export const tabOfSection = (sectionKey: string): ViewId | undefined => TAB_OF_SECTION[sectionKey]

const SURFACE_OF_TAB: Partial<Record<ViewId, Surface>> = {
  data: 'library',
  files: 'library',
  memory: 'library',
  skills: 'plugins',
  plugins: 'plugins',
  connections: 'plugins',
}

export const surfaceOfTab = (tab: ViewId): Surface | undefined => SURFACE_OF_TAB[tab]

export const surfaceOfSection = (sectionKey: string): Surface | undefined => {
  const tab = tabOfSection(sectionKey)
  return tab && surfaceOfTab(tab)
}

export const surfaceOfView = (view: ViewId): Surface => surfaceOfTab(view) ?? 'library'

export const ALL_VIEW = 'all' as const

export const MULTI_KIND_VIEWS: ReadonlySet<ViewId | null> = new Set<ViewId | null>([null, 'data'])

export const FACET_PARAMS = [
  'avail',
  'client',
  'industry',
  'offering',
  'doctype',
  'tag',
  'trust',
  'mkt',
  'age',
  'share',
  'owner',
  'src',
  'fmt',
  'req',
  'kind',
] as const
export type FacetParam = (typeof FACET_PARAMS)[number]

export type LibrarySearch = {
  view?: ViewId
  v?: string
  q?: string
  group?: string
  order?: string
  sel?: string
  entity?: string
  map?: string
  map_q?: string
  doc?: string
  open?: string
  new?: string
  section?: string
  tab?: string
  scope?: string
  stack?: string
  connected?: string
  connect_error?: string
  retry?: string
  upload?: 1
} & Partial<Record<FacetParam, string>>

const LEGACY_ENTRY = ['tab', 'scope', 'stack'] as const
const IN_USE_VALUES = [AGENTS_ON, AGENTS_ALWAYS]

function legacyAgents(search: LibrarySearch): string[] {
  if (search.scope === 'available') return [AGENTS_OFF]
  if (search.stack === IN_STACK || search.scope === 'mine') return IN_USE_VALUES
  return []
}

const LEGACY_TABS = new Map<string, [FacetParam, string]>([
  ['verified', ['trust', TRUST_VERIFIED]],
  ['community', ['trust', TRUST_COMMUNITY]],
  ['flea', ['mkt', FLEA_MARKET]],
])

const legacyTab = (search: LibrarySearch) =>
  search.tab === undefined ? undefined : LEGACY_TABS.get(search.tab)

const text = (raw: unknown): string | undefined =>
  typeof raw === 'string' && raw.trim() !== '' ? raw.trim() : undefined

function splitEscaped(joined: string): string[] {
  const parts: string[] = []
  let current = ''
  for (let i = 0; i < joined.length; i += 1) {
    const ch = joined[i]
    if (ch === '\\' && i + 1 < joined.length) {
      i += 1
      current += joined[i]
    } else if (ch === ',') {
      parts.push(current)
      current = ''
    } else current += ch
  }
  parts.push(current)
  return parts.filter((part) => part !== '')
}

export function joinValues(values: readonly string[]): string | undefined {
  return values.length > 0
    ? values.map((v) => v.replace(/\\/g, '\\\\').replace(/,/g, '\\,')).join(',')
    : undefined
}

export const splitValues = (raw: string | undefined): string[] =>
  raw === undefined ? [] : splitEscaped(raw)

export function validateSearch(raw: Record<string, unknown>): LibrarySearch {
  const out: LibrarySearch = {}
  const view = VIEW_IDS.find((v) => v === raw.view) ?? VIEW_IDS.find((v) => v === raw.tab)
  if (view) out.view = view
  else if (raw.view === 'agents') out.avail = joinValues(IN_USE_VALUES)
  for (const key of [
    'q',
    'v',
    'sel',
    'entity',
    'map',
    'map_q',
    'doc',
    'open',
    'new',
    'section',
    'tab',
    'scope',
    'stack',
    'connected',
    'connect_error',
    'retry',
  ] as const) {
    const value = text(raw[key])
    if (value !== undefined) out[key] = value
  }
  for (const key of FACET_PARAMS) {
    const value = text(raw[key])
    if (value !== undefined) out[key] = value
  }
  if (raw.upload === 1 || raw.upload === '1') out.upload = 1
  const group = text(raw.group)
  if (group !== undefined && SEARCH_GROUPS.includes(group)) out.group = group
  const order = text(raw.order)
  if (order !== undefined && ORDERINGS.some((o) => o.id === order)) out.order = order
  return out
}

export function nextSearch(next: LibrarySearch, dropArrival = false): LibrarySearch {
  const kept: Record<string, unknown> = { ...next }
  const implied = legacyAgents(next)
  if (implied.length > 0 && !next.avail) kept.avail = joinValues(implied)
  const tab = legacyTab(next)
  if (tab && !next[tab[0]]) kept[tab[0]] = joinValues([tab[1]])
  for (const key of LEGACY_ENTRY) delete kept[key]
  if (dropArrival) {
    delete kept.section
    delete kept.new
    delete kept.open
  }
  return validateSearch(kept)
}

export const FACET_KEY_OF_PARAM: Record<FacetParam, string> = {
  avail: 'avail',
  client: 'client',
  industry: 'industry',
  offering: 'offering',
  doctype: 'doctype',
  tag: 'tag',
  trust: 'trust',
  mkt: 'marketplace',
  age: 'added',
  share: 'sharing',
  owner: 'owner',
  src: 'source',
  fmt: 'format',
  req: 'access',
  kind: 'kind',
}

const PARAM_OF_FACET = Object.fromEntries(
  Object.entries(FACET_KEY_OF_PARAM).map(([param, key]) => [key, param]),
) as Record<string, FacetParam>

export function selectionOf(search: LibrarySearch): FacetSelection {
  const selection: Record<string, string[]> = {}
  for (const param of FACET_PARAMS) {
    const values = splitValues(search[param])
    if (values.length > 0) selection[FACET_KEY_OF_PARAM[param]] = values
  }
  if (selection.avail)
    selection.avail = selection.avail.map((value) => LEGACY_AGENTS_VALUES[value] ?? value)
  const implied = legacyAgents(search)
  if (implied.length > 0 && !selection.avail) selection.avail = implied
  const tab = legacyTab(search)
  if (tab && !selection[FACET_KEY_OF_PARAM[tab[0]]])
    selection[FACET_KEY_OF_PARAM[tab[0]]] = [tab[1]]
  return selection
}

export function withSelection(search: LibrarySearch, selection: FacetSelection): LibrarySearch {
  const next: LibrarySearch = { ...search }
  delete next.scope
  delete next.stack
  delete next.tab
  for (const param of FACET_PARAMS) next[param] = undefined
  for (const [key, values] of Object.entries(selection)) {
    const param = PARAM_OF_FACET[key]
    if (param) next[param] = joinValues(values)
  }
  return next
}

export function isNarrowed(search: LibrarySearch): boolean {
  return Boolean(
    search.q ||
    FACET_PARAMS.some((p) => search[p]) ||
    legacyAgents(search).length > 0 ||
    legacyTab(search) !== undefined,
  )
}

export function clearFilters(search: LibrarySearch): LibrarySearch {
  const next = withSelection(search, {})
  next.q = undefined
  return next
}

export function sliceOf(search: LibrarySearch, surface: Surface): ViewId | null {
  return search.view && SURFACE_VIEWS[surface].includes(search.view) ? search.view : null
}

export const inSurface = (surface: Surface, entry: Entry): boolean =>
  surfaceOfSection(entry.section.key) === surface

export const inView = (view: ViewId, entry: Entry): boolean =>
  tabOfSection(entry.section.key) === view

export const inSlice = (slice: ViewId | null, entry: Entry): boolean =>
  slice === null || inView(slice, entry)

export const LAYOUT_STORAGE_KEY = 'lib-view'
export const FIELDS_STORAGE_KEY = 'lib-fields'

const byText = (value: string) => value.toLocaleLowerCase()
const ownerOf = (e: Entry) => byText(e.page.owner_label)
const sharingOf = (e: Entry) => byText(accessLabel(e))
const addedOf = (e: Entry) => e.page.added_iso ?? ''
const nameOf = (e: Entry) => byText(e.name)

function pinFolders(compare: (a: Entry, b: Entry) => number) {
  return (a: Entry, b: Entry) => Number(isFolder(b)) - Number(isFolder(a)) || compare(a, b)
}

const asc = (value: (e: Entry) => string) => (a: Entry, b: Entry) =>
  value(a).localeCompare(value(b)) || nameOf(a).localeCompare(nameOf(b))
const desc = (value: (e: Entry) => string) => (a: Entry, b: Entry) =>
  value(b).localeCompare(value(a)) || nameOf(a).localeCompare(nameOf(b))

export const ORDERINGS: IndexOrdering<Entry>[] = [
  { id: 'added_desc', label: 'Recently added', compare: pinFolders(desc(addedOf)) },
  { id: 'added_asc', label: 'Oldest first', compare: pinFolders(asc(addedOf)) },
  { id: 'name_asc', label: 'Name A–Z', compare: pinFolders(asc(nameOf)) },
  { id: 'name_desc', label: 'Name Z–A', compare: pinFolders(desc(nameOf)) },
  { id: 'owner_asc', label: 'Owner A–Z', compare: pinFolders(asc(ownerOf)) },
  { id: 'owner_desc', label: 'Owner Z–A', compare: pinFolders(desc(ownerOf)) },
  { id: 'sharing_asc', label: 'Sharing A–Z', compare: pinFolders(asc(sharingOf)) },
  { id: 'sharing_desc', label: 'Sharing Z–A', compare: pinFolders(desc(sharingOf)) },
]

export const DEFAULT_ORDER = ORDERINGS[0]!.id

export const GROUP_KIND = 'kind'
export const GROUP_NONE = 'none'
const SEARCH_GROUPS: readonly string[] = [GROUP_KIND, GROUP_NONE, 'owner', 'sharing', 'source']

const kindRank = (key: string) => {
  const rank = KIND_ORDER.indexOf(key)
  return rank === -1 ? KIND_ORDER.length : rank
}

export function groupingsFor(
  sections: readonly LibrarySection[],
  head: (label: string) => { end?: ReactNode; anchorId?: string },
): IndexGrouping<Entry>[] {
  return [
    {
      id: GROUP_KIND,
      label: 'Kind',
      groupOf: (e) => e.section.label,
      order: [...sections].sort((a, b) => kindRank(a.key) - kindRank(b.key)).map((s) => s.label),
      head,
    },
    { id: 'owner', label: 'Owner', groupOf: (e) => ownerName(e.page.owner_label) || 'Unknown' },
    {
      id: 'sharing',
      label: 'Sharing',
      groupOf: (e) => accessLabel(e) || 'Unknown',
      order: [...SHARING_LABELS],
    },
    { id: 'source', label: 'Source', groupOf: (e) => e.page.origin_label || 'Other' },
    { id: GROUP_NONE, label: 'No grouping' },
  ]
}

export const SAVED_KEYS = ['view', 'group', 'order', ...FACET_PARAMS] as const

export function viewSearch(search: LibrarySearch): LibrarySearch {
  const out: LibrarySearch = {}
  for (const key of SAVED_KEYS)
    if (search[key] !== undefined) (out as Record<string, unknown>)[key] = search[key]
  return out
}

export function sameSearch(a: LibrarySearch, b: LibrarySearch): boolean {
  const norm = (s: LibrarySearch) => {
    const v = viewSearch(s)
    return JSON.stringify(SAVED_KEYS.map((k) => v[k] ?? null))
  }
  return norm(a) === norm(b)
}
