import { Button, Checkbox, Select, Table } from '@keboola/design'
import {
  Fragment,
  useEffect,
  useContext,
  useRef,
  useState,
  type HTMLAttributes,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react'
import {
  GroupHeadRow,
  GroupToggle,
  type GroupHeadingLevel,
  type GroupHeadProps,
} from './groupToggle'
import { IndexLayoutContext } from './indexLayout'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { SkeletonCards, SkeletonRows } from './PageSkeleton'
import { StateView, type ViewState } from './StateView'
import { toast } from './toast'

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
  cell: (row: T, shown: ReadonlySet<string>) => ReactNode
  className?: string
  /** Class on the `<th>` — a responsive rule that hides a column by class
      has to reach its header as well as its cells. */
  headClassName?: string
  headTitle?: string
  /** A `<col>` for this column. Any column carrying one renders the
      `<colgroup>`, which `table-layout: fixed` needs to bind widths. */
  col?: { className?: string; width?: string }
  compact?: 'hide'
  hideBelow?: number
}

const FLEXIBLE_COLUMN_MIN = 240
const SELECT_COLUMN_WIDTH = 40

const pixels = (width: string | undefined): number =>
  width?.endsWith('px') ? Number.parseFloat(width) : 0

function fitToWidth<T>(columns: Column<T>[], width: number, reserved: number): Column<T>[] {
  if (width <= 0) return columns
  let fixed = columns.reduce((sum, col) => sum + pixels(col.col?.width), reserved)
  const dropped = new Set<string>()
  for (const col of [...columns].reverse()) {
    if (fixed + FLEXIBLE_COLUMN_MIN <= width) break
    const own = pixels(col.col?.width)
    if (col.compact !== 'hide' || own === 0) continue
    fixed -= own
    dropped.add(col.id)
  }
  return columns.filter((col) => !dropped.has(col.id))
}

export interface QuietRowActions<T> {
  /** Icon buttons ahead of the menu. `view` says whether the row is a table
      row or a card, for an action that only reads well in one of them. */
  quick?: (row: T, view: IndexView) => ReactNode
  menu?: (row: T) => OverflowMenuItem[]
  label?: (row: T) => string
  flush?: boolean
}

export type RowActionsProp<T> = ((row: T) => ReactNode) | QuietRowActions<T>

export function QuietActions<T>({
  spec,
  row,
  view,
}: {
  spec: QuietRowActions<T>
  row: T
  view: IndexView
}) {
  return (
    <span
      className={
        spec.flush ? 'index-quiet-actions index-quiet-actions--flush' : 'index-quiet-actions'
      }
    >
      {spec.quick?.(row, view)}
      <OverflowMenu
        variant="invisible"
        label={spec.label?.(row) ?? 'Actions'}
        items={spec.menu?.(row) ?? []}
      />
    </span>
  )
}

/** The trailing Actions column's own hooks, for the same reasons. */
export type ActionsColumn = Pick<Column<unknown>, 'className' | 'headClassName' | 'col'>

export type IndexView = 'table' | 'cards'

