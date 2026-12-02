import { Button } from '@keboola/design'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  DisplayMenu,
  IndexSection,
  InfoTip,
  LoadMore,
  SHARING_LABEL,
  StateView,
  Timestamp,
  formatNumber,
  pluralize,
  pluralWord,
  type Column,
  type DisplayChoice,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import {
  INVENTORY_CSV_CAP,
  adminArtifactsApi,
  inventoryCsvHref,
  type InventoryQuery,
  type InventoryRow,
  type WindowDays,
} from './api'
import { OwnerName } from './owner'

export interface InventoryContext {
  api: ApiClient
  window: WindowDays
  q: string
  filters: FacetSelection
  order: string
  onQueryChange: (q: string) => void
  onFiltersChange: (filters: FacetSelection) => void
  onOrderChange: (order: string) => void
}

const SEARCH_MAX_CHARS = 200
export const INVENTORY_TAB = 'inventory'
export const DEFAULT_INVENTORY_ORDER = 'last_activity:desc'

const SHARING_WORDS: Record<InventoryRow['sharing'], string> = {
  private: SHARING_LABEL.private,
  people: 'Named people',
  groups: SHARING_LABEL.groups,
  everyone: SHARING_LABEL.everyone,
  public_link: SHARING_LABEL.public,
}

const KIND_WORDS: Record<InventoryRow['kind'], string> = {
  document: 'Document',
  sheet: 'Sheet',
  space: 'Space',
}

const STATUS_WORDS: Record<string, string> = {
  draft: 'Draft',
  final: 'Final',
  trashed: 'In the bin',
}

const OWNER_WORDS: Record<InventoryRow['owner']['state'], string> = {
  active: 'Active',
  deactivated: 'Deactivated',
  unknown: 'Account not found',
}

const SORTS: readonly { value: string; label: string; asc: string; desc: string }[] = [
  { value: 'last_activity', label: 'Last activity', asc: 'oldest first', desc: 'newest first' },
  { value: 'last_opened', label: 'Last opened', asc: 'oldest first', desc: 'newest first' },
  { value: 'opens', label: 'Opens', asc: 'fewest first', desc: 'most first' },
  { value: 'created', label: 'Created', asc: 'oldest first', desc: 'newest first' },
  { value: 'last_version', label: 'Last version', asc: 'oldest first', desc: 'newest first' },
  { value: 'title', label: 'Title', asc: 'A to Z', desc: 'Z to A' },
  { value: 'owner', label: 'Owner', asc: 'A to Z', desc: 'Z to A' },
  { value: 'sharing', label: 'Sharing', asc: 'private first', desc: 'widest first' },
  { value: 'status', label: 'Status', asc: 'A to Z', desc: 'Z to A' },
]

const ORDERINGS: DisplayChoice[] = SORTS.flatMap((sort) => [
  { value: `${sort.value}:desc`, label: `${sort.label}, ${sort.desc}` },
  { value: `${sort.value}:asc`, label: `${sort.label}, ${sort.asc}` },
])

export function inventoryOrder(raw: unknown): string | undefined {
  return ORDERINGS.some((choice) => choice.value === raw) ? (raw as string) : undefined
}

const INACTIVE_DAYS = ['30', '90', '180', '365'] as const
const AGE_DAYS = ['30', '90'] as const
const DAY_MS = 86_400_000

function sharingFlags(row: InventoryRow): string[] {
  const flags = (['public_link', 'everyone', 'groups', 'people'] as const).filter((key) => row[key])
  return row.sharing === 'private' ? [...flags, 'private'] : flags
}

function olderThan(at: string | null | undefined, days: number, asOf: number): boolean {
  return at == null || Date.parse(at) < asOf - days * DAY_MS
}

