import { Badge, Button, ButtonInline, Tooltip, TooltipProvider } from '@keboola/design'
import { ArrowRightIcon, ChevronRightIcon, LockIcon } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { currentBrand } from '../../brand'
import {
  AppLink,
  CollapsibleList,
  FitGuide,
  ResourceChip,
  ResourceGroup,
  StatusMark,
  IndexBody,
  KindTile,
  ListSearch,
  LongList,
  matchesAllTerms,
  Note,
  PromptList,
  ReadMore,
  SidePanel,
  type Column,
  type CardContext,
  type ViewState,
  type PageHeaderFact,
  type PageHeaderStatus,
  type StatusTone,
  type DetailSection,
  useNarrow,
  Timestamp,
  formatExact,
  formatTimestamp,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { RequestStateLine } from '../package-access/RequestStateLine'
import { qualityFact, tableQuality, tableQualityMark } from './quality'
import { StateView } from '../../patterns/StateView'
import { formatBytes, formatRows } from '../catalog-common/format'
import { TableDocs } from '../catalog-common/TableDocs'
import { latestSync, queryModes, tableLabel } from './format'
import type { DataPackageDetail, DataPackageDetailTable } from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

function keyGotchas(t: DataPackageDetailTable): string[] {
  return t.gotchas.filter((g) => g.key).map((g) => g.body)
}

function modeBadge(t: DataPackageDetailTable) {
  return (
    <span className="tw:inline-flex tw:items-center tw:rounded tw:border tw:border-border tw:px-1.5 tw:text-xs tw:font-medium tw:text-muted-foreground">
      {t.query_mode || 'local'}
    </span>
  )
}

function gotchaBadge(t: DataPackageDetailTable) {
  const keys = keyGotchas(t)
  if (keys.length === 0) return null
  return (
    <Tooltip
      tooltip={
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {keys.map((body, i) => (
            <li key={i}>{body}</li>
          ))}
        </ul>
      }
      placement="top"
    >
      <span tabIndex={0} className="tw:inline-flex" data-row-activate-ignore>
        <Badge color="amber-inverse">{pluralize(keys.length, 'key gotcha')}</Badge>
      </span>
    </Tooltip>
  )
}

function restrictionMark(t: DataPackageDetailTable) {
  if (t.access?.state !== 'no_access') return null
  return (
    <>
      <LockIcon aria-hidden size={14} className="tw:text-muted-foreground" />
      <StatusMark tone="unavailable" label="No access" />
    </>
  )
}

function AccessNotice({ access }: { access: NonNullable<DataPackageDetailTable['access']> }) {
  return (
    <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:text-sm tw:text-muted-foreground">
      <span>{access.reason}</span>
    </span>
  )
}

function restrictedCount(tables: DataPackageDetailTable[]): number {
  return tables.filter((t) => t.access?.state === 'no_access' || t.access?.state === 'partial')
    .length
}

function tablesMeta(tables: DataPackageDetailTable[]): string | undefined {
  if (tables.length === 0) return undefined
  const restricted = restrictedCount(tables)
  const base = pluralize(tables.length, 'table')
  return restricted > 0 ? `${base} · ${formatNumber(restricted)} restricted for you` : base
}

export function canRequestAccess(table: DataPackageDetailTable): boolean {
  return (
    table.access != null &&
    (table.access_request == null || table.access_request.status === 'declined')
  )
}

function RequestPart({ table }: { table: DataPackageDetailTable }) {
  return table.access_request ? <RequestStateLine request={table.access_request} /> : null
}

function TableName({ table }: { table: DataPackageDetailTable }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <AppLink
          className="tw:min-w-0 tw:font-semibold tw:break-words tw:text-foreground tw:no-underline tw:hover:underline"
          href={`/catalog/t/${encodeURIComponent(table.id)}`}
        >
          {tableLabel(table)}
        </AppLink>
        {modeBadge(table)}
        {gotchaBadge(table)}
        {restrictionMark(table)}
      </span>
      {table.access && <AccessNotice access={table.access} />}
      <RequestPart table={table} />
      {table.description && (
        <span
          className="tw:line-clamp-2 tw:text-sm tw:text-muted-foreground"
          title={table.description}
        >
          {table.description}
        </span>
      )}
    </div>
  )
}

