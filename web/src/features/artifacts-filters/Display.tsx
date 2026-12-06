import { useState } from 'react'
import { DisplayMenu } from '../../patterns'
import type { ArtifactRowData } from './types'
import { NOT_PUBLISHED, isUnpublished, kindOf } from './appRows'
import { accessShort, ownerName, statusMark } from './columns'
import {
  ARTIFACT_DISPLAY_STORAGE_KEY,
  SORT_LABELS,
  YOU,
  defaultSort,
  sortOf,
  type FiltersSearch,
  type Sort,
} from './state'

export type Grouping = 'none' | 'kind' | 'status' | 'owner' | 'agent' | 'access' | 'edited' | 'tags'

export const PROPERTIES = [
  'status',
  'made_by',
  'spaces',
  'topics',
  'tags',
  'access',
  'summary',
  'created',
  'marks',
  'opens',
  'edited',
] as const
export type Property = (typeof PROPERTIES)[number]

export const PROPERTY_LABELS: Record<Property, string> = {
  status: 'Status',
  spaces: 'Spaces',
  topics: 'Tags',
  tags: 'My labels',
  summary: 'Summary',
  marks: 'Marks',
  made_by: 'Made by',
  access: 'Access',
  created: 'Created',
  opens: 'Opens',
  edited: 'Edited',
}

const PROPERTY_HINTS: Partial<Record<Property, string>> = {
  spaces: 'The space an artifact sits in, or how many artifacts a space holds',
  marks: 'New, live data, open comments and link warnings',
  opens: 'How often it was opened. Shows only where its owner counts opens',
}

export type Layout = 'list' | 'grid'

export interface DisplayPrefs {
  group: Grouping
  hidden: readonly Property[]
  layout?: Layout
  cardShown?: readonly Property[]
  cardHidden?: readonly Property[]
}

export const CARD_OPT_IN: readonly Property[] = ['summary', 'topics', 'tags', 'marks', 'access']

export function layoutOf(prefs: DisplayPrefs): Layout {
  return prefs.layout === 'grid' ? 'grid' : 'list'
}

export const DEFAULT_DISPLAY: DisplayPrefs = { group: 'none', hidden: ['created', 'opens'] }

const GROUPINGS: { value: Grouping; label: string }[] = [
  { value: 'none', label: 'No grouping' },
  { value: 'kind', label: 'Kind' },
  { value: 'status', label: 'Status' },
  { value: 'owner', label: 'Owner' },
  { value: 'agent', label: 'Agent' },
  { value: 'tags', label: 'My labels' },
  { value: 'access', label: 'Access' },
  { value: 'edited', label: 'Last edited' },
]

export const GROUP_LABELS = Object.fromEntries(GROUPINGS.map((g) => [g.value, g.label])) as Record<
  Grouping,
  string
>

const OPT_IN: readonly Property[] = ['opens']

export function storedDisplay(prefs: DisplayPrefs): DisplayPrefs & { shown: Property[] } {
  return { ...prefs, shown: OPT_IN.filter((p) => !prefs.hidden.includes(p)) }
}

export function parseDisplay(value: unknown): DisplayPrefs {
  if (!value || typeof value !== 'object') return DEFAULT_DISPLAY
  const parsed = value as {
    group?: unknown
    hidden?: unknown
    layout?: unknown
    shown?: unknown
    cardShown?: unknown
    cardHidden?: unknown
  }
  const group = GROUPINGS.find((g) => g.value === parsed.group)?.value ?? DEFAULT_DISPLAY.group
  const raw = parsed.hidden
  const shown = Array.isArray(parsed.shown) ? parsed.shown : []
  const hidden = Array.isArray(raw)
    ? PROPERTIES.filter((p) => raw.includes(p) || (OPT_IN.includes(p) && !shown.includes(p)))
    : DEFAULT_DISPLAY.hidden
  const rawCard = Array.isArray(parsed.cardShown) ? parsed.cardShown : []
  const cardShown = CARD_OPT_IN.filter((p) => rawCard.includes(p))
  const rawCardHidden = Array.isArray(parsed.cardHidden) ? parsed.cardHidden : []
  const cardHidden = CARD_OPT_IN.filter((p) => rawCardHidden.includes(p) && !cardShown.includes(p))
  return {
    group,
    hidden,
    ...(parsed.layout === 'grid' ? { layout: 'grid' as const } : {}),
    ...(cardShown.length > 0 ? { cardShown } : {}),
    ...(cardHidden.length > 0 ? { cardHidden } : {}),
  }
}

