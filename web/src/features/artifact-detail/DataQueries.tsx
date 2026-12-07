import { CollapsibleList, pluralize, Timestamp } from '../../patterns'
import type { DataFetch, DataQuery } from './api'
import { VersionLock, VersionLockBadge, type SaveVersionLock } from './VersionLock'

export interface DataQueriesProps {
  mode: string
  queries: DataQuery[]
  fetches?: DataFetch[]
  saveLock?: SaveVersionLock
}

const rowsText = (query: DataQuery) => (query.row_count == null ? null : `${query.row_count} rows`)

const pagingText = (item: DataFetch) => {
  const paging = item.paging ?? null
  if (!paging) return 'one call'
  const kind = 'cursor_arg' in paging ? 'cursor paging' : 'page paging'
  return `${kind}, up to ${pluralize(item.max_pages, 'page')}`
}

const columnText = (column: Record<string, unknown>) => {
  const required = column.required ? ' (required)' : ''
  return `${String(column.name)} ${String(column.type)} from ${String(column.path)}${required}`
}

function DataFetches({ fetches }: { fetches: DataFetch[] }) {
  return (
    <CollapsibleList
      search={{ text: (item) => item.words, noun: { one: 'fetch', other: 'fetches' } }}
      label="MCP tool fetches"
      items={fetches.map((item) => ({
        id: item.name,
        words: [item.name, item.source, item.tool],
        summary: (
          <span className="tw:flex tw:flex-wrap tw:gap-x-2">
            <span className="tw:font-semibold">{item.name}</span>
            <span>
              {item.source} / {item.tool}
            </span>
            <span className="tw:text-muted-foreground">
              {pluralize(item.columns.length, 'column')}
            </span>
            <span className="tw:text-muted-foreground">{pagingText(item)}</span>
          </span>
        ),
        detail: (
          <ul className="tw:m-0 tw:pl-4 tw:text-xs">
            <li>
              Rows from {item.rows_path}
              {item.key_column ? `, one per key into ${item.key_column}` : ''}
            </li>
            {item.columns.map((column) => (
              <li key={String(column.name)}>{columnText(column)}</li>
            ))}
          </ul>
        ),
      }))}
    />
  )
}

export function DataQueries({ mode, queries, fetches = [], saveLock }: DataQueriesProps) {
  if (mode === 'none')
    return (
      <p className="tw:m-0 tw:text-muted-foreground">
        Turn live data on to see the queries this artifact asks for.
      </p>
    )
  if (queries.length === 0)
    return <p className="tw:m-0 tw:text-muted-foreground">The current version asks for no data.</p>
  return (
    <>
      {fetches.length > 0 && <DataFetches fetches={fetches} />}
      <CollapsibleList
        search={{ text: (item) => item.words, noun: { one: 'query', other: 'queries' } }}
        label="Queries"
        items={queries.map((query) => ({
          id: query.name,
          words: [query.name, query.description ?? ''],
          summary: (
            <span className="tw:flex tw:flex-wrap tw:gap-x-2">
              <span className="tw:font-semibold">{query.name}</span>
              {query.description && (
                <span className="tw:text-muted-foreground">{query.description}</span>
              )}
              <VersionLockBadge query={query} />
              {rowsText(query) && <span>{rowsText(query)}</span>}
              <span className="tw:text-muted-foreground">
                {query.refreshed_at ? <Timestamp value={query.refreshed_at} /> : 'never'}
              </span>
              {query.last_error && (
                <span className="tw:text-destructive">
                  {query.last_error}
                  {query.last_attempt_at && (
                    <>
                      {' '}
                      · tried <Timestamp value={query.last_attempt_at} />
                    </>
                  )}
                </span>
              )}
            </span>
          ),
          detail: query.sql ? (
            <pre className="tw:m-0 tw:overflow-x-auto tw:text-xs tw:whitespace-pre-wrap">
              {query.sql}
            </pre>
          ) : query.certified_query && saveLock ? (
            <VersionLock query={query} save={saveLock} />
          ) : undefined,
        }))}
      />
    </>
  )
}
