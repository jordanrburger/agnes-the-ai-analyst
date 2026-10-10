import {
  Button,
  ButtonInline,
  Popover,
  Select,
  Checkbox,
  Separator,
  ToggleGroup,
  Tooltip,
  type SelectItem,
} from '@keboola/design'
import { LayoutGrid, Rows3, SlidersHorizontal } from '@keboola/design/icons'
import { useState } from 'react'
import { T } from '../artifacts-preview/styles'
import type { ArtifactRowData } from '../artifacts-preview/types'
import { accessShort, ownerName } from './columns'
import { SORT_LABELS, YOU, defaultSort, sortOf, type FiltersSearch, type Sort } from './state'

export type Grouping = 'none' | 'status' | 'owner' | 'agent' | 'access' | 'edited' | 'tags'

export const PROPERTIES = [
  'status',
  'made_by',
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
  tags: 'Tags',
  summary: 'Summary',
  marks: 'Marks',
  made_by: 'Made by',
  access: 'Access',
  created: 'Created',
  opens: 'Opens',
  edited: 'Edited',
}

const PROPERTY_HINTS: Partial<Record<Property, string>> = {
  marks: 'New, live data, open comments and link warnings',
  opens: 'How often it was opened, on artifacts you manage',
}

export type Layout = 'list' | 'grid'

export interface DisplayPrefs {
  group: Grouping
  hidden: readonly Property[]
  layout?: Layout
}

export function layoutOf(prefs: DisplayPrefs): Layout {
  return prefs.layout === 'grid' ? 'grid' : 'list'
}

export const DEFAULT_DISPLAY: DisplayPrefs = { group: 'none', hidden: ['created', 'opens'] }

const GROUPINGS: { value: Grouping; label: string }[] = [
  { value: 'none', label: 'No grouping' },
  { value: 'status', label: 'Status' },
  { value: 'owner', label: 'Owner' },
  { value: 'agent', label: 'Agent' },
  { value: 'tags', label: 'Tags' },
  { value: 'access', label: 'Access' },
  { value: 'edited', label: 'Last edited' },
]

export const GROUP_LABELS = Object.fromEntries(GROUPINGS.map((g) => [g.value, g.label])) as Record<
  Grouping,
  string
>

const GROUP_ITEMS: SelectItem[] = GROUPINGS.map((g) => ({ value: g.value, label: g.label }))

const STORAGE_KEY = 'agnes.artifacts-filters.display'

const OPT_IN: readonly Property[] = ['opens']

export function storedDisplay(prefs: DisplayPrefs): DisplayPrefs & { shown: Property[] } {
  return { ...prefs, shown: OPT_IN.filter((p) => !prefs.hidden.includes(p)) }
}

export function parseDisplay(value: unknown): DisplayPrefs {
  if (!value || typeof value !== 'object') return DEFAULT_DISPLAY
  const parsed = value as { group?: unknown; hidden?: unknown; layout?: unknown; shown?: unknown }
  const group = GROUPINGS.find((g) => g.value === parsed.group)?.value ?? DEFAULT_DISPLAY.group
  const raw = parsed.hidden
  const shown = Array.isArray(parsed.shown) ? parsed.shown : []
  const hidden = Array.isArray(raw)
    ? PROPERTIES.filter((p) => raw.includes(p) || (OPT_IN.includes(p) && !shown.includes(p)))
    : DEFAULT_DISPLAY.hidden
  return parsed.layout === 'grid' ? { group, hidden, layout: 'grid' } : { group, hidden }
}