function storageKey(place: string): string {
  return place === 'all' ? ARTIFACT_DISPLAY_STORAGE_KEY : `${ARTIFACT_DISPLAY_STORAGE_KEY}.${place}`
}

export function readDisplay(place = 'all'): DisplayPrefs {
  try {
    const raw = window.localStorage.getItem(storageKey(place))
    return raw ? parseDisplay(JSON.parse(raw)) : DEFAULT_DISPLAY
  } catch {
    return DEFAULT_DISPLAY
  }
}

function writeDisplay(place: string, prefs: DisplayPrefs) {
  try {
    window.localStorage.setItem(storageKey(place), JSON.stringify(storedDisplay(prefs)))
  } catch {
    return
  }
}

const LAYOUT_KEY = 'agnes.artifacts-filters.layout'

export function readLayout(): Layout {
  try {
    return window.localStorage.getItem(LAYOUT_KEY) === 'list' ? 'list' : 'grid'
  } catch {
    return 'grid'
  }
}

export function useLayout(): [Layout, (next: Layout) => void] {
  const [layout, setLayout] = useState(readLayout)
  return [
    layout,
    (next) => {
      setLayout(next)
      try {
        window.localStorage.setItem(LAYOUT_KEY, next)
      } catch {
        return
      }
    },
  ]
}

export function useDisplay(place: string): [DisplayPrefs, (next: DisplayPrefs) => void] {
  const [state, setState] = useState(() => ({ place, prefs: readDisplay(place) }))
  const prefs = state.place === place ? state.prefs : readDisplay(place)
  return [
    prefs,
    (next) => {
      setState({ place, prefs: next })
      writeDisplay(place, next)
    },
  ]
}

export function shows(
  prefs: DisplayPrefs,
  property: Property,
  layout: Layout = 'list',
  cardTags = false,
): boolean {
  if (layout === 'grid' && CARD_OPT_IN.includes(property)) {
    if ((prefs.cardHidden ?? []).includes(property)) return false
    if ((prefs.cardShown ?? []).includes(property)) return true
    return cardTags && property === 'topics'
  }
  return !prefs.hidden.includes(property)
}

export function withShown(
  prefs: DisplayPrefs,
  shown: readonly string[],
  layout: Layout,
  cardTags = false,
): DisplayPrefs {
  const card = layout === 'grid'
  const hidden = PROPERTIES.filter((p) =>
    card && CARD_OPT_IN.includes(p) ? prefs.hidden.includes(p) : !shown.includes(p),
  )
  const cardShown = card
    ? CARD_OPT_IN.filter(
        (p) =>
          shown.includes(p) &&
          (!(cardTags && p === 'topics') || (prefs.cardShown ?? []).includes(p)),
      )
    : (prefs.cardShown ?? []).filter((p) => CARD_OPT_IN.includes(p))
  const cardHidden = card
    ? cardTags
      ? CARD_OPT_IN.filter((p) => p === 'topics' && !shown.includes(p))
      : (prefs.cardHidden ?? []).filter((p) => CARD_OPT_IN.includes(p) && !shown.includes(p))
    : (prefs.cardHidden ?? []).filter((p) => CARD_OPT_IN.includes(p))
  const next: DisplayPrefs = { group: prefs.group, hidden }
  if (prefs.layout) next.layout = prefs.layout
  if (cardShown.length > 0) next.cardShown = cardShown
  if (cardHidden.length > 0) next.cardHidden = cardHidden
  return next
}