function facetList(asOf: number): Facet<InventoryRow>[] {
  return [
    {
      key: 'sharing',
      label: 'Sharing',
      values: sharingFlags,
      multi: true,
      options: ['private', 'people', 'groups', 'everyone', 'public_link'],
      order: ['private', 'people', 'groups', 'everyone', 'public_link'],
      display: (value) => SHARING_WORDS[value as InventoryRow['sharing']] ?? value,
    },
    {
      key: 'guests',
      label: 'Guests',
      values: (row) => [row.guests ? 'with' : 'without'],
      options: ['with', 'without'],
      single: true,
      display: (value) => (value === 'with' ? 'With guests' : 'Without guests'),
    },
    {
      key: 'status',
      label: 'Status',
      values: (row) => [row.status],
      options: ['draft', 'final', 'trashed'],
      order: ['draft', 'final', 'trashed'],
      display: (value) => STATUS_WORDS[value] ?? value,
    },
    {
      key: 'kind',
      label: 'Kind',
      values: (row) => [row.kind],
      options: ['document', 'sheet', 'space'],
      order: ['document', 'sheet', 'space'],
      display: (value) => KIND_WORDS[value as InventoryRow['kind']] ?? value,
    },
    {
      key: 'owner_state',
      label: 'Owner',
      values: (row) => [row.owner.state],
      options: ['active', 'deactivated', 'unknown'],
      order: ['active', 'deactivated', 'unknown'],
      display: (value) => OWNER_WORDS[value as InventoryRow['owner']['state']] ?? value,
    },
    {
      key: 'live_data',
      label: 'Live data',
      values: (row) => [row.live_data ? 'with' : 'without'],
      options: ['with', 'without'],
      single: true,
      display: (value) => (value === 'with' ? 'With live data' : 'Without live data'),
    },
    {
      key: 'opens',
      label: 'Opens',
      values: (row) => (row.opens === 0 ? ['none'] : []),
      options: ['none'],
      single: true,
      display: () => 'No recorded opens in the window',
    },
    {
      key: 'inactive',
      label: 'No activity for',
      values: (row) =>
        INACTIVE_DAYS.filter((days) => olderThan(row.last_activity_at, Number(days), asOf)),
      options: INACTIVE_DAYS,
      order: INACTIVE_DAYS,
      single: true,
      display: (value) => `More than ${value} days`,
    },
    {
      key: 'age',
      label: 'In this instance for',
      values: (row) => AGE_DAYS.filter((days) => olderThan(row.created_at, Number(days), asOf)),
      options: AGE_DAYS,
      order: AGE_DAYS,
      single: true,
      display: (value) => `At least ${value} days`,
    },
  ]
}

function one(selection: FacetSelection, key: string): string | undefined {
  const values = selection[key]
  return values && values.length === 1 ? values[0] : undefined
}

function many(selection: FacetSelection, key: string): string[] | undefined {
  const values = selection[key]
  return values && values.length > 0 ? [...values] : undefined
}

function flag(selection: FacetSelection, key: string): boolean | undefined {
  const value = one(selection, key)
  return value === undefined ? undefined : value === 'with'
}

function days(selection: FacetSelection, key: string): number | undefined {
  const value = one(selection, key)
  return value === undefined ? undefined : Number(value)
}

export function inventoryQuery(ctx: InventoryContext): InventoryQuery {
  const [sort, direction] = (inventoryOrder(ctx.order) ?? DEFAULT_INVENTORY_ORDER).split(':')
  const f = ctx.filters
  return {
    window: ctx.window,
    q: ctx.q || undefined,
    sharing: many(f, 'sharing'),
    guests: flag(f, 'guests'),
    owner_state: many(f, 'owner_state'),
    status: many(f, 'status'),
    kind: many(f, 'kind'),
    live_data: flag(f, 'live_data'),
    max_opens: one(f, 'opens') === 'none' ? 0 : undefined,
    inactive_days: days(f, 'inactive'),
    min_age_days: days(f, 'age'),
    sort,
    direction: direction === 'asc' ? 'asc' : 'desc',
  }
}

function ArtifactCell({ row }: { row: InventoryRow }) {
  return (
    <div className="tw:flex tw:flex-col">
      <span className={row.title_hidden ? 'tw:text-muted-foreground' : undefined} title={row.title}>
        {row.title}
      </span>
      <span className="tw:text-sm tw:text-muted-foreground" title={row.artifact_id}>
        {KIND_WORDS[row.kind]} · {row.artifact_id}
      </span>
    </div>
  )
}

function sharingText(row: InventoryRow): string {
  const word = SHARING_WORDS[row.sharing]
  const extra = [
    row.public_link && !row.public_link_password ? 'no password' : null,
    row.guests ? 'guests' : null,
  ].filter(Boolean)
  return extra.length > 0 ? `${word}, ${extra.join(', ')}` : word
}

function statusText(row: InventoryRow): string {
  if (row.import_state === 'importing') return 'Importing'
  if (row.import_state) return 'Import failed'
  return STATUS_WORDS[row.status] ?? row.status
}

function opensText(row: InventoryRow): string {
  if (row.opens > 0) return formatNumber(row.opens)
  return row.opens_recorded ? '0' : 'Not recorded'
}

const COLUMNS: Column<InventoryRow>[] = [
  { id: 'artifact', header: 'Artifact', cell: (row) => <ArtifactCell row={row} /> },
  {
    id: 'owner',
    header: 'Owner',
    col: { width: '220px' },
    cell: (row) => (
      <OwnerName
        name={row.owner.name}
        email={row.owner.email}
        id={row.owner.user_id}
        note={row.owner.state === 'active' ? undefined : OWNER_WORDS[row.owner.state]}
      />
    ),
  },
  { id: 'sharing', header: 'Sharing', col: { width: '160px' }, cell: sharingText },
  { id: 'status', header: 'Status', col: { width: '110px' }, compact: 'hide', cell: statusText },
  {
    id: 'opens',
    header: 'Opens',
    col: { width: '110px' },
    cell: (row) =>
      row.opens > 0 || row.opens_recorded ? (
        opensText(row)
      ) : (
        <span className="tw:text-muted-foreground">{opensText(row)}</span>
      ),
  },
  {
    id: 'version',
    header: 'Last version',
    col: { width: '150px' },
    compact: 'hide',
    cell: (row) =>
      row.last_version ? (
        <span>
          v{row.last_version.number} · <Timestamp value={row.last_version.at ?? null} />
        </span>
      ) : (
        <span className="tw:text-muted-foreground">None published</span>
      ),
  },
  {
    id: 'activity',
    header: 'Last activity',
    col: { width: '150px' },
    cell: (row) => <Timestamp value={row.last_activity_at ?? null} />,
  },
]

