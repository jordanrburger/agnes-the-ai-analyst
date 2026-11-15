import { Badge, Button } from '@keboola/design'
import { ChevronDown, ChevronUp } from '@keboola/design/icons'
import { AppLink, ResourceName, StatusMark, Timestamp, type Column } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { DirectorySource } from './api'
import { StackedName } from './StackedName'
import {
  PERSONIO,
  SCIM,
  hrSourceHref,
  intervalOf,
  isHrKind,
  lastErrorText,
  type HrKind,
  type HrSourceConfig,
} from './hrSources'
import { intervalText } from './SyncTab'
import { settingsHref, type DirectorySyncProvider, type DirectorySyncStatus } from './syncModel'

export interface SourceRow {
  key: string
  precedence: number | null
  name: string
  what: string
  knows: string
  updated: string | null
  never?: boolean
  problem?: { tone: 'needs-you' | 'failed'; reason: string; href: string; cta: string }
  connect?: string
  unmatched?: number
  removable?: boolean
  people?: number
  renamedFrom?: string
  stale?: boolean
  history?: boolean
  hr?: HrKind
  movable?: { position: number; up: boolean; down: boolean }
}

function adminRow(source: DirectorySource): Omit<SourceRow, 'precedence'> {
  return {
    key: source.source,
    name: 'Admin edits',
    what: 'name, manager, unit or title set by hand',
    knows: pluralize(source.row_count, 'person', 'people'),
    updated: source.imported_at,
  }
}

function importRow(source: DirectorySource): Omit<SourceRow, 'precedence'> {
  return {
    key: source.source,
    name: source.source,
    what: 'an HR export, imported from a file or the CLI',
    knows: pluralize(source.row_count, 'person', 'people'),
    updated: source.imported_at,
    unmatched: source.unmatched_count,
    removable: true,
    people: source.row_count,
    renamedFrom: source.renamed_from ?? undefined,
    stale: source.stale,
    history: true,
  }
}

function hrWhat(kind: HrKind, config: HrSourceConfig | undefined): string {
  if (kind === SCIM) return 'a SCIM source, pushed by your identity provider'
  if (kind === PERSONIO)
    return config?.delivery === 'daily'
      ? 'a Personio HR source, read once a day'
      : 'a Personio HR source, followed by webhooks plus a daily check'
  const every = config ? intervalOf(config) : null
  return `a Workday HR source${every ? `, read ${intervalText(every).toLowerCase()}` : ''}`
}

function hrRow(
  source: DirectorySource,
  kind: HrKind,
  config: HrSourceConfig | undefined,
): Omit<SourceRow, 'precedence'> {
  const said = config ? lastErrorText(config) : null
  const last = config
    ? kind === SCIM
      ? (config.last_event_at ?? config.last_sweep_at)
      : config.last_sweep_at
    : null
  return {
    key: source.source,
    name: source.source,
    what: hrWhat(kind, config),
    knows: pluralize(source.row_count, 'person', 'people'),
    updated: last ?? null,
    never: config ? !last && kind !== SCIM : false,
    problem: said
      ? {
          tone: 'failed',
          reason: said.length > 120 ? `${said.slice(0, 117)}…` : said,
          href: hrSourceHref(source.source),
          cta: 'Open',
        }
      : undefined,
    unmatched: source.unmatched_count,
    removable: true,
    people: source.row_count,
    hr: kind,
  }
}

function syncRow(row: DirectorySyncProvider): Omit<SourceRow, 'precedence'> {
  const href = settingsHref(row.provider)
  const base = {
    key: row.source,
    name: `${row.label} sync`,
    what: `name, manager, title and unit from ${row.label}, next to the groups it already reads`,
  }
  if (!row.configured) return { ...base, knows: '—', updated: null, connect: href }
  const problem =
    row.scope === 'missing'
      ? {
          tone: 'needs-you' as const,
          reason: `Grant ${row.missing_scope ?? 'the read permission'}`,
          href,
          cta: 'Open settings',
        }
      : row.last_error
        ? {
            tone: 'failed' as const,
            reason: row.hint ?? 'The last read failed.',
            href,
            cta: 'Open settings',
          }
        : undefined
  return {
    ...base,
    knows: pluralize(row.counts.people, 'person', 'people'),
    updated: row.last_run_at ?? null,
    never: !row.last_run_at,
    problem,
  }
}

