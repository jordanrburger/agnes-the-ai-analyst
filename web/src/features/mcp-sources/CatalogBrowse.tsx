import { Badge, Button, Select, SearchInput } from '@keboola/design'
import { Check } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { StateView } from '../../patterns'
import {
  ALL_CATEGORIES,
  SORT_LABELS,
  authLabel,
  categoriesOf,
  visibleCatalog,
  type CatalogSort,
} from './catalog'
import { McpIcon } from './McpIcon'
import type { CatalogEntry } from './types'

export const CUSTOM_MCP_HREF = '/admin/mcp-sources/new'

const GRID = {
  display: 'grid',
  gridTemplateColumns: 'repeat(auto-fill, minmax(15rem, 1fr))',
  gap: 12,
} as const

const CLAMP = {
  display: '-webkit-box',
  WebkitLineClamp: 3,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
  color: 'var(--ds-text-secondary)',
  fontSize: 13,
} as const

const CARD = {
  display: 'flex',
  flexDirection: 'column',
  gap: 8,
  padding: 12,
  border: '1px solid var(--ds-border)',
  borderRadius: 10,
  background: 'var(--ds-surface)',
} as const

const MUTED = { color: 'var(--ds-text-muted)', fontSize: 12 } as const

function CatalogCard({
  entry,
  onConnect,
}: {
  entry: CatalogEntry
  onConnect: (e: CatalogEntry) => void
}) {
  return (
    <li style={CARD}>
      <div className="tw:flex tw:items-center tw:gap-2">
        <McpIcon slug={entry.slug} name={entry.name} size={36} />
        <div className="tw:min-w-0">
          <div style={{ fontWeight: 600 }}>{entry.name}</div>
          <div style={MUTED}>{entry.category}</div>
        </div>
      </div>
      <p style={{ ...CLAMP, margin: 0 }}>{entry.description}</p>
      <div className="tw:mt-auto tw:flex tw:items-center tw:justify-between tw:gap-2">
        <Badge color="gray">{authLabel(entry.auth_type)}</Badge>
        {entry.connected && entry.connected_source_id ? (
          <Button asChild variant="invisible" size="small">
            <a
              href={`/admin/mcp-sources/${encodeURIComponent(entry.connected_source_id)}`}
              aria-label={`${entry.name} is connected, open it`}
            >
              <Check aria-hidden size={14} />
              {entry.connected_enabled === false ? 'Connected (disabled)' : 'Connected'}
            </a>
          </Button>
        ) : (
          <Button
            type="button"
            variant="secondary"
            size="small"
            aria-label={`Connect ${entry.name}`}
            onClick={() => onConnect(entry)}
          >
            Connect
          </Button>
        )}
      </div>
    </li>
  )
}

export interface CatalogBrowseProps {
  entries: CatalogEntry[] | undefined
  isPending: boolean
  error: Error | null
  onConnect: (entry: CatalogEntry) => void
}

export function CatalogBrowse({ entries, isPending, error, onConnect }: CatalogBrowseProps) {
  const [term, setTerm] = useState('')
  const [category, setCategory] = useState(ALL_CATEGORIES)
  const [sort, setSort] = useState<CatalogSort>('name')

  const categories = useMemo(() => categoriesOf(entries ?? []), [entries])
  const shown = useMemo(
    () => visibleCatalog(entries ?? [], term, category, sort),
    [entries, term, category, sort],
  )

  if (error) {
    return <StateView state="failed" message={`Failed to load the catalog: ${error.message}`} />
  }
  if (isPending) {
    return <StateView state="loading" message="Loading the catalog…" />
  }
  const total = entries?.length ?? 0

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <SearchInput
        type="search"
        aria-label="Search the catalog"
        placeholder={`Search ${total} MCP servers…`}
        autoComplete="off"
        value={term}
        disableDebounce
        allowClear
        onValueChange={setTerm}
      />
      <div className="tw:flex tw:items-center tw:gap-2">
        <Select
          aria-label="Category"
          value={category}
          onValueChange={setCategory}
          items={[
            { value: ALL_CATEGORIES, label: 'All categories' },
            ...categories.map((c) => ({ value: c, label: c })),
          ]}
        />
        <Select
          aria-label="Sort"
          value={sort}
          onValueChange={(v) => setSort(v === 'category' ? 'category' : 'name')}
          items={(Object.keys(SORT_LABELS) as CatalogSort[]).map((k) => ({
            value: k,
            label: SORT_LABELS[k],
          }))}
        />
        <span style={{ ...MUTED, whiteSpace: 'nowrap' }} aria-live="polite">
          {shown.length === total ? `${total} servers` : `${shown.length} of ${total} servers`}
        </span>
      </div>
      {shown.length === 0 ? (
        <StateView
          state="nothing_found"
          message={`No servers match "${term}". Try another word, or add one that isn't listed.`}
          action={
            <Button asChild variant="outline" size="small">
              <a href={CUSTOM_MCP_HREF}>Add a custom MCP server</a>
            </Button>
          }
        />
      ) : (
        <ul style={{ ...GRID, listStyle: 'none', margin: 0, padding: 0 }}>
          {shown.map((entry) => (
            <CatalogCard key={entry.slug} entry={entry} onConnect={onConnect} />
          ))}
        </ul>
      )}
    </div>
  )
}
