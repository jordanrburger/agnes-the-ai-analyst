import { useEffect, type ReactNode } from 'react'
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
  rowActions?: (row: T) => ReactNode
  pinnedActions?: boolean
  tableClassName?: 'data-table' | 'ds-table'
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
  pinnedActions,
  tableClassName = 'data-table',
}: IndexBodyProps<T>) {
  useEffect(() => {
    window.AgnesTableScrollCue?.scan()
  }, [])
  const colSpan = columns.length + (rowActions ? 1 : 0)
  const messageKey = state === 'ready' ? undefined : MESSAGE_BY_STATE[state]
  const message = messageKey ? messages[messageKey] : undefined
  return (
    <div className="data-table-wrap">
      <table className={tableClassName + (pinnedActions ? ' data-table--pinned-actions' : '')}>
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col.id}>{col.header}</th>
            ))}
            {rowActions && <th className="num">Actions</th>}
          </tr>
        </thead>
        <tbody>
          {state !== 'ready' && message !== undefined && (
            <StateView state={state} message={message} asRow={{ colSpan }} />
          )}
          {state === 'ready' &&
            (rows ?? []).map((row) => (
              <tr key={rowKey(row)}>
                {columns.map((col) => (
                  <td key={col.id} className={col.className}>
                    {col.cell(row)}
                  </td>
                ))}
                {rowActions && <td className="num">{rowActions(row)}</td>}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  )
}
