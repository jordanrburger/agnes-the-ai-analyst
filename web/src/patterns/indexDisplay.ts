import { isValidElement, type ReactNode } from 'react'
import type { DisplayChoice, DisplayLayoutChoice, DisplayMenuProps } from './DisplayMenu'
import type { IndexGroup, IndexView } from './IndexBody'

export interface IndexGrouping<T> {
  id: string
  label: string
  groupOf?: (row: T) => string
  build?: (rows: T[]) => IndexGroup<T>[] | undefined
  order?: readonly string[]
  head?: (key: string) => { hint?: ReactNode; end?: ReactNode; anchorId?: string }
}

export interface IndexOrdering<T> {
  id: string
  label: string
  compare?: (a: T, b: T) => number
}

/**
 * The ordering names every list shares (see "Ordering a list" in the
 * patterns README). A list's Display menu starts with its own default, then
 * offers these in this order, then its own extras. Each one has one direction:
 * names A–Z, dates newest first. A list never offers the reverse.
 */
export const ORDER_LABELS = {
  name: 'Name',
  edited: 'Last edited',
  /** Last edited, for conversations: nobody edits a chat, it gets new messages. */
  activity: 'Last activity',
  created: 'Created',
  /** Created, for lists of things people add rather than make (Library). */
  added: 'Added',
} as const

/** Shared names in the order a Display menu lists them. */
export const SHARED_ORDER: readonly string[] = Object.values(ORDER_LABELS)

export interface IndexDisplay<T> {
  layout?: DisplayLayoutChoice
  grouping?: { items: readonly IndexGrouping<T>[]; value: string; onChange: (id: string) => void }
  ordering?: { items: readonly IndexOrdering<T>[]; value: string; onChange: (id: string) => void }
  fields?: DisplayMenuProps['fields']
  changed?: boolean
  onReset?: () => void
  notes?: readonly string[]
}

export function isStructuredDisplay<T>(
  display: ReactNode | IndexDisplay<T>,
): display is IndexDisplay<T> {
  return (
    typeof display === 'object' &&
    display !== null &&
    !isValidElement(display) &&
    !Array.isArray(display)
  )
}

export function pickedGrouping<T>(display: IndexDisplay<T>): IndexGrouping<T> | undefined {
  return display.grouping?.items.find((g) => g.id === display.grouping?.value)
}

export function pickedOrdering<T>(display: IndexDisplay<T>): IndexOrdering<T> | undefined {
  const items = display.ordering?.items ?? []
  return items.find((o) => o.id === display.ordering?.value) ?? items[0]
}

export function sortRows<T>(rows: T[], display: IndexDisplay<T>): T[] {
  const picked = pickedOrdering(display)
  return picked?.compare ? [...rows].sort(picked.compare) : rows
}

export function buildGroups<T>(rows: T[], grouping: IndexGrouping<T>): IndexGroup<T>[] | undefined {
  if (grouping.build) return grouping.build(rows)
  const { groupOf } = grouping
  if (!groupOf) return undefined
  const byLabel = new Map<string, T[]>()
  for (const row of rows) {
    const label = groupOf(row)
    const list = byLabel.get(label)
    if (list) list.push(row)
    else byLabel.set(label, [row])
  }
  const order = grouping.order ?? []
  const rank = (label: string) => {
    const i = order.indexOf(label)
    return i === -1 ? order.length : i
  }
  return [...byLabel.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([label, list]) => ({
      key: `${grouping.id}:${label}`,
      label,
      rows: list,
      ...grouping.head?.(label),
    }))
}

export function displayChanged<T>(display: IndexDisplay<T>): boolean {
  if (display.changed !== undefined) return display.changed
  const g = display.grouping
  const o = display.ordering
  return (
    (g !== undefined && g.items[0] !== undefined && g.value !== g.items[0].id) ||
    (o !== undefined && o.items[0] !== undefined && o.value !== o.items[0].id)
  )
}

export function resetDisplay<T>(display: IndexDisplay<T>): void {
  if (display.onReset) return display.onReset()
  const g = display.grouping?.items[0]
  const o = display.ordering?.items[0]
  if (g) display.grouping?.onChange(g.id)
  if (o) display.ordering?.onChange(o.id)
}

export function displayNotes<T>(display: IndexDisplay<T>): string[] {
  const notes: string[] = []
  const o = display.ordering
  if (o && o.items[0] && o.value !== o.items[0].id)
    notes.push(`Sorted by ${(pickedOrdering(display)?.label ?? '').toLowerCase()}`)
  const g = display.grouping
  if (g && g.items[0] && g.value !== g.items[0].id) {
    const picked = pickedGrouping(display)
    notes.push(picked?.groupOf ? `Grouped by ${picked.label.toLowerCase()}` : 'Not grouped')
  }
  notes.push(...(display.notes ?? []))
  return notes
}

export function layoutView<T>(display: IndexDisplay<T> | undefined): IndexView | undefined {
  if (!display?.layout) return undefined
  return display.layout.value === 'grid' ? 'cards' : 'table'
}

export function displayMenuProps<T>(display: IndexDisplay<T>): DisplayMenuProps {
  const choices = (items: readonly { id: string; label: string }[]): DisplayChoice[] =>
    items.map((i) => ({ value: i.id, label: i.label }))
  return {
    layout: display.layout,
    fields: display.fields,
    grouping: display.grouping && {
      items: choices(display.grouping.items),
      value: display.grouping.value,
      onChange: display.grouping.onChange,
    },
    ordering:
      display.ordering && display.ordering.items.length > 1
        ? {
            items: choices(display.ordering.items),
            value: pickedOrdering(display)?.id ?? '',
            onChange: display.ordering.onChange,
          }
        : undefined,
    changed: displayChanged(display),
    onReset: () => resetDisplay(display),
  }
}