export function directorySourceRows(
  sources: readonly DirectorySource[],
  sync: DirectorySyncStatus | null | undefined,
  corrections = true,
  hrConfigs: ReadonlyMap<string, HrSourceConfig> = new Map(),
): SourceRow[] {
  const admin = sources.filter((source) => source.kind === 'admin').map(adminRow)
  const imports = sources
    .filter((source) => source.kind !== 'admin' && source.kind !== 'sync')
    .sort(
      (a, b) =>
        (a.rank ?? Infinity) - (b.rank ?? Infinity) || b.imported_at.localeCompare(a.imported_at),
    )
    .map((source, index, all) => ({
      ...(isHrKind(source.kind)
        ? hrRow(source, source.kind, hrConfigs.get(source.source))
        : importRow(source)),
      movable:
        all.length > 1
          ? { position: index + 1, up: index > 0, down: index < all.length - 1 }
          : undefined,
    }))
  const providers = sync?.providers ?? []
  const synced = providers.filter((row) => row.configured).map(syncRow)
  const offered = providers.filter((row) => !row.configured).map(syncRow)
  const adminRows =
    admin.length > 0 || !corrections
      ? admin
      : [
          {
            key: 'admin',
            name: 'Admin edits',
            what: 'name, manager, unit or title set by hand, from a correction report',
            knows: 'Nobody yet',
            updated: null,
          },
        ]
  const importRows =
    imports.length > 0
      ? imports
      : [
          {
            key: 'import',
            name: 'HR export',
            what: 'a CSV or JSON file, imported with Import a file or the CLI',
            knows: 'Not imported yet',
            updated: null,
          },
        ]
  const ranked = [...adminRows, ...importRows, ...synced].map((row, index) => ({
    ...row,
    precedence: index + 1,
  }))
  return [...ranked, ...offered.map((row) => ({ ...row, precedence: null }))]
}

function Updated({ row }: { row: SourceRow }) {
  if (row.connect)
    return (
      <>
        Not connected · <AppLink href={row.connect}>Connect</AppLink>
      </>
    )
  return (
    <>
      {row.updated ? <Timestamp value={row.updated} /> : row.never ? "Hasn't run yet" : null}
      {row.stale && (
        <>
          {' · '}
          <Badge variant="pill" color="amber-inverse">
            Stale
          </Badge>
        </>
      )}
      {row.problem && (
        <>
          {' · '}
          <StatusMark quiet tone={row.problem.tone} /> {row.problem.reason} ·{' '}
          <AppLink href={row.problem.href}>{row.problem.cta}</AppLink>
        </>
      )}
    </>
  )
}

function Knows({ row, unmatchedHref }: { row: SourceRow; unmatchedHref?: string }) {
  if (!row.unmatched) return <>{row.knows}</>
  return (
    <>
      {row.knows} · {pluralize(row.unmatched, 'person', 'people')} without an account
      {unmatchedHref && (
        <>
          {' · '}
          <AppLink href={unmatchedHref}>see them</AppLink>
        </>
      )}
    </>
  )
}

const SOURCES_META =
  'Per field, an admin edit wins, then the first source in this order that speaks for the field'

export const sourcesMeta = (peopleOn: boolean) =>
  peopleOn ? `${SOURCES_META}; a Job Description is always the person’s own.` : `${SOURCES_META}.`

export type MoveSource = (row: SourceRow, position: number) => void

function Order({ row, onMove, busy }: { row: SourceRow; onMove?: MoveSource; busy?: boolean }) {
  const move = row.movable
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {row.precedence === null ? '—' : String(row.precedence)}
      {move && onMove && (
        <>
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label={`Move ${row.name} up`}
            disabled={!move.up || busy}
            disabledReason={move.up ? undefined : 'It is already first'}
            onClick={() => onMove(row, move.position - 1)}
          >
            <ChevronUp aria-hidden size={16} />
          </Button>
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label={`Move ${row.name} down`}
            disabled={!move.down || busy}
            disabledReason={move.down ? undefined : 'It is already last'}
            onClick={() => onMove(row, move.position + 1)}
          >
            <ChevronDown aria-hidden size={16} />
          </Button>
        </>
      )}
    </span>
  )
}

export function sourceColumns(
  unmatchedHref?: string,
  onMove?: MoveSource,
  busy?: boolean,
): Column<SourceRow>[] {
  return [
    {
      id: 'precedence',
      header: 'Order',
      cell: (row) => <Order row={row} onMove={onMove} busy={busy} />,
      col: { width: '120px' },
    },
    {
      id: 'source',
      header: 'Source',
      cell: (row, shown) => {
        const what = row.renamedFrom ? (
          <>
            {row.what}. Renamed from <code>{row.renamedFrom}</code> when{' '}
            <code>{row.renamedFrom}</code> became reserved.
          </>
        ) : (
          row.what
        )
        if (shown.has('updated')) return <ResourceName title={row.name} meta={what} />
        return (
          <StackedName title={row.name}>
            {!shown.has('knows') && (
              <>
                <Knows row={row} unmatchedHref={unmatchedHref} /> ·{' '}
              </>
            )}
            <Updated row={row} />
          </StackedName>
        )
      },
    },
    {
      id: 'knows',
      header: 'Knows',
      cell: (row) => <Knows row={row} unmatchedHref={unmatchedHref} />,
      col: { width: '260px' },
      compact: 'hide',
    },
    {
      id: 'updated',
      header: 'Last update',
      cell: (row) => <Updated row={row} />,
      col: { width: '260px' },
      compact: 'hide',
    },
  ]
}