function Updated({ table }: { table: DataPackageDetailTable }) {
  if (!table.last_sync)
    return <span className="tw:whitespace-nowrap tw:text-muted-foreground">Not synced</span>
  return (
    <span className="tw:whitespace-nowrap" data-row-activate-ignore>
      <Timestamp value={table.last_sync} />
    </span>
  )
}

function cardMeta(table: DataPackageDetailTable, quality: string | null): string {
  if (!table.last_sync) return quality ? `Not synced yet · ${quality}` : 'Not synced yet'
  const rows = formatRows(table.rows)
  const parts = [
    rows && `${rows} rows`,
    formatBytes(table.size_bytes),
    `Updated ${formatTimestamp(table.last_sync)}`,
    quality,
  ]
  return parts.filter(Boolean).join(' · ')
}

function OpenDetails({ table, onOpen }: { table: DataPackageDetailTable; onOpen: () => void }) {
  return (
    <ButtonInline color="muted" onClick={onOpen} aria-label={`Details for ${tableLabel(table)}`}>
      <ChevronRightIcon className="tw:size-4" aria-hidden="true" />
    </ButtonInline>
  )
}

const CARDS_QUERY = '(max-width: 767px)'

function PackageTables({
  tables,
  canChat,
  term,
  quality,
  onRequest,
}: {
  tables: DataPackageDetailTable[]
  canChat: boolean
  term: string
  onRequest?: (tableId: string) => void
  quality: {
    label: string
    of: (tableId: string) => string | null
    mark: (tableId: string) => ReactNode
  } | null
}) {
  const narrow = useNarrow(CARDS_QUERY)
  const [openId, setOpenId] = useState<string | null>(null)
  const open = tables.find((t) => t.id === openId) ?? null
  const columns: Column<DataPackageDetailTable>[] = [
    {
      id: 'name',
      header: 'Table',
      cell: (t) => <TableName table={t} />,
    },
    {
      id: 'rows',
      header: 'Rows',
      className: 'num',
      headClassName: 'num',
      cell: (t) => <span className="tw:whitespace-nowrap">{formatRows(t.rows) ?? '—'}</span>,
    },
    {
      id: 'size',
      header: 'Size',
      className: 'num',
      headClassName: 'num',
      cell: (t) => <span className="tw:whitespace-nowrap">{formatBytes(t.size_bytes) ?? '—'}</span>,
    },
    { id: 'updated', header: 'Updated', cell: (t) => <Updated table={t} /> },
    ...(quality
      ? [
          {
            id: 'quality',
            header: quality.label,
            cell: (t: DataPackageDetailTable) => (
              <span className="tw:whitespace-nowrap">{quality.mark(t.id) ?? '—'}</span>
            ),
          },
        ]
      : []),
    {
      id: 'open',
      header: <span className="tw:sr-only">Details</span>,
      cell: (t) => <OpenDetails table={t} onOpen={() => setOpenId(t.id)} />,
    },
  ]
  const bodyProps = (rows: DataPackageDetailTable[], state: ViewState | 'ready') => ({
    columns,
    rows,
    rowKey: (t: DataPackageDetailTable) => t.id,
    state,
    tableClassName: 'ds-table' as const,
    messages: {
      loading: null,
      empty: 'No tables in this package yet. They appear here once an admin adds them.',
      nothingFound: 'No tables match your search.',
    },
    view: narrow ? ('cards' as const) : ('table' as const),
    onRowActivate: (t: DataPackageDetailTable) => setOpenId(t.id),
    card: (t: DataPackageDetailTable, { actions }: CardContext) => (
      <div className="tw:flex tw:flex-col tw:gap-2">
        <div className="tw:flex tw:items-start tw:justify-between tw:gap-2">
          <TableName table={t} />
          {actions}
        </div>
        <div className="tw:flex tw:items-center tw:justify-between tw:gap-2">
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {cardMeta(t, quality?.of(t.id) ?? null)}
          </p>
          <OpenDetails table={t} onOpen={() => setOpenId(t.id)} />
        </div>
      </div>
    ),
  })
  const requestable = onRequest !== undefined && tables.some(canRequestAccess)
  if (tables.length === 0)
    return (
      <StateView
        state="empty"
        message="No tables in this package yet. They appear here once an admin adds them."
      />
    )
  return (
    <TooltipProvider>
      <LongList
        rows={tables}
        term={term}
        noun={{ one: 'table', other: 'tables' }}
        matches={(t, term) => matchesAllTerms([tableLabel(t), t.name, t.description ?? ''], term)}
      >
        {(visible, state) =>
          requestable ? (
            <IndexBody<DataPackageDetailTable>
              {...bodyProps(visible, state)}
              rowActions={{
                label: (t) => `Actions for ${tableLabel(t)}`,
                menu: (t) =>
                  canRequestAccess(t)
                    ? [{ label: 'Request access', onSelect: () => onRequest?.(t.id) }]
                    : [],
              }}
            />
          ) : (
            <IndexBody<DataPackageDetailTable> {...bodyProps(visible, state)} />
          )
        }
      </LongList>
      <SidePanel
        open={open !== null}
        onOpenChange={(next) => !next && setOpenId(null)}
        title={open ? tableLabel(open) : ''}
        subtitle={open?.description ?? undefined}
        lead={<KindTile kind="table" size={40} />}
        footer={
          open && (
            <Button asChild variant="secondary">
              <AppLink href={`/catalog/t/${encodeURIComponent(open.id)}`}>
                Open table page
                <ArrowRightIcon className="tw:size-4" aria-hidden="true" />
              </AppLink>
            </Button>
          )
        }
      >
        {open && <TableDocs table={open} canChat={canChat} />}
      </SidePanel>
    </TooltipProvider>
  )
}

