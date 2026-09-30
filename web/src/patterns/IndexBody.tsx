import { Table } from '@keboola/design'
import { useEffect, type MouseEvent as ReactMouseEvent, type ReactNode } from 'react'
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
  rowActions?: (row: T) => ReactNode
  /** Classes for one record's `<tr>` or card `<article>`, e.g. a revoked
      token's tint. Added to the pattern's own class, never replacing it. */
  rowClassName?: (row: T) => string | undefined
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
  /** Activates a row on a click anywhere in its `<tr>` (or, in cards view,
      its `<article>`) — e.g. opening a `SidePanel` or navigating to a detail
      page. A single callback rather than an `href`: the row's own
      primary-cell link stays the real, focusable, tabbable target for
      keyboard use and for a click that lands on it directly (`Column.cell`
      renders it, e.g. `<a href="…">` or a router `<Link>` — this pattern
      never invents one), so `onRowActivate` only needs to mirror what that
      link already does for a click landing anywhere else in the row. That
      keeps ONE destination per row: a caller who navigates gives the link an
      `href` and calls `navigate()` here; a caller who opens a client-side
      `SidePanel` has no `href` to give a link at all and is equally well
      served. The callback is skipped — never invoked twice — for a click
      that lands on an interactive descendant (the primary link included, so
      its own click/keydown handling is never duplicated), inside
      `rowActions`, or that ended a text-selection drag. Rows without this
      prop behave exactly as before. */
  onRowActivate?: (row: T) => void
}

// Exempts every element a row click must fall through to natively: the
// primary cell link/button a `Column.cell` renders, any other focusable
// control a cell happens to hold, and the whole row-actions cell (which may
// hold non-`button` clickable elements, e.g. a `DropdownMenu` trigger built
// from a `<span>`).
const ROW_ACTIVATE_EXEMPT_SELECTOR = 'a, button, input, select, textarea, [role="button"]'

function isRowActivateExempt(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  return target.closest(`${ROW_ACTIVATE_EXEMPT_SELECTOR}, [data-row-actions]`) !== null
}

// A click that ends a text-selection drag still fires as a click — checking
// the live selection is what tells "the user let go over some other cell
// while selecting text" apart from "the user meant to activate the row".
function endedTextSelection(): boolean {
  const selection = typeof window !== 'undefined' ? window.getSelection?.() : null
  return !!selection && selection.toString().length > 0
}

function rowActivateHandler<T>(row: T, onRowActivate: ((row: T) => void) | undefined) {
  if (!onRowActivate) return undefined
  return (event: ReactMouseEvent<HTMLElement>) => {
    if (isRowActivateExempt(event.target)) return
    if (endedTextSelection()) return
    onRowActivate(row)
  }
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
  rowActions,
  rowClassName,
  pinnedActions,
  tableClassName = 'data-table',
  tableExtraClassName,
  actionsColumn,
  footer,
  view = 'table',
  card,
  onRowActivate,
}: IndexBodyProps<T>) {
  useEffect(() => {
    window.AgnesTableScrollCue?.scan()
  }, [view])
  const colSpan = columns.length + (rowActions ? 1 : 0)
  const messageKey = state === 'ready' ? undefined : MESSAGE_BY_STATE[state]
  const message = messageKey ? messages[messageKey] : undefined
  if (view === 'cards' && card) {
    // `footer` follows the grid exactly as it follows the table: after the
    // state message or the rows, in every state.
    return (
      <>
        {state !== 'ready' ? (
          message !== undefined && <StateView state={state} message={message} />
        ) : (
          <div className="index-cards">
            {(rows ?? []).map((row) => (
              <article
                className={[
                  'index-card',
                  onRowActivate && 'index-card--activatable',
                  rowClassName?.(row),
                ]
                  .filter(Boolean)
                  .join(' ')}
                key={rowKey(row)}
                onClick={rowActivateHandler(row, onRowActivate)}
              >
                <div className="index-card__body">{card(row)}</div>
                {rowActions && (
                  <div className="index-card__actions" data-row-actions>
                    {rowActions(row)}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
        {footer}
      </>
    )
  }
  const cols = [...columns.map((c) => c.col), ...(rowActions ? [actionsColumn?.col] : [])]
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
          <tr>
            {columns.map((col) => (
              <th key={col.id} className={col.headClassName} title={col.headTitle}>
                {col.header}
              </th>
            ))}
            {rowActions && <th className={actionsColumn?.headClassName ?? 'num'}>Actions</th>}
          </tr>
        </thead>
        <Table.Body>
          {state !== 'ready' && message !== undefined && (
            <StateView state={state} message={message} asRow={{ colSpan }} />
          )}
          {state === 'ready' &&
            (rows ?? []).map((row) => (
              <Table.Row
                key={rowKey(row)}
                // `|| undefined`, not a bare join: an empty string still
                // renders a stray `class=""` React does not otherwise emit,
                // and a plain row (no `onRowActivate`, no `rowClassName`)
                // must render exactly as it did before this prop existed.
                className={
                  [onRowActivate && 'index-row--activatable', rowClassName?.(row)]
                    .filter(Boolean)
                    .join(' ') || undefined
                }
                onClick={rowActivateHandler(row, onRowActivate)}
              >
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
            ))}
        </Table.Body>
      </table>
      {footer}
    </div>
  )
}
