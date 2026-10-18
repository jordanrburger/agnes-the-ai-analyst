import { Button, Checkbox, Table } from '@keboola/design'
import {
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react'
import { GroupHeadRow, GroupToggle, type GroupHeadProps } from './groupToggle'
import { SkeletonCards, SkeletonRows } from './PageSkeleton'
import { StateView, type ViewState } from './StateView'

/* app/web/static/js/table_scroll_cue.js binds every `.data-table-wrap` it can
   see at DOMContentLoaded, which on an SPA page is before React has rendered
   one — and the MutationObserver it then parks watches an already-bound wrap's
   own subtree, not the document, so a wrap mounted later is never adopted. The
   module anticipates exactly this and exposes `scan()` for "a page that
   injects one can say so"; without the call the pinned-actions column keeps
   no `is-cue-right`, and with it no shadow — the cue that says the table
   continues underneath the frozen column. `watch()` is guarded by
   `data-cue-bound`, so calling scan again is free. */
declare global {
  interface Window {
    AgnesTableScrollCue?: { scan: () => void; update: (wrap: Element) => void }
  }
}

export interface Column<T> {
  id: string
  header: ReactNode
  cell: (row: T) => ReactNode
  className?: string
  /** Class on the `<th>` — a responsive rule that hides a column by class
      has to reach its header as well as its cells. */
  headClassName?: string
  headTitle?: string
  /** A `<col>` for this column. Any column carrying one renders the
      `<colgroup>`, which `table-layout: fixed` needs to bind widths. */
  col?: { className?: string; width?: string }
}

/** The trailing Actions column's own hooks, for the same reasons. */
export type ActionsColumn = Pick<Column<unknown>, 'className' | 'headClassName' | 'col'>

export type IndexView = 'table' | 'cards'

export interface RowSelection<T> {
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
  label: (row: T) => string
  selectable?: (row: T) => boolean
}

export interface IndexBodyProps<T> {
  columns: Column<T>[]
  rows: T[] | undefined
  rowKey: (row: T) => string
  state: ViewState | 'ready'
  messages: {
    loading: ReactNode
    empty: ReactNode
    nothingFound?: ReactNode
    failed?: ReactNode
    blocked?: ReactNode
    notFound?: ReactNode
  }
  emptyAction?: ReactNode
  onClear?: () => void
  rowActions?: (row: T) => ReactNode
  /** Classes for one record's `<tr>` or card `<article>`, e.g. a revoked
      token's tint. Added to the pattern's own class, never replacing it. */
  rowClassName?: (row: T) => string | undefined
  selectedKey?: string | null
  pinnedActions?: boolean
  tableClassName?: 'data-table' | 'ds-table'
  /** Page classes added to the table's, e.g. `adp-table`. */
  tableExtraClassName?: string
  actionsColumn?: ActionsColumn
  /** Rendered inside `.data-table-wrap`, after the table. */
  footer?: ReactNode
  /** `'cards'` renders each row as `card(row)` in a fluid grid, with
      `rowActions(row)` in the card's footer, instead of the table. */
  view?: IndexView
  card?: (row: T) => ReactNode
  onRowActivate?: (row: T) => void
  groups?: IndexGroup<T>[]
  selection?: RowSelection<T>
  groupHead?: GroupHeadProps
  results?: never
}

export interface IndexGroup<T> {
  key: string
  label: ReactNode
  /** Replaces the row count beside the label ("3 requests"). */
  countLabel?: ReactNode
  rows: T[]
}

const ROW_ACTIVATE_EXEMPT_SELECTOR = [
  'a',
  'button',
  'input',
  'select',
  'textarea',
  'summary',
  'label',
  '[contenteditable]:not([contenteditable="false"])',
  '[role="button"]',
  '[role="link"]',
  '[role="checkbox"]',
  '[role="switch"]',
  '[role="radio"]',
  '[role="tab"]',
  '[role="option"]',
  '[role="menuitem"]',
  '[data-row-actions]',
  '[data-row-activate-ignore]',
].join(', ')

const SELECTION_DRAG_THRESHOLD_PX = 4

type PointerOrigin = { x: number; y: number } | null

function isRowActivateExempt(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  return target.closest(ROW_ACTIVATE_EXEMPT_SELECTOR) !== null
}

function isModifiedClick(event: ReactMouseEvent<HTMLElement>): boolean {
  return event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey
}

function endedTextSelection(origin: PointerOrigin, event: ReactMouseEvent<HTMLElement>): boolean {
  if (!origin) return false
  const moved = Math.hypot(event.clientX - origin.x, event.clientY - origin.y)
  if (moved <= SELECTION_DRAG_THRESHOLD_PX) return false
  const selection = typeof window !== 'undefined' ? window.getSelection?.() : null
  return !!selection && selection.toString().length > 0
}

function focusPrimaryTarget(rowElement: HTMLElement) {
  const candidates = rowElement.querySelectorAll<HTMLElement>('a[href], button')
  const primary = Array.from(candidates).find((el) => !el.closest('[data-row-actions]'))
  primary?.focus({ preventScroll: true })
}

function useRowActivation<T>(onRowActivate: ((row: T) => void) | undefined) {
  const pointerOrigin = useRef<PointerOrigin>(null)
  return (row: T) => {
    if (!onRowActivate) return {}
    return {
      onMouseDown: (event: ReactMouseEvent<HTMLElement>) => {
        pointerOrigin.current = { x: event.clientX, y: event.clientY }
      },
      onClick: (event: ReactMouseEvent<HTMLElement>) => {
        const origin = pointerOrigin.current
        pointerOrigin.current = null
        if (isModifiedClick(event)) return
        if (isRowActivateExempt(event.target)) return
        if (endedTextSelection(origin, event)) return
        focusPrimaryTarget(event.currentTarget)
        onRowActivate(row)
      },
    }
  }
}

const NOTHING_FOUND = 'Nothing matches this search.'

function ClearSearchButton({ onClear }: { onClear: () => void }) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={onClear}>
      Clear search and filters
    </Button>
  )
}

