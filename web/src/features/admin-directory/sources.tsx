import { Badge } from '@keboola/design'
import { AppLink, ResourceName, StatusMark, Timestamp, type Column } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { DirectorySource } from './api'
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
    updated: row.last_run_at,
    never: row.last_run_at === null,
    problem,
  }
}

export function directorySourceRows(
  sources: readonly DirectorySource[],
  sync: DirectorySyncStatus | null | undefined,
  corrections = true,
): SourceRow[] {
  const admin = sources.filter((source) => source.kind === 'admin').map(adminRow)
  const imports = sources
    .filter((source) => source.kind !== 'admin' && source.kind !== 'sync')
    .sort(
      (a, b) =>
        (a.rank ?? Infinity) - (b.rank ?? Infinity) || b.imported_at.localeCompare(a.imported_at),
    )
    .map(importRow)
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
  'Per field, an admin edit wins, then the first source in this order that speaks for the field; sync only fills what is still empty'

export const sourcesMeta = (peopleOn: boolean) =>
  peopleOn ? `${SOURCES_META}; a Job Description is always the person’s own.` : `${SOURCES_META}.`

export function sourceColumns(unmatchedHref?: string): Column<SourceRow>[] {
  return [
    {
      id: 'precedence',
      header: 'Order',
      cell: (row) => (row.precedence === null ? '—' : String(row.precedence)),
      col: { width: '120px' },
    },
    {
      id: 'source',
      header: 'Source',
      cell: (row) => (
        <ResourceName
          title={row.name}
          meta={
            row.renamedFrom ? (
              <>
                {row.what}. Renamed from <code>{row.renamedFrom}</code> when{' '}
                <code>{row.renamedFrom}</code> became reserved.
              </>
            ) : (
              row.what
            )
          }
        />
      ),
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
    },
  ]
}