export interface RowSelection<T> {
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
  label: (row: T) => string
  selectable?: (row: T) => boolean
  headLabel?: string
  /** `'slot'` leaves the card's checkbox to `card(row, { select })`, e.g. over a
      preview; the default draws it at the top of the card. */
  cardSelect?: 'top' | 'slot'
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
  onRetry?: () => void
  rowActions?: RowActionsProp<T>
  /** Classes for one record's `<tr>` or card `<article>`, e.g. a revoked
      token's tint. Added to the pattern's own class, never replacing it. */
  rowClassName?: (row: T) => string | undefined
  selectedKey?: string | null
  pinnedActions?: boolean
  tableClassName?: 'data-table' | 'ds-table'
  /** Page classes added to the table's, e.g. `adp-table`. */
  tableExtraClassName?: string
  /** The shared list typography: every cell 14px (20px line), the name cell's
      title semibold and its second line muted, `.index-cell-muted` for a
      quiet value. Library and Artifacts use it; other lists keep the legacy
      12px cell text until they move. */
  sharedCells?: boolean
  actionsColumn?: ActionsColumn
  /** Rendered inside `.data-table-wrap`, after the table. */
  footer?: ReactNode
  keepFooter?: boolean
  /** `'cards'` renders each row as `card(row)` in a fluid grid instead of the
      table. Function-form `rowActions` render in the card's footer. Quiet
      `rowActions` go to a card that declares its second parameter, as
      `card(row, { actions })`, to place beside its title; a card that does
      not declare it gets the footer. */
  view?: IndexView
  card?: (row: T, context: CardContext) => ReactNode
  cardsClassName?: string
  onRowActivate?: (row: T) => void
  onRowModifiedActivate?: (row: T, event: ReactMouseEvent<HTMLElement>) => void
  groups?: IndexGroup<T>[]
  groupHeadingLevel?: GroupHeadingLevel
  selection?: RowSelection<T>
  groupHead?: GroupHeadProps
  nested?: (row: T) => NestedRows<T> | undefined
  rowProps?: (row: T) => HTMLAttributes<HTMLElement>
  compact?: boolean
  hideLoneHeader?: boolean
  collapsed?: ReadonlySet<string>
  onCollapsedChange?: (next: ReadonlySet<string>) => void
  results?: never
}

export interface CardContext {
  actions: ReactNode
  select: ReactNode
  anySelected: boolean
}

export interface NestedRows<T> {
  rows: T[]
  after?: ReactNode
}

export interface IndexGroup<T> {
  key: string
  label: ReactNode
  /** Muted text after the label and count, e.g. what the group holds. */
  hint?: ReactNode
  end?: ReactNode
  anchorId?: string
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

function useRowActivation<T>(
  onRowActivate: ((row: T) => void) | undefined,
  onRowModifiedActivate?: (row: T, event: ReactMouseEvent<HTMLElement>) => void,
) {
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
        if (!(event.target instanceof Node) || !event.currentTarget.contains(event.target)) return
        if (isModifiedClick(event)) {
          if (
            event.button === 0 &&
            !isRowActivateExempt(event.target) &&
            !endedTextSelection(origin, event)
          )
            onRowModifiedActivate?.(row, event)
          return
        }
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

function RetryButton({ onRetry }: { onRetry: () => void }) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={onRetry}>
      Try again
    </Button>
  )
}

