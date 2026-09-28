import type { ReactNode } from 'react'
import { IndexBody, type IndexBodyProps } from './IndexBody'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import type { ViewState } from './StateView'

export const ARCHETYPES = ['IndexPage', 'DetailPage', 'FormPage'] as const

export interface QueryLike<T> {
  data?: T
  isPending: boolean
  isError: boolean
  error?: unknown
}

export interface IndexSearch<T> {
  label: string
  placeholder?: string
  value: string
  onChange: (v: string) => void
  matches: (row: T, term: string) => boolean
}

export type PrimaryAction = { label: string } & ({ onClick: () => void } | { href: string })

export interface IndexPageProps<T> {
  header: PageHeaderProps
  intro?: ReactNode
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  primaryAction?: PrimaryAction
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
  children?: ReactNode // dialogs (ConfirmAction, the page's edit dialog) and toasts
}

function deriveState<T>(query: QueryLike<T[]>, rows: T[], term: string): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  if ((query.data ?? []).length === 0) return 'empty'
  if (term.trim() !== '' && rows.length === 0) return 'nothing_found'
  return 'ready'
}

function PrimaryActionButton({ action }: { action: PrimaryAction }) {
  if ('href' in action) {
    return (
      <a className="btn btn-primary" href={action.href}>
        {action.label}
      </a>
    )
  }
  return (
    <button type="button" className="btn btn-primary" onClick={action.onClick}>
      {action.label}
    </button>
  )
}

/** The index/list archetype: a page header, an optional search-plus-primary-
    action toolbar, and a table body that renders one of the six view states
    or the ready rows — the pilot (`/admin/knowledge-digests`) recomposed. */
export function IndexPage<T>({
  header,
  intro,
  query,
  search,
  primaryAction,
  body,
  children,
}: IndexPageProps<T>) {
  const all = query.data ?? []
  const term = search?.value ?? ''
  const rows = search && term.trim() !== '' ? all.filter((row) => search.matches(row, term)) : all
  const state = deriveState(query, rows, term)

  return (
    <>
      <div className="index-page">
        <PageHeader {...header} />
        {intro}
        {(search || primaryAction) && (
          <div className="index-toolbar">
            {search && (
              <input
                type="search"
                className="index-toolbar__search"
                placeholder={search.placeholder}
                aria-label={search.label}
                autoComplete="off"
                value={search.value}
                onChange={(e) => search.onChange(e.target.value)}
              />
            )}
            {primaryAction && <PrimaryActionButton action={primaryAction} />}
          </div>
        )}
        <IndexBody {...body} rows={rows} state={state} />
      </div>
      {children}
    </>
  )
}