export function isDefaultDisplay(prefs: DisplayPrefs): boolean {
  return (
    prefs.group === DEFAULT_DISPLAY.group &&
    (prefs.cardShown ?? []).length === 0 &&
    (prefs.cardHidden ?? []).length === 0 &&
    prefs.hidden.length === DEFAULT_DISPLAY.hidden.length &&
    prefs.hidden.every((p) => DEFAULT_DISPLAY.hidden.includes(p))
  )
}

export interface RowGroup {
  key: string
  label: string
  rows: ArtifactRowData[]
}

const DAY_MS = 86_400_000
const KIND_ORDER = ['Artifact', 'Space', 'App']
const STATUS_ORDER = [
  'Draft',
  'Final',
  'Running',
  'Publishing',
  'Stopped',
  'Failed',
  NOT_PUBLISHED,
  'In trash',
]
const ACCESS_ORDER = ['Private', 'People and groups', 'Everyone', 'Public link']
const EDITED_ORDER = ['Today', '1 to 7 days ago', '8 to 30 days ago', 'Over 30 days ago', 'Never']
const NO_AGENT = '\u0000no-agent'
const NO_TAGS = '\u0000no-tags'
const UNKNOWN = '\u0000unknown'
const LAST = new Set([NO_AGENT, NO_TAGS, UNKNOWN])
const SENTINEL_LABELS: Record<string, string> = {
  [NO_AGENT]: 'Not made by an agent',
  [NO_TAGS]: 'No labels',
  [UNKNOWN]: 'Unknown',
}

function editedBucket(iso: string | null | undefined, now: Date): string {
  const at = iso ? new Date(iso).getTime() : Number.NaN
  if (Number.isNaN(at)) return 'Never'
  const startOfDay = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  if (at >= startOfDay) return 'Today'
  const age = now.getTime() - at
  if (age <= 7 * DAY_MS) return '1 to 7 days ago'
  if (age <= 30 * DAY_MS) return '8 to 30 days ago'
  return 'Over 30 days ago'
}

function keysOf(
  row: ArtifactRowData,
  group: Grouping,
  me: string | null,
  now: Date,
  readable: boolean,
): string[] {
  switch (group) {
    case 'kind':
      return [kindOf(row)]
    case 'status':
      return [
        statusMark(row)?.label ??
          (row.app
            ? isUnpublished(row.app)
              ? NOT_PUBLISHED
              : 'Running'
            : row.status === 'draft'
              ? 'Draft'
              : UNKNOWN),
      ]
    case 'owner':
      return [ownerName(row, me, readable)]
    case 'agent':
      return [row.created_by_agent_name || NO_AGENT]
    case 'access':
      return [accessShort(row) ?? UNKNOWN]
    case 'edited':
      return [editedBucket(row.effective_updated_at ?? row.updated_at, now)]
    case 'tags':
      return row.my_tags && row.my_tags.length > 0 ? [...row.my_tags] : [NO_TAGS]
    default:
      return []
  }
}

function fixedOrder(group: Grouping, first: readonly string[]): readonly string[] {
  if (group === 'kind') return KIND_ORDER
  if (group === 'status') return STATUS_ORDER
  if (group === 'access') return ACCESS_ORDER
  if (group === 'edited') return EDITED_ORDER
  if (group === 'owner') return [YOU]
  return first
}

function rank(order: readonly string[], key: string): number {
  if (LAST.has(key)) return Number.MAX_SAFE_INTEGER
  const i = order.indexOf(key)
  return i === -1 ? order.length : i
}