export function WatchOut({ pkg }: { pkg: DataPackageDetail }) {
  const items = pkg.tables.flatMap((t) => keyGotchas(t).map((body) => ({ table: t, body })))
  if (items.length === 0) return null
  return (
    <Note tone="warn" heading="Watch out for">
      <CollapsibleList
        search={{ text: (item) => item.words, noun: { one: 'gotcha', other: 'gotchas' } }}
        label="Key gotchas in this package"
        initialCount={3}
        wrap
        items={items.map(({ table, body }, i) => ({
          id: String(i),
          words: [tableLabel(table), body],
          summary: (
            <>
              <AppLink href={`/catalog/t/${encodeURIComponent(table.id)}`}>
                {tableLabel(table)}
              </AppLink>
              : {body}
            </>
          ),
        }))}
      />
    </Note>
  )
}

export interface ListSearchState {
  term: string
  setTerm: (term: string) => void
}

const TABLES_NOUN = { one: 'table', other: 'tables' }

export function mainSections(
  pkg: DataPackageDetail,
  canChat: boolean,
  search: ListSearchState,
  requestAccess?: (tableId?: string) => void,
): DetailSection[] {
  const sections: DetailSection[] = []

  const hasFit = pkg.when_to_use.length > 0 || pkg.when_not_to_use.length > 0
  if (pkg.long_description || hasFit) {
    sections.push({
      id: 'pkg-about',
      frame: false,
      title: 'About this package',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-6">
          {pkg.long_description && (
            <ReadMore>
              <ProseBlock source={pkg.long_description} />
            </ReadMore>
          )}
          {hasFit && <FitGuide fits={pkg.when_to_use} misfits={pkg.when_not_to_use} />}
        </div>
      ),
    })
  }

  const definitions = pkg.definitions ?? []
  if (definitions.length > 0) {
    const metrics = definitions.filter((d) => d.kind === 'metric')
    const terms = definitions.filter((d) => d.kind === 'term')
    const chip = (d: (typeof definitions)[number], glyph: 'metric' | 'bulb') => (
      <ResourceChip
        key={`${d.kind}:${d.id}`}
        kind="metric"
        glyph={glyph}
        name={d.name}
        title={d.summary}
        href={`/knowledge/definitions?sel=${encodeURIComponent(`def:${d.kind}:${d.id}`)}`}
        neutral
      />
    )
    sections.push({
      id: 'pkg-definitions',
      frame: false,
      title: 'Definitions used here',
      meta: `What ${pkg.name} means by these words when ${currentBrand().full} answers from it`,
      actions: <AppLink href="/knowledge/definitions">All definitions →</AppLink>,
      body: (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {metrics.length > 0 && (
            <ResourceGroup label="Metrics">{metrics.map((d) => chip(d, 'metric'))}</ResourceGroup>
          )}
          {terms.length > 0 && (
            <ResourceGroup label="Glossary terms">
              {terms.map((d) => chip(d, 'bulb'))}
            </ResourceGroup>
          )}
        </div>
      ),
    })
  }

  sections.push({
    id: 'pkg-tables',
    title: 'Tables in this package',
    meta: tablesMeta(pkg.tables),
    actions:
      pkg.tables.length > 10 || (requestAccess && pkg.tables.some(canRequestAccess)) ? (
        <>
          {pkg.tables.length > 10 && (
            <ListSearch
              count={pkg.tables.length}
              noun={TABLES_NOUN}
              value={search.term}
              onChange={search.setTerm}
            />
          )}
          {requestAccess && pkg.tables.some(canRequestAccess) && (
            <Button variant="secondary" size="small" onClick={() => requestAccess()}>
              Request access
            </Button>
          )}
        </>
      ) : undefined,
    body: (
      <PackageTables
        tables={pkg.tables}
        canChat={canChat}
        term={search.term}
        onRequest={requestAccess}
        quality={
          pkg.quality_report && (pkg.quality_report.tables ?? []).length > 0
            ? {
                label: pkg.quality_report.source.name,
                of: (id) => tableQuality(pkg, id),
                mark: (id) => tableQualityMark(pkg, id),
              }
            : null
        }
      />
    ),
  })

  if (pkg.example_questions.length > 0) {
    sections.push({
      id: 'pkg-example-questions',
      frame: false,
      title: 'Example questions you can ask',
      body: <PromptList prompts={pkg.example_questions} canChat={canChat} />,
    })
  }

  return sections
}