function snapshotChanged(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409
}

export function InventoryPanel({ ctx }: { ctx: InventoryContext }) {
  const queryClient = useQueryClient()
  const query = inventoryQuery(ctx)
  const queryKey = ['admin-artifacts', 'inventory', query]
  const pages = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => adminArtifactsApi(ctx.api).inventory(query, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
  })
  const first = pages.data?.pages[0]
  const rows = useMemo(() => pages.data?.pages.flatMap((page) => page.data) ?? [], [pages.data])
  const asOf = first ? Date.parse(first.as_of) : Date.now()
  const facets = useMemo(() => facetList(asOf), [asOf])
  const narrowed = Object.values(ctx.filters).some((values) => values.length > 0)
  const total = first?.total ?? 0
  const loadMore = () =>
    void pages.fetchNextPage().then((result) => {
      if (snapshotChanged(result.error)) void queryClient.resetQueries({ queryKey })
    })
  const tooMany = total > INVENTORY_CSV_CAP
  const download = tooMany ? (
    <Button
      type="button"
      variant="secondary"
      size="small"
      disabledReason={`Narrow the list to ${formatNumber(INVENTORY_CSV_CAP)} artifacts or fewer to download it.`}
    >
      Download CSV
    </Button>
  ) : (
    <Button asChild variant="secondary" size="small">
      <AppLink href={inventoryCsvHref(query)} download>
        {`Download CSV (${pluralize(total, 'artifact')})`}
      </AppLink>
    </Button>
  )
  const order = inventoryOrder(ctx.order) ?? DEFAULT_INVENTORY_ORDER
  return (
    <SectionCard
      id="artifacts-inventory"
      title="All artifacts"
      titleAs="h3"
      meta={
        first ? (
          <>
            As of <Timestamp value={first.as_of} />, opens in the last {first.window_days} days
          </>
        ) : undefined
      }
      description={first?.definitions.titles}
      actions={first && total > 0 ? download : undefined}
    >
      <IndexSection
        headless
        title="artifact inventory"
        query={{
          data: pages.data ? rows : undefined,
          isPending: pages.isPending,
          isError: pages.isError,
          error: pages.error,
        }}
        search={{
          label: 'Search the artifact inventory',
          placeholder: 'Title, owner, email or artifact id',
          value: ctx.q,
          onChange: ctx.onQueryChange,
          server: true,
          fetchedFor: narrowed ? 'filtered' : '',
          debounce: { maxLength: SEARCH_MAX_CHARS },
        }}
        facets={{
          label: 'Filter artifacts',
          list: facets,
          selection: ctx.filters,
          onChange: ctx.onFiltersChange,
        }}
        toolbarExtra={
          <DisplayMenu
            ordering={{ items: ORDERINGS, value: order, onChange: ctx.onOrderChange }}
            changed={order !== DEFAULT_INVENTORY_ORDER}
            onReset={() => ctx.onOrderChange(DEFAULT_INVENTORY_ORDER)}
          />
        }
        count={
          first
            ? { text: `${formatNumber(rows.length)} of ${pluralize(total, 'artifact')}` }
            : undefined
        }
        empty={
          <StateView state="empty" message="No artifact has been created on this instance yet." />
        }
        nothingFound="No artifact matches this search and these filters."
        body={{
          columns: COLUMNS,
          rowKey: (row) => row.artifact_id,
          tableClassName: 'ds-table',
          messages: {
            loading: 'Loading the artifact inventory…',
            empty: 'No artifact has been created on this instance yet.',
            failed: 'The artifact inventory could not be loaded. Try again in a moment.',
          },
          footer: (
            <LoadMore
              hasMore={pages.hasNextPage}
              busy={pages.isFetchingNextPage}
              onLoad={loadMore}
              shown={{ count: rows.length, noun: pluralWord(rows.length, 'artifact') }}
            />
          ),
        }}
      />
      {first && (
        <p className="tw:text-sm tw:text-muted-foreground">
          {first.opens_recorded_from ? (
            <>
              Opens recorded from <Timestamp value={first.opens_recorded_from} />
            </>
          ) : (
            'No recorded opens are kept yet'
          )}
          {first.open_counts_on
            ? '; open counts are on for this instance.'
            : '; open counts are off for this instance, so only artifacts with readership on record opens.'}
          <InfoTip label="What opens count">{first.definitions.opens}</InfoTip>
        </p>
      )}
    </SectionCard>
  )
}
