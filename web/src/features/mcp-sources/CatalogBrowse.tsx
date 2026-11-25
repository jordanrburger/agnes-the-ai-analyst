import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, SearchInput, Select } from '@keboola/design'
import { useMemo } from 'react'
import { StateView, StatusMark } from '../../patterns'
import {
  ALL_CATEGORIES,
  SORT_LABELS,
  authLabel,
  categoriesOf,
  visibleCatalog,
  type CatalogSort,
} from './catalog'
import { sourceStatusMark } from './columns'
import { McpIcon } from './McpIcon'
import type { CatalogEntry, MCPSource } from './types'
import { humanError } from '../../api/errorMessages'

export const CUSTOM_MCP_HREF = '/admin/mcp-sources/new?from=admin'

export interface BrowseState {
  term: string
  category: string
  sort: CatalogSort
}

export const INITIAL_BROWSE: BrowseState = { term: '', category: ALL_CATEGORIES, sort: 'name' }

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

function ConnectedLink({ entry, source }: { entry: CatalogEntry; source: MCPSource | undefined }) {
  const status = source ? sourceStatusMark(source) : { tone: 'ready' as const, label: 'Connected' }
  return (
    <Button asChild variant="invisible" size="small">
      <AppLink
        href={`/admin/mcp-sources/${encodeURIComponent(entry.connected_source_id ?? '')}`}
        aria-label={`${entry.name} is ${status.label.toLowerCase()}, open it`}
      >
        <StatusMark {...status} />
      </AppLink>
    </Button>
  )
}

function CatalogCard({
  entry,
  source,
  onConnect,
}: {
  entry: CatalogEntry
  source: MCPSource | undefined
  onConnect: (e: CatalogEntry) => void
}) {
  return (
    <li style={CARD}>
      <div className="tw:flex tw:items-center tw:gap-2">
        <McpIcon slug={entry.slug} hasIcon={entry.has_icon} name={entry.name} size={36} />
        <div className="tw:min-w-0">
          <div className="tw:font-semibold">{entry.name}</div>
          <div style={MUTED}>{entry.category}</div>
        </div>
      </div>
      <p style={{ ...CLAMP, margin: 0 }}>{entry.description}</p>
      <div className="tw:mt-auto tw:flex tw:items-center tw:justify-between tw:gap-2">
        <Badge color="gray-inverse">{authLabel(entry.auth_type)}</Badge>
        {entry.connected && entry.connected_source_id ? (
          <ConnectedLink entry={entry} source={source} />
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
  sources: MCPSource[] | undefined
  isPending: boolean
  error: Error | null
  browse: BrowseState
  onBrowseChange: (next: BrowseState) => void
  onConnect: (entry: CatalogEntry) => void
  onRetry: () => void
}

export function CatalogBrowse({
  entries,
  sources,
  isPending,
  error,
  browse,
  onBrowseChange,
  onConnect,
  onRetry,
}: CatalogBrowseProps) {
  const categories = useMemo(() => categoriesOf(entries ?? []), [entries])
  const shown = useMemo(
    () => visibleCatalog(entries ?? [], browse.term, browse.category, browse.sort),
    [entries, browse],
  )
  const sourceById = useMemo(() => new Map((sources ?? []).map((s) => [s.id, s])), [sources])

  if (error) {
    return (
      <StateView
        state="failed"
        message={`Failed to load the catalog: ${humanError(error)}`}
        action={
          <Button type="button" variant="secondary" size="small" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  }
  if (isPending) {
    return <StateView state="loading" message="Loading the catalog…" />
  }
  const total = entries?.length ?? 0
  if (total === 0) {
    return (
      <StateView
        state="empty"
        message="The catalog has no servers. You can still add one by its URL."
      />
    )
  }
  const set = (patch: Partial<BrowseState>) => onBrowseChange({ ...browse, ...patch })

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <div className="tw:sticky tw:top-0 tw:z-10 tw:flex tw:flex-col tw:gap-3 tw:bg-card tw:pb-2">
        <SearchInput
          type="text"
          aria-label="Search the catalog"
          placeholder={`Search ${total} MCP servers…`}
          autoComplete="off"
          value={browse.term}
          disableDebounce
          allowClear
          onValueChange={(term) => set({ term })}
        />
        <div className="tw:flex tw:items-center tw:gap-2">
          <Select
            aria-label="Category"
            value={browse.category}
            onValueChange={(category) => set({ category })}
            items={[
              { value: ALL_CATEGORIES, label: 'All categories' },
              ...categories.map((c) => ({ value: c, label: c })),
            ]}
          />
          <Select
            aria-label="Sort"
            value={browse.sort}
            onValueChange={(v) => set({ sort: v === 'category' ? 'category' : 'name' })}
            items={(Object.keys(SORT_LABELS) as CatalogSort[]).map((k) => ({
              value: k,
              label: SORT_LABELS[k],
            }))}
          />
          <span style={{ ...MUTED, whiteSpace: 'nowrap' }} aria-live="polite">
            {shown.length === total ? `${total} servers` : `${shown.length} of ${total} servers`}
          </span>
        </div>
      </div>
      {shown.length === 0 ? (
        <StateView
          state="nothing_found"
          message={
            browse.term
              ? `No servers match "${browse.term}". Try another word, or add one that isn't listed.`
              : 'No servers in this category.'
          }
        />
      ) : (
        <ul style={{ ...GRID, listStyle: 'none', margin: 0, padding: 0 }}>
          {shown.map((entry) => (
            <CatalogCard
              key={entry.slug}
              entry={entry}
              source={
                entry.connected_source_id ? sourceById.get(entry.connected_source_id) : undefined
              }
              onConnect={onConnect}
            />
          ))}
        </ul>
      )}
    </div>
  )
}