export function stateAction(
  state: ViewState | 'ready',
  emptyAction: ReactNode,
  onClear: (() => void) | undefined,
  onRetry?: () => void,
): ReactNode {
  if (state === 'empty') return emptyAction
  if (state === 'nothing_found' && onClear) return <ClearSearchButton onClear={onClear} />
  if (state === 'failed' && onRetry) return <RetryButton onRetry={onRetry} />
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
  columns: allColumns,
  rows,
  rowKey,
  state,
  messages,
  emptyAction,
  onClear,
  onRetry,
  rowActions,
  rowClassName,
  selectedKey,
  pinnedActions,
  tableClassName = 'data-table',
  tableExtraClassName,
  sharedCells,
  actionsColumn,
  footer,
  view = 'table',
  card,
  cardsClassName,
  onRowActivate,
  onRowModifiedActivate,
  groups,
  groupHeadingLevel,
  selection,
  groupHead,
  nested,
  rowProps,
  compact: compactProp,
  hideLoneHeader = false,
  collapsed: controlledCollapsed,
  onCollapsedChange,
}: IndexBodyProps<T>) {
  const layout = useContext(IndexLayoutContext)
  const compact = compactProp ?? layout.compact
  const columns = fitToWidth(
    allColumns.filter(
      (col) =>
        !(compact && col.compact === 'hide') &&
        !(col.hideBelow !== undefined && layout.width > 0 && layout.width < col.hideBelow),
    ),
    layout.width,
    (selection ? SELECT_COLUMN_WIDTH : 0) + (rowActions ? pixels(actionsColumn?.col?.width) : 0),
  )
  const shown = new Set(columns.map((col) => col.id))
  const quietActions = rowActions && typeof rowActions !== 'function' ? rowActions : undefined
  const renderActions = (row: T): ReactNode =>
    typeof rowActions === 'function' ? (
      rowActions(row)
    ) : quietActions ? (
      <QuietActions
        spec={quietActions}
        row={row}
        view={view === 'cards' && card ? 'cards' : 'table'}
      />
    ) : null
  const rowActivation = useRowActivation(onRowActivate, onRowModifiedActivate)
  const [ownCollapsed, setOwnCollapsed] = useState<ReadonlySet<string>>(new Set())
  const collapsed = controlledCollapsed ?? ownCollapsed
  const toggleGroup = (key: string) => {
    const next = new Set(collapsed)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    if (controlledCollapsed === undefined) setOwnCollapsed(next)
    onCollapsedChange?.(next)
  }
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
  const action = stateAction(state, emptyAction, onClear, onRetry)
  const cardOwnsActions = quietActions !== undefined && card !== undefined && card.length > 1
  const cardBox = (row: T) =>
    selection && (selection.selectable?.(row) ?? true) ? (
      <span className="index-select__box" data-row-actions>
        <Checkbox
          checked={selection.selected.has(rowKey(row))}
          aria-label={selection.label(row)}
          onCheckedChange={() => toggleRow(rowKey(row))}
        />
      </span>
    ) : null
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
      {...rowProps?.(row)}
      {...rowActivation(row)}
    >
      {selection?.cardSelect !== 'slot' && cardBox(row)}
      <div className="index-card__body">
        {card?.(row, {
          actions: cardOwnsActions ? renderActions(row) : null,
          select: selection?.cardSelect === 'slot' ? cardBox(row) : null,
          anySelected: (selection?.selected.size ?? 0) > 0,
        })}
      </div>
      {rowActions && !cardOwnsActions && (
        <div className="index-card__actions" data-row-actions>
          {renderActions(row)}
        </div>
      )}
    </article>
  )
  const renderRow = (row: T, keyPrefix = '', isNested = false): ReactNode => {
    if (!nested || isNested) return renderOneRow(row, keyPrefix, isNested)
    const inner = nested(row)
    return (
      <Fragment key={keyPrefix + rowKey(row)}>
        {renderOneRow(row, keyPrefix, isNested)}
        {inner?.rows.map((child) => renderRow(child, `${keyPrefix}${rowKey(row)}>`, true))}
        {inner?.after !== undefined && (
          <tr className="index-row--nested index-row--nested-after">
            <td colSpan={colSpan}>{inner.after}</td>
          </tr>
        )}
      </Fragment>
    )
  }
  const renderOneRow = (row: T, keyPrefix: string, isNested: boolean) => (
    <Table.Row
      key={keyPrefix + rowKey(row)}
      className={
        [
          isNested && 'index-row--nested',
          onRowActivate && 'index-row--activatable',
          selectedKey === rowKey(row) && 'is-selected',
          selection?.selected.has(rowKey(row)) && 'is-checked',
          rowClassName?.(row),
        ]
          .filter(Boolean)
          .join(' ') || undefined
      }
      {...rowProps?.(row)}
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
          {col.cell(row, shown)}
        </Table.Cell>
      ))}
      {rowActions && (
        <Table.Cell
          className={actionsColumn?.className ?? (quietActions ? 'index-actions-cell' : 'num')}
          data-row-actions
        >
          {renderActions(row)}
        </Table.Cell>
      )}
    </Table.Row>
  )
  const cardsClass = [
    'index-cards',
    selection && selection.selected.size > 0 && 'index-cards--selecting',
    cardsClassName,
  ]
    .filter(Boolean)
    .join(' ')
  if (view === 'cards' && card) {
    // `footer` follows the grid exactly as it follows the table: after the
    // state message or the rows, in every state.
    return (
      <>
        {groupHead && (
          <div className="fbar-cardsec__head">
            <GroupToggle {...groupHead} />
          </div>
        )}
        {state === 'loading' ? (
          <SkeletonCards label={message} />
        ) : state !== 'ready' ? (
          message !== undefined && <StateView state={state} message={message} action={action} />
        ) : groups ? (
          groups.map((group) => {
            const open = !collapsed.has(group.key)
            return (
              <section
                id={group.anchorId}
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
                    hint={group.hint}
                    end={group.end}
                    level={groupHeadingLevel}
                  />
                </div>
                {open && (
                  <div className={cardsClass}>
                    {group.rows.map((row) => renderCard(row, `${group.key}:`))}
                  </div>
                )}
              </section>
            )
          })
        ) : (
          <div className={cardsClass}>{(rows ?? []).map((row) => renderCard(row))}</div>
        )}
        {footer && <div className="index-cards__footer">{footer}</div>}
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
    sharedCells && 'index-cells',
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
          <tr hidden={(hideLoneHeader && columns.length === 1 && !selection) || undefined}>
            {selection && (
              <th className="index-select">
                {selectableKeys.length > 0 && (
                  <span className="index-select__box">
                    <Checkbox
                      checked={headChecked}
                      aria-label={selection.headLabel ?? 'Select all shown'}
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
            {quietActions ? (
              <th className={actionsColumn?.headClassName ?? 'index-actions-cell'}>
                <span className="tw:sr-only">Actions</span>
              </th>
            ) : (
              rowActions && <th className={actionsColumn?.headClassName ?? 'num'}>Actions</th>
            )}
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
                <tr id={group.anchorId} className="fbar-grouprow">
                  <td colSpan={colSpan}>
                    <GroupToggle
                      label={group.label}
                      count={group.rows.length}
                      countLabel={group.countLabel}
                      open={open}
                      onToggle={() => toggleGroup(group.key)}
                      hint={group.hint}
                      end={group.end}
                      level={groupHeadingLevel}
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
  'messages' | 'emptyAction' | 'onClear' | 'onRetry' | 'footer'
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

export interface SelectColumnOptions<T, V extends string> {
  id: string
  header: ReactNode
  options: readonly { value: V; label: string }[]
  value: (row: T) => V
  label: (row: T) => string
  onSave: (row: T, value: V) => Promise<unknown>
  failed: (row: T, error: unknown) => string
  readOnly?: (row: T) => ReactNode | null
  col?: Column<T>['col']
  compact?: Column<T>['compact']
}

export function selectColumn<T, V extends string>(options: SelectColumnOptions<T, V>): Column<T> {
  return {
    id: options.id,
    header: options.header,
    col: options.col,
    compact: options.compact,
    cell: (row) => {
      const fixed = options.readOnly?.(row)
      if (fixed !== undefined && fixed !== null) return fixed
      return (
        <SelectCell
          value={options.value(row)}
          items={options.options}
          label={options.label(row)}
          onSave={(next) => options.onSave(row, next)}
          failed={(error) => options.failed(row, error)}
        />
      )
    },
  }
}

function SelectCell<V extends string>({
  value,
  items,
  label,
  onSave,
  failed,
}: {
  value: V
  items: readonly { value: V; label: string }[]
  label: string
  onSave: (next: V) => Promise<unknown>
  failed: (error: unknown) => string
}) {
  const [pending, setPending] = useState<V | null>(null)
  const shown = pending ?? value
  return (
    <Select
      aria-label={label}
      items={[...items]}
      value={shown}
      disabled={pending !== null}
      onValueChange={(next) => {
        if (!next || next === shown) return
        const chosen = next as V
        setPending(chosen)
        onSave(chosen)
          .catch((error: unknown) => toast.error(failed(error)))
          .finally(() => setPending(null))
      }}
    />
  )
}