export function availabilityState(pkg: DataPackageDetail): {
  label: string
  tone: StatusTone
  text: ReactNode
} {
  if (!pkg.deliverable)
    return {
      label: 'Coming soon',
      tone: 'unavailable',
      text: 'This package cannot be downloaded yet. It becomes available once an admin publishes it.',
    }
  if (pkg.effective_requirement === 'required')
    return {
      label: 'Automatic',
      tone: 'ready',
      text: (
        <>
          Set to Automatic for your groups, so <code>agnes pull</code> always keeps a local copy.
        </>
      ),
    }
  if (pkg.materialized)
    return {
      label: 'Downloaded locally',
      tone: 'ready',
      text: (
        <>
          <code>agnes pull</code> keeps these tables on your laptop.
        </>
      ),
    }
  return {
    label: 'Not downloaded',
    tone: 'draft',
    text: 'You have access to this package. Download it to query the tables locally.',
  }
}

function showsAvailabilityNote(pkg: DataPackageDetail): boolean {
  return !pkg.deliverable || pkg.effective_requirement === 'required'
}

export function AvailabilityNote({ pkg }: { pkg: DataPackageDetail }) {
  if (!showsAvailabilityNote(pkg)) return null
  return <Note tone="neutral">{availabilityState(pkg).text}</Note>
}

export function availabilityStatus(pkg: DataPackageDetail): PageHeaderStatus {
  const availability = availabilityState(pkg)
  return {
    label: availability.label,
    tone: availability.tone,
    hint: showsAvailabilityNote(pkg) ? undefined : availability.text,
  }
}

export function headerFacts(pkg: DataPackageDetail): PageHeaderFact[] {
  const totalSize = formatBytes(pkg.total_size_bytes)
  const lastUpdated = latestSync(pkg.tables)
  const modes = queryModes(pkg.tables)
  const quality = qualityFact(pkg)
  const facts: PageHeaderFact[] = [
    ...(pkg.tables.length > 0 ? [{ label: 'Tables', value: String(pkg.tables.length) }] : []),
    ...(totalSize ? [{ label: 'Size', value: totalSize }] : []),
    ...(lastUpdated
      ? [
          {
            label: 'Updated',
            value: formatTimestamp(lastUpdated),
            hint: formatExact(lastUpdated),
          },
        ]
      : []),
    ...(quality ? [quality] : []),
    ...(pkg.owner_name
      ? [{ label: 'Owner', value: pkg.owner_name, hint: pkg.owner_team ?? undefined }]
      : []),
    ...(pkg.category ? [{ label: 'Category', value: pkg.category }] : []),
    ...(modes.length > 0 ? [{ label: 'Query modes', value: modes.join(' · ') }] : []),
  ]
  if (quality && facts.length === 1) {
    return [{ label: 'Tables', value: formatNumber(pkg.tables.length) }, ...facts]
  }
  return facts
}
