import { Badge, Button } from '@keboola/design'
import { ChevronDown, ChevronUp } from '@keboola/design/icons'
import {
  AppLink,
  ResourceName,
  StatusMark,
  Timestamp,
  type Column,
  type IndexGroup,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { DirectorySource } from './api'
import { StackedName } from './StackedName'
import { SCIM, type ScimSourceConfig } from './scimSources'
import { neededPermissions } from './syncParts'
import { settingsHref, type DirectorySyncProvider, type DirectorySyncStatus } from './syncModel'

export interface SourceRow {
  key: string
  kind: 'admin' | 'import' | 'scim' | 'sync' | 'placeholder'
  group: 'sources' | 'providers'
  main?: boolean
  heldEmpty?: string[]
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
  scim?: boolean
  movable?: { up?: Move; down?: Move }
}

export interface Move {
  source: string
  rank: number
}

type PartialRow = Omit<SourceRow, 'precedence' | 'group'>

function adminRow(source: DirectorySource): PartialRow {
  return {
    key: source.source,
    kind: 'admin',
    name: 'Admin edits',
    what: 'name, manager, unit or title set by hand',
    knows: pluralize(source.row_count, 'person', 'people'),
    updated: source.imported_at,
  }
}

function importRow(source: DirectorySource): PartialRow {
  return {
    key: source.source,
    kind: 'import',
    main: source.main || undefined,
    heldEmpty: source.held_empty,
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

function scimRow(source: DirectorySource, config: ScimSourceConfig | undefined): PartialRow {
  const last = config?.last_event_at ?? null
  return {
    key: source.source,
    kind: 'scim',
    main: source.main || undefined,
    heldEmpty: source.held_empty,
    name: source.source,
    what: 'a SCIM source, pushed by your identity provider',
    knows: pluralize(source.row_count, 'person', 'people'),
    updated: last,
    unmatched: source.unmatched_count,
    removable: true,
    people: source.row_count,
    scim: true,
  }
}

function syncRow(row: DirectorySyncProvider, held?: DirectorySource): PartialRow {
  const href = settingsHref(row.provider)
  const base = {
    key: row.source,
    kind: 'sync' as const,
    heldEmpty: held?.held_empty,
    name: `${row.label} sync`,
    what: `name, manager, title and unit from ${row.label}, next to the groups it already reads`,
  }
  if (!row.configured) return { ...base, knows: '—', updated: null, connect: href }
  const needed = neededPermissions(row)
  const problem =
    needed.length > 0
      ? {
          tone: 'needs-you' as const,
          reason: `Grant ${needed.join(' and ')}`,
          href,
          cta: 'Open settings',
        }
      : row.people.state === 'error'
        ? {
            tone: 'failed' as const,
            reason: row.people.summary,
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
  scimConfigs: ReadonlyMap<string, ScimSourceConfig> = new Map(),
): SourceRow[] {
  const admin = sources.filter((source) => source.kind === 'admin').map(adminRow)
  const ranked = sources
    .filter((source) => source.kind !== 'admin' && source.kind !== 'sync')
    .sort(
      (a, b) =>
        Number(b.main) - Number(a.main) ||
        (a.rank ?? Infinity) - (b.rank ?? Infinity) ||
        b.imported_at.localeCompare(a.imported_at),
    )
  const imports = ranked.map((source, index): PartialRow => {
    const row =
      source.kind === SCIM ? scimRow(source, scimConfigs.get(source.source)) : importRow(source)
    if (source.main) return row
    const first = ranked[0]?.main ? 1 : 0
    return {
      ...row,
      movable:
        ranked.length > 1
          ? {
              up: index > first ? { source: source.source, rank: index } : undefined,
              down:
                index < ranked.length - 1 ? { source: source.source, rank: index + 2 } : undefined,
            }
          : undefined,
    }
  })
  const syncSources = new Map(
    sources.filter((source) => source.kind === 'sync').map((source) => [source.source, source]),
  )
  const providers = sync?.providers ?? []
  const configured = providers.filter((row) => row.configured)
  const stored = [...syncSources.values()]
    .sort((a, b) => (a.rank ?? Infinity) - (b.rank ?? Infinity) || (a.source < b.source ? -1 : 1))
    .map((source) => source.source)
  const order = [
    ...stored,
    ...configured.map((row) => row.source).filter((source) => !syncSources.has(source)),
  ]
  const rankOf = (source: string) => order.indexOf(source) + 1
  const synced = configured
    .sort((a, b) => rankOf(a.source) - rankOf(b.source))
    .map((row, index, all): PartialRow => {
      const above = all[index - 1]
      const below = all[index + 1]
      return {
        ...syncRow(row, syncSources.get(row.source)),
        movable:
          all.length > 1
            ? {
                up: above ? { source: row.source, rank: rankOf(above.source) } : undefined,
                down: below
                  ? syncSources.has(below.source)
                    ? { source: row.source, rank: rankOf(below.source) }
                    : { source: below.source, rank: rankOf(row.source) }
                  : undefined,
              }
            : undefined,
      }
    })
  const offered = providers.filter((row) => !row.configured).map((row) => syncRow(row))
  const adminRows: PartialRow[] =
    admin.length > 0 || !corrections
      ? admin
      : [
          {
            key: 'admin',
            kind: 'admin',
            name: 'Admin edits',
            what: 'name, manager, unit or title set by hand, from a correction report',
            knows: 'Nobody yet',
            updated: null,
          },
        ]
  const importRows: PartialRow[] =
    imports.length > 0
      ? imports
      : [
          {
            key: 'import',
            kind: 'placeholder',
            name: 'HR export',
            what: 'a CSV or JSON file, imported with Import a file or the CLI',
            knows: 'Not imported yet',
            updated: null,
          },
        ]
  const numbered: SourceRow[] = [...adminRows, ...importRows, ...synced].map((row, index) => ({
    ...row,
    group: row.kind === 'sync' ? 'providers' : 'sources',
    precedence: index + 1,
  }))
  return [
    ...numbered,
    ...offered.map((row): SourceRow => ({ ...row, group: 'providers', precedence: null })),
  ]
}

const PROVIDERS_LABEL = 'Okta, Google and Microsoft only fill in'

export function sourceGroups(rows: SourceRow[]): IndexGroup<SourceRow>[] {
  const groups: IndexGroup<SourceRow>[] = [
    { key: 'sources', label: 'Sources', rows: rows.filter((row) => row.group === 'sources') },
    {
      key: 'providers',
      label: PROVIDERS_LABEL,
      hint: 'They pair accounts with people and fill fields the sources above leave empty',
      rows: rows.filter((row) => row.group === 'providers'),
    },
  ]
  return groups.filter((group) => group.rows.length > 0)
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

export type MoveSource = (move: Move) => void

function Order({ row, onMove, busy }: { row: SourceRow; onMove?: MoveSource; busy?: boolean }) {
  const move = row.movable
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {row.main ? (
        <Badge variant="pill" color="blue-inverse">
          Main source
        </Badge>
      ) : row.precedence === null ? (
        '—'
      ) : (
        String(row.precedence)
      )}
      {move && onMove && (
        <>
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label={`Move ${row.name} up`}
            disabled={!move.up || busy}
            disabledReason={move.up ? undefined : 'It is already first'}
            onClick={() => move.up && onMove(move.up)}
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
            onClick={() => move.down && onMove(move.down)}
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
      col: { width: '160px' },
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
