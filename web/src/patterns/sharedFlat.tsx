import type { ReactNode } from 'react'
import { DisplayMenu, type DisplayLayout, type DisplayMenuProps } from './DisplayMenu'
import {
  IndexBody,
  type ActionsColumn,
  type CardContext,
  type Column,
  type IndexBodyProps,
  type IndexGroup,
} from './IndexBody'
import { filterSection, type SharedState } from './sharedToolbar'
import type { ViewState } from './StateView'

export const GROUP_BY_KIND = 'kind'
export const GROUP_BY_NONE = 'none'

export interface FlatGrouping<F> {
  id: string
  label: string
  groupOf: (row: F) => string
  order?: readonly string[]
}

export interface FlatOrdering<F> {
  id: string
  label: string
  compare: (a: F, b: F) => number
}

export interface FlatList<F> {
  columns: Column<F>[]
  rowKey: (row: F) => string
  rowActions?: (row: F) => ReactNode
  actionsColumn?: ActionsColumn
  pinnedActions?: boolean
  tableExtraClassName?: string
  groupings?: FlatGrouping<F>[]
  orderings?: FlatOrdering<F>[]
  messages: { loading: ReactNode; empty: ReactNode; nothingFound?: ReactNode; failed?: ReactNode }
  kindLabel?: string
  grouping: string
  onGroupingChange: (id: string) => void
  ordering?: string
  onOrderingChange?: (id: string) => void
  layout?: { value: DisplayLayout; onChange: (next: DisplayLayout) => void }
  card?: (row: F, context: CardContext) => ReactNode
  fields?: DisplayMenuProps['fields']
  nested?: IndexBodyProps<F>['nested']
  rowProps?: IndexBodyProps<F>['rowProps']
  onRowActivate?: (row: F) => void
  onRowModifiedActivate?: IndexBodyProps<F>['onRowModifiedActivate']
  selectedKey?: string | null
  rowClassName?: (row: F) => string | undefined
  selection?: IndexBodyProps<F>['selection']
}

export function flatList<F>(flat: FlatList<F>): FlatList<unknown> {
  return flat as unknown as FlatList<unknown>
}

export function isKindGrouping(flat: FlatList<unknown> | undefined, grouping: string | undefined) {
  return !flat || grouping === undefined || grouping === GROUP_BY_KIND
}

export function orderingCompare(flat: FlatList<unknown> | undefined) {
  const orderings = flat?.orderings ?? []
  const first = orderings[0]
  const picked = orderings.find((o) => o.id === flat?.ordering) ?? first
  return { picked, isDefault: !picked || picked === first }
}

export function FlatDisplay({ flat }: { flat: FlatList<unknown> }) {
  const orderings = flat.orderings ?? []
  const { picked, isDefault } = orderingCompare(flat)
  const grouping = flat.grouping || GROUP_BY_KIND
  const changed = grouping !== GROUP_BY_KIND || !isDefault
  return (
    <DisplayMenu
      layout={flat.layout}
      fields={flat.fields}
      grouping={{
        items: [
          { value: GROUP_BY_KIND, label: flat.kindLabel ?? 'Kind' },
          ...(flat.groupings ?? []).map((g) => ({ value: g.id, label: g.label })),
          { value: GROUP_BY_NONE, label: 'None' },
        ],
        value: grouping,
        onChange: flat.onGroupingChange,
      }}
      ordering={
        orderings.length > 1 && flat.onOrderingChange
          ? {
              items: orderings.map((o) => ({ value: o.id, label: o.label })),
              value: picked?.id ?? '',
              onChange: flat.onOrderingChange,
            }
          : undefined
      }
      changed={changed}
      onReset={() => {
        flat.onGroupingChange(GROUP_BY_KIND)
        if (orderings[0]) flat.onOrderingChange?.(orderings[0].id)
      }}
    />
  )
}

export function FlatBody({ flat, state }: { flat: FlatList<unknown>; state: SharedState }) {
  const sections = state.sections
  const pending = sections.some((s) => s.isPending)
  const failed = sections.some((s) => s.isError)
  const retryable = new Set(sections.flatMap((s) => (s.isError && s.refetch ? [s.refetch] : [])))
  const onRetry =
    retryable.size > 0 ? () => retryable.forEach((refetch) => void refetch()) : undefined
  const filtered = sections.map((s) => filterSection(state, s, s.rows ?? []))
  const source = sections.reduce((n, s) => n + (s.toFlat ? (s.rows?.length ?? 0) : 0), 0)
  if (import.meta.env.DEV && sections.some((s) => !s.toFlat))
    console.error('sharedToolbar.flat: every sharedSection needs toFlat to join the flat table')
  const narrowed = filtered.some((f) => f.narrowed)
  const { picked } = orderingCompare(flat)
  const sort = (rows: unknown[]) => (picked ? [...rows].sort(picked.compare) : rows)
  const rows = sort(
    filtered.flatMap((f, i) => {
      const toFlat = sections[i]?.toFlat
      return toFlat ? f.rows.map(toFlat) : []
    }),
  )
  const viewState: ViewState | 'ready' = pending
    ? 'loading'
    : failed
      ? 'failed'
      : source === 0
        ? 'empty'
        : narrowed && rows.length === 0
          ? 'nothing_found'
          : 'ready'
  const grouping = (flat.groupings ?? []).find((g) => g.id === flat.grouping)
  const groups: IndexGroup<unknown>[] | undefined = grouping
    ? buildGroups(rows, grouping)
    : undefined
  return (
    <IndexBody
      columns={flat.columns}
      rows={rows}
      rowKey={flat.rowKey}
      state={viewState}
      onRetry={onRetry}
      messages={flat.messages}
      rowActions={flat.rowActions}
      actionsColumn={flat.actionsColumn}
      pinnedActions={flat.pinnedActions}
      tableExtraClassName={flat.tableExtraClassName}
      groups={groups}
      view={flat.layout?.value === 'grid' && flat.card ? 'cards' : 'table'}
      card={flat.card}
      nested={flat.nested}
      rowProps={flat.rowProps}
      onRowActivate={flat.onRowActivate}
      onRowModifiedActivate={flat.onRowModifiedActivate}
      selectedKey={flat.selectedKey}
      rowClassName={flat.rowClassName}
      selection={flat.selection}
    />
  )
}

function buildGroups(rows: unknown[], grouping: FlatGrouping<unknown>): IndexGroup<unknown>[] {
  const byLabel = new Map<string, unknown[]>()
  for (const row of rows) {
    const label = grouping.groupOf(row)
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
    .map(([label, list]) => ({ key: `${grouping.id}:${label}`, label, rows: list }))
}