function storageKey(place: string): string {
  return place === 'all' ? STORAGE_KEY : `${STORAGE_KEY}.${place}`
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

export function shows(prefs: DisplayPrefs, property: Property): boolean {
  return !prefs.hidden.includes(property)
}

export function isDefaultDisplay(prefs: DisplayPrefs): boolean {
  return (
    prefs.group === DEFAULT_DISPLAY.group &&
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
const STATUS_ORDER = ['Draft', 'Final', 'In trash']
const ACCESS_ORDER = ['Private', 'Selected', 'Everyone', 'Public link']
const EDITED_ORDER = ['Today', '1 to 7 days ago', '8 to 30 days ago', 'Over 30 days ago', 'Never']
const NO_AGENT = '\u0000no-agent'
const NO_TAGS = '\u0000no-tags'
const UNKNOWN = '\u0000unknown'
const LAST = new Set([NO_AGENT, NO_TAGS, UNKNOWN])
const SENTINEL_LABELS: Record<string, string> = {
  [NO_AGENT]: 'Not made by an agent',
  [NO_TAGS]: 'No tags',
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

function keysOf(row: ArtifactRowData, group: Grouping, me: string | null, now: Date): string[] {
  switch (group) {
    case 'status':
      return [row.status === 'final' ? 'Final' : row.status === 'trashed' ? 'In trash' : 'Draft']
    case 'owner':
      return [ownerName(row, me)]
    case 'agent':
      return [row.created_by_agent_name || NO_AGENT]
    case 'access':
      return [accessShort(row) ?? UNKNOWN]
    case 'edited':
      return [editedBucket(row.updated_at, now)]
    case 'tags':
      return row.my_tags && row.my_tags.length > 0 ? [...row.my_tags] : [NO_TAGS]
    default:
      return []
  }
}

function fixedOrder(group: Grouping, first: readonly string[]): readonly string[] {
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
): RowGroup[] | undefined {
  if (group === 'none') return undefined
  const byKey = new Map<string, ArtifactRowData[]>()
  for (const row of rows)
    for (const key of keysOf(row, group, me, now)) {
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

function sortsFor(search: FiltersSearch): Sort[] {
  return search.q
    ? ['relevance', 'updated', 'created', 'title', 'opens']
    : ['updated', 'created', 'title', 'opens']
}

export function DisplayMenu({
  prefs,
  layout,
  search,
  compact = false,
  onChange,
  onLayout,
  onPatch,
}: {
  prefs: DisplayPrefs
  layout: Layout
  search: FiltersSearch
  compact?: boolean
  onChange: (next: DisplayPrefs) => void
  onLayout: (next: Layout) => void
  onPatch: (next: Partial<FiltersSearch>) => void
}) {
  const sort = sortOf(search)
  const sortChanged = sort !== defaultSort(search)
  const changed = !isDefaultDisplay(prefs) || sortChanged
  const sortItems: SelectItem[] = sortsFor(search).map((value) => ({
    value,
    label: SORT_LABELS[value],
  }))
  const toggle = (property: Property, on: boolean) =>
    onChange({
      ...prefs,
      hidden: on
        ? prefs.hidden.filter((p) => p !== property)
        : [...prefs.hidden.filter((p) => p !== property), property],
    })
  const trigger = (
    <Popover.Trigger asChild>
      <Button
        type="button"
        variant="invisible"
        size="small"
        aria-label={compact ? `Display${changed ? ' (changed)' : ''}` : undefined}
      >
        <SlidersHorizontal aria-hidden size={16} />
        {compact ? null : 'Display'}
        {changed && !compact && <span className="tw:sr-only">(changed)</span>}
        {changed && (
          <span
            aria-hidden
            className="tw:inline-block tw:size-1.5 tw:rounded-full"
            style={{ background: T.primary }}
          />
        )}
      </Button>
    </Popover.Trigger>
  )
  return (
    <Popover>
      {compact ? (
        <Tooltip tooltip={changed ? 'Display (changed)' : 'Display'} triggerAsChild>
          {trigger}
        </Tooltip>
      ) : (
        trigger
      )}
      <Popover.Content align="end" collisionPadding={16} className="tw:w-80 tw:p-4">
        <div className="tw:flex tw:flex-col tw:gap-4">
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id="display-layout" className="tw:text-sm" style={{ color: T.textSecondary }}>
              Layout
            </span>
            <ToggleGroup
              type="single"
              size="small"
              aria-labelledby="display-layout"
              value={layout}
              onValueChange={(next) => {
                if (next === 'grid' || next === 'list') onLayout(next)
              }}
            >
              <ToggleGroup.Item value="list" aria-label="List">
                <Rows3 aria-hidden size={14} />
                List
              </ToggleGroup.Item>
              <ToggleGroup.Item value="grid" aria-label="Grid">
                <LayoutGrid aria-hidden size={14} />
                Grid
              </ToggleGroup.Item>
            </ToggleGroup>
          </div>
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id="display-ordering" className="tw:text-sm" style={{ color: T.textSecondary }}>
              Ordering
            </span>
            <span className="tw:w-40">
              <Select
                aria-labelledby="display-ordering"
                sizing="small"
                items={sortItems}
                value={sort}
                onValueChange={(next) => {
                  const picked = sortsFor(search).find((value) => value === next)
                  if (picked) onPatch({ sort: picked })
                }}
              />
            </span>
          </div>
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id="display-grouping" className="tw:text-sm" style={{ color: T.textSecondary }}>
              Grouping
            </span>
            <span className="tw:w-40">
              <Select
                aria-labelledby="display-grouping"
                sizing="small"
                items={GROUP_ITEMS}
                value={prefs.group}
                onValueChange={(next) => {
                  const group = GROUPINGS.find((g) => g.value === next)?.value
                  if (group) onChange({ ...prefs, group })
                }}
              />
            </span>
          </div>
          <Separator orientation="horizontal" />
          <div className="tw:flex tw:flex-col tw:gap-2">
            <span id="display-properties" className="tw:text-sm" style={{ color: T.textSecondary }}>
              Show on each artifact
            </span>
            <div
              role="group"
              aria-labelledby="display-properties"
              className="tw:grid tw:grid-cols-2 tw:gap-x-3 tw:gap-y-2"
            >
              {PROPERTIES.map((property) => (
                <Checkbox
                  key={property}
                  checked={shows(prefs, property)}
                  tooltip={PROPERTY_HINTS[property]}
                  onCheckedChange={(on) => toggle(property, on === true)}
                >
                  {PROPERTY_LABELS[property]}
                </Checkbox>
              ))}
            </div>
          </div>
          <span>
            <ButtonInline
              disabled={!changed}
              onClick={() => {
                onChange(DEFAULT_DISPLAY)
                if (sortChanged) onPatch({ sort: undefined })
              }}
            >
              Reset to default
            </ButtonInline>
          </span>
        </div>
      </Popover.Content>
    </Popover>
  )
}