export function stateAction(
  state: ViewState | 'ready',
  emptyAction: ReactNode,
  onClear: (() => void) | undefined,
): ReactNode {
  if (state === 'empty') return emptyAction
  if (state === 'nothing_found' && onClear) return <ClearSearchButton onClear={onClear} />
  return undefined
}

const MESSAGE_BY_STATE: Record<ViewState, keyof IndexBodyProps<unknown>['messages']> = {
  loading: 'loading',
  empty: 'empty',
  nothing_found: 'nothingFound',
  failed: 'failed',
  blocked: 'blocked',
  not_found: 'notFound',
}

export function IndexBody<T>({
  columns,
  rows,
  rowKey,
  state,
  messages,
  emptyAction,
  onClear,
  rowActions,
  rowClassName,
  selectedKey,
  pinnedActions,
  tableClassName = 'data-table',
  tableExtraClassName,
  actionsColumn,
  footer,
  view = 'table',
  card,
  onRowActivate,
  groups,
  selection,
  groupHead,
}: IndexBodyProps<T>) {
  const rowActivation = useRowActivation(onRowActivate)
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set())
  const toggleGroup = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  useEffect(() => {
    window.AgnesTableScrollCue?.scan()
  }, [view])
  const colSpan = columns.length + (rowActions ? 1 : 0) + (selection ? 1 : 0)
  const visibleRows = groups
    ? groups.filter((g) => !collapsed.has(g.key)).flatMap((g) => g.rows)
    : (rows ?? [])
  const selectableKeys = selection
    ? visibleRows.filter((row) => selection.selectable?.(row) ?? true).map(rowKey)
    : []
  const selectableSignature = JSON.stringify(selectableKeys)
  useEffect(() => {
    if (!selection || state !== 'ready') return
    const keep = new Set(JSON.parse(selectableSignature) as string[])
    const pruned = [...selection.selected].filter((key) => keep.has(key))
    if (pruned.length !== selection.selected.size) selection.onChange(new Set(pruned))
  }, [selectableSignature, selection, state])
  const checkedCount = selection
    ? selectableKeys.filter((key) => selection.selected.has(key)).length
    : 0
  const headChecked =
    checkedCount === 0
      ? false
      : checkedCount === selectableKeys.length
        ? true
        : ('indeterminate' as const)
  const toggleAll = () => {
    if (!selection) return
    const next = new Set(selection.selected)
    if (headChecked === true) selectableKeys.forEach((key) => next.delete(key))
    else selectableKeys.forEach((key) => next.add(key))
    selection.onChange(next)
  }
  const toggleRow = (key: string) => {
    if (!selection) return
    const next = new Set(selection.selected)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    selection.onChange(next)
  }
  const messageKey = state === 'ready' ? undefined : MESSAGE_BY_STATE[state]
  const message = messageKey
    ? (messages[messageKey] ?? (messageKey === 'nothingFound' ? NOTHING_FOUND : undefined))
    : undefined
  const action = stateAction(state, emptyAction, onClear)
  const renderCard = (row: T, keyPrefix = '') => (
    <article
      className={[
        'index-card',
        onRowActivate && 'index-card--activatable',
        selectedKey === rowKey(row) && 'is-selected',
        selection?.selected.has(rowKey(row)) && 'is-checked',
        rowClassName?.(row),
      ]
        .filter(Boolean)
        .join(' ')}
      key={keyPrefix + rowKey(row)}
      {...rowActivation(row)}
    >
      {selection && (selection.selectable?.(row) ?? true) && (
        <span className="index-select__box index-card__select" data-row-actions>
          <Checkbox
            checked={selection.selected.has(rowKey(row))}
            aria-label={selection.label(row)}
            onCheckedChange={() => toggleRow(rowKey(row))}
          />
        </span>
      )}
      <div className="index-card__body">{card?.(row)}</div>
      {rowActions && (
        <div className="index-card__actions" data-row-actions>
          {rowActions(row)}
        </div>
      )}
    </article>
  )
  const renderRow = (row: T, keyPrefix = '') => (
    <Table.Row
      key={keyPrefix + rowKey(row)}
      className={
        [
          onRowActivate && 'index-row--activatable',
          selectedKey === rowKey(row) && 'is-selected',
          selection?.selected.has(rowKey(row)) && 'is-checked',
          rowClassName?.(row),
        ]
          .filter(Boolean)
          .join(' ') || undefined
      }
      {...rowActivation(row)}
    >
      {selection && (
        <Table.Cell className="index-select">
          {(selection.selectable?.(row) ?? true) && (
            <span className="index-select__box">
              <Checkbox
                checked={selection.selected.has(rowKey(row))}
                aria-label={selection.label(row)}
                onCheckedChange={() => toggleRow(rowKey(row))}
              />
            </span>
          )}
        </Table.Cell>
      )}
      {columns.map((col) => (
        <Table.Cell key={col.id} className={col.className}>
          {col.cell(row)}
        </Table.Cell>
      ))}
      {rowActions && (
        <Table.Cell className={actionsColumn?.className ?? 'num'} data-row-actions>
          {rowActions(row)}
        </Table.Cell>
      )}
    </Table.Row>
  )
  if (view === 'cards' && card) {
    // `footer` follows the grid exactly as it follows the table: after the
    // state message or the rows, in every state.
    return (
      <>
        {state === 'loading' ? (
          <SkeletonCards label={message} />
        ) : state !== 'ready' ? (
          message !== undefined && <StateView state={state} message={message} action={action} />
        ) : groups ? (
          groups.map((group) => {
            const open = !collapsed.has(group.key)
            return (
              <section
                className={open ? 'fbar-cardsec' : 'fbar-cardsec is-collapsed'}
                key={group.key}
              >
                <div className="fbar-cardsec__head">
                  <GroupToggle
                    label={group.label}
                    count={group.rows.length}
                    countLabel={group.countLabel}
                    open={open}
                    onToggle={() => toggleGroup(group.key)}
                  />
                </div>
                {open && (
                  <div className="index-cards">
                    {group.rows.map((row) => renderCard(row, `${group.key}:`))}
                  </div>
                )}
              </section>
            )
          })
        ) : (
          <div className="index-cards">{(rows ?? []).map((row) => renderCard(row))}</div>
        )}
        {footer}
      </>
    )
  }
  const cols = [
    ...(selection ? [{ className: 'index-select-col' }] : []),
    ...columns.map((c) => c.col),
    ...(rowActions ? [actionsColumn?.col] : []),
  ]
  const classes = [
    tableClassName,
    tableExtraClassName,
    pinnedActions && 'data-table--pinned-actions',
  ]
  return (
    <div className="data-table-wrap">
      <table className={classes.filter(Boolean).join(' ')}>
        {cols.some(Boolean) && (
          <colgroup>
            {cols.map((c, i) => (
              <col
                key={i}
                className={c?.className}
                style={c?.width ? { width: c.width } : undefined}
              />
            ))}
          </colgroup>
        )}
        {/* Native `<thead>/<tr>/<th>`, not `Table.Header`/`Table.Row`/
            `Table.Head` — the header cells already carry an accepted,
            instance-wide color-contrast finding (`web/gates/a11y-allowlist.
            json`, "one instance-wide token decision, not a per-page fix"),
            and the a11y gate's Jinja-twin comparison keys a violation to the
            offending element's own markup: adding so much as a spacing class
            here turns the SAME accepted finding into what the gate reads as
            a new one on a new element. The body keeps the DS `Table.*`
            leaves, which carry no such finding. */}
        <thead>
          {groupHead && <GroupHeadRow colSpan={colSpan} {...groupHead} />}
          <tr>
            {selection && (
              <th className="index-select">
                {selectableKeys.length > 0 && (
                  <span className="index-select__box">
                    <Checkbox
                      checked={headChecked}
                      aria-label="Select all shown"
                      onCheckedChange={toggleAll}
                    />
                  </span>
                )}
              </th>
            )}
            {columns.map((col) => (
              <th key={col.id} className={col.headClassName} title={col.headTitle}>
                {col.header}
              </th>
            ))}
            {rowActions && <th className={actionsColumn?.headClassName ?? 'num'}>Actions</th>}
          </tr>
        </thead>
        <Table.Body>
          {state === 'loading' && <SkeletonRows columns={colSpan} label={message} />}
          {state !== 'ready' && state !== 'loading' && message !== undefined && (
            <StateView state={state} message={message} action={action} asRow={{ colSpan }} />
          )}
          {state === 'ready' && !groups && (rows ?? []).map((row) => renderRow(row))}
        </Table.Body>
        {state === 'ready' &&
          groups?.map((group) => {
            const open = !collapsed.has(group.key)
            return (
              <Table.Body
                key={group.key}
                className={open ? 'fbar-group' : 'fbar-group is-collapsed'}
              >
                <tr className="fbar-grouprow">
                  <td colSpan={colSpan}>
                    <GroupToggle
                      label={group.label}
                      count={group.rows.length}
                      countLabel={group.countLabel}
                      open={open}
                      onToggle={() => toggleGroup(group.key)}
                    />
                  </td>
                </tr>
                {open && group.rows.map((row) => renderRow(row, `${group.key}:`))}
              </Table.Body>
            )
          })}
      </table>
      {footer}
    </div>
  )
}

export type IndexResultsProps<T> = Pick<
  IndexBodyProps<T>,
  'messages' | 'emptyAction' | 'onClear' | 'footer'
> & {
  results: (rows: T[]) => ReactNode
}

const NO_CARD = () => null
const NO_KEY = () => ''

export function IndexResults<T>({
  results,
  rows,
  state,
  ...rest
}: IndexResultsProps<T> & { rows: T[]; state: ViewState | 'ready' }) {
  if (state === 'ready') {
    return (
      <>
        {rows.length > 0 && results(rows)}
        {rest.footer}
      </>
    )
  }
  return (
    <IndexBody<T>
      {...rest}
      columns={[]}
      rowKey={NO_KEY}
      rows={rows}
      state={state}
      view="cards"
      card={NO_CARD}
    />
  )
}
