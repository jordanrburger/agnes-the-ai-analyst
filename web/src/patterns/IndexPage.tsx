import { Button, SearchInput } from '@keboola/design'
import type { ReactNode } from 'react'
import { IndexBody, type IndexBodyProps } from './IndexBody'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import type { ViewState } from './StateView'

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

interface IndexPageBase {
  header: PageHeaderProps
  /** The section's tab strip (`SectionTabs`), fed by `sectionTabsFor(bootstrap,
      path)` — rendered directly after the header, exactly as `_admin_tabs.html`
      sits under the Jinja twin's hero. Omitted (not merely empty) on a page
      below its section's lenses, e.g. a detail page. */
  tabs?: ReactNode
  intro?: ReactNode
  /** A page-level strip above the list(s) — e.g. a `Note` warning. */
  notice?: ReactNode
  children?: ReactNode // dialogs (ConfirmAction, the page's edit dialog) and toasts
}

export interface IndexPageSingle<T> {
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  primaryAction?: PrimaryAction
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
  sections?: never
}

export interface IndexPageSections {
  /** One or more `<IndexSection>`s — elements, not an array of props, so each
      section keeps its own row type. */
  sections: ReactNode
  query?: never
  search?: never
  primaryAction?: never
  body?: never
}

export type IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)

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
      <Button asChild variant="primary">
        <a href={action.href}>{action.label}</a>
      </Button>
    )
  }
  return (
    <Button type="button" variant="primary" onClick={action.onClick}>
      {action.label}
    </Button>
  )
}

/** The index/list archetype. Single-list mode (the pilot,
    `/admin/knowledge-digests`) is a header, an optional search-plus-primary-
    action toolbar and one table body that renders one of the six view states
    or the ready rows. Sections mode stacks titled `IndexSection`s under one
    header, for pages that inventory more than one kind of thing. */
export function IndexPage<T>(props: IndexPageProps<T>) {
  const { header, tabs, intro, notice, children } = props
  return (
    <>
      <div className="index-page">
        <PageHeader {...header} />
        {tabs}
        {intro}
        {notice}
        {/* The key, not its value: `sections={undefined}` (a page whose
            sections are still loading) is sections mode, not a single list
            with no query. */}
        {'sections' in props ? props.sections : <SingleList {...(props as IndexPageSingle<T>)} />}
      </div>
      {children}
    </>
  )
}

function SingleList<T>({ query, search, primaryAction, body }: IndexPageSingle<T>) {
  const all = query.data ?? []
  const term = search?.value ?? ''
  const rows = search && term.trim() !== '' ? all.filter((row) => search.matches(row, term)) : all
  const state = deriveState(query, rows, term)
  return (
    <>
      {(search || primaryAction) && (
        <div className="index-toolbar">
          {search && (
            <SearchInput
              type="search"
              className="index-toolbar__search"
              placeholder={search.placeholder}
              aria-label={search.label}
              autoComplete="off"
              value={search.value}
              disableDebounce
              allowClear
              onValueChange={search.onChange}
            />
          )}
          {primaryAction && <PrimaryActionButton action={primaryAction} />}
        </div>
      )}
      <IndexBody {...body} rows={rows} state={state} />
    </>
  )
}