export function groupRows(
  rows: readonly ArtifactRowData[],
  group: Grouping,
  me: string | null,
  first: readonly string[] = [],
  now = new Date(),
  readable = false,
): RowGroup[] | undefined {
  if (group === 'none') return undefined
  const byKey = new Map<string, ArtifactRowData[]>()
  for (const row of rows)
    for (const key of keysOf(row, group, me, now, readable)) {
      const list = byKey.get(key)
      if (list) list.push(row)
      else byKey.set(key, [row])
    }
  const order = fixedOrder(group, first)
  return [...byKey.entries()]
    .sort(([a], [b]) => rank(order, a) - rank(order, b) || a.localeCompare(b))
    .map(([key, list]) => ({
      key: `${group}:${key}`,
      label: SENTINEL_LABELS[key] ?? key,
      rows: list,
    }))
}

export function spaceGroups(rows: readonly ArtifactRowData[]): RowGroup[] | undefined {
  const spaces = rows.filter((row) => row.is_space)
  const artifacts = rows.filter((row) => !row.is_space)
  if (spaces.length === 0 || artifacts.length === 0) return undefined
  return [
    { key: 'kind:spaces', label: 'Spaces', rows: spaces },
    { key: 'kind:artifacts', label: 'Artifacts', rows: artifacts },
  ]
}

export function sortsFor(search: FiltersSearch): Sort[] {
  return search.q
    ? ['relevance', 'title', 'updated', 'created', 'opens']
    : ['updated', 'title', 'created', 'opens']
}

export function ArtifactDisplayMenu({
  prefs,
  layout,
  search,
  compact = false,
  kinds = false,
  cards = false,
  cardTags = false,
  statuses = true,
  statusField = true,
  onChange,
  onLayout,
  onPatch,
}: {
  prefs: DisplayPrefs
  layout: Layout
  search: FiltersSearch
  compact?: boolean
  kinds?: boolean
  cards?: boolean
  cardTags?: boolean
  statuses?: boolean
  statusField?: boolean
  onChange: (next: DisplayPrefs) => void
  onLayout?: (next: Layout) => void
  onPatch: (next: Partial<FiltersSearch>) => void
}) {
  const sort = sortOf(search)
  const sortChanged = sort !== defaultSort(search)
  const shownLayout = cards ? layout : 'list'
  const offered = PROPERTIES.filter((key) => statusField || key !== 'status')
  return (
    <DisplayMenu
      layout={onLayout ? { value: layout, onChange: onLayout } : undefined}
      ordering={{
        items: sortsFor(search).map((value) => ({ value, label: SORT_LABELS[value] })),
        value: sort,
        onChange: (next) => {
          const picked = sortsFor(search).find((value) => value === next)
          if (picked) onPatch({ sort: picked })
        },
      }}
      grouping={{
        items: GROUPINGS.filter(
          (g) => (kinds || g.value !== 'kind') && (statuses || g.value !== 'status'),
        ),
        value: prefs.group,
        onChange: (next) => {
          const group = GROUPINGS.find((g) => g.value === next)?.value
          if (group) onChange({ ...prefs, group })
        },
      }}
      fields={{
        label: 'Show on each artifact',
        items: offered
          .filter((key) => !(cards && layout === 'grid' && key === 'summary'))
          .map((key) => ({
            key,
            label: PROPERTY_LABELS[key],
            hint: PROPERTY_HINTS[key],
          })),
        shown: offered.filter((p) => shows(prefs, p, shownLayout, cardTags)),
        onChange: (picked) => {
          const shown =
            statusField || !shows(prefs, 'status', shownLayout, cardTags)
              ? picked
              : [...picked, 'status']
          onChange(
            cards
              ? withShown(prefs, shown, layout, cardTags)
              : { ...prefs, hidden: PROPERTIES.filter((p) => !shown.includes(p)) },
          )
        },
      }}
      changed={!isDefaultDisplay(prefs) || sortChanged}
      onReset={() => {
        onChange(DEFAULT_DISPLAY)
        if (sortChanged) onPatch({ sort: undefined })
      }}
      compact={compact}
    />
  )
}
