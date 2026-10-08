import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  FactList,
  IndexBody,
  Note,
  type Column,
  type DetailSection,
  type Fact,
  useNarrow,
} from '../../patterns'
import { dateOnly, formatBytes, latestSync, queryModes } from './format'
import type { DataPackageDetail, DataPackageDetailTable } from './types'

function tableFacts(table: DataPackageDetailTable): Fact[] {
  return [
    ...(table.grain ? [{ label: 'Grain', value: table.grain }] : []),
    ...(table.platforms.length > 0
      ? [{ label: 'Platforms', value: table.platforms.join(' · ') }]
      : []),
    ...(table.partition_col
      ? [{ label: 'Partition', value: <code>{table.partition_col}</code> }]
      : []),
    ...(table.history ? [{ label: 'History', value: table.history }] : []),
  ]
}

function TableDocs({ table }: { table: DataPackageDetailTable }) {
  const facts = tableFacts(table)
  const hasDocs = facts.length > 0 || table.gotchas.length > 0 || table.sample_questions.length > 0
  if (!hasDocs) return <p>No extended documentation yet for this table.</p>
  return (
    <>
      {facts.length > 0 && <FactList facts={facts} />}
      {table.sample_questions.length > 0 && (
        <>
          <p>Try one of these</p>
          <ul>
            {table.sample_questions.map((q, i) => (
              <li key={i}>{q}</li>
            ))}
          </ul>
        </>
      )}
      {table.gotchas.map((g, i) => {
        const isKey = g.key === true
        const body = typeof g.body === 'string' ? g.body : ''
        return (
          <Note key={i} tone={isKey ? 'warn' : 'neutral'}>
            {isKey && <b>Key gotcha</b>} {body}
          </Note>
        )
      })}
    </>
  )
}

function syncedText(table: DataPackageDetailTable): string {
  const size = formatBytes(table.size_bytes)
  return `${dateOnly(table.last_sync) || '—'}${size ? ` · ${size}` : ''}`
}

function tableLink(t: DataPackageDetailTable) {
  return <a href={`/catalog/t/${encodeURIComponent(t.id)}`}>{t.name}</a>
}

function modeBadge(t: DataPackageDetailTable) {
  return <Badge color="gray-inverse">{t.query_mode || 'local'}</Badge>
}

function docsDetails(t: DataPackageDetailTable) {
  return (
    <details>
      <summary>Details</summary>
      <TableDocs table={t} />
    </details>
  )
}

const TABLE_COLUMNS: Column<DataPackageDetailTable>[] = [
  { id: 'name', header: 'Table', cell: tableLink },
  { id: 'mode', header: 'Query mode', cell: modeBadge },
  { id: 'description', header: 'Description', cell: (t) => t.description || '' },
  { id: 'synced', header: 'Last sync', cell: syncedText },
  { id: 'docs', header: 'Documentation', cell: docsDetails },
]

/* On a phone the five columns do not fit, and a sideways-scrolling table hid
   most of them: the cut landed inside a squeezed Description column, so the
   page read as complete (TEAG-367). Each table becomes a card instead, with
   every column's content stacked and nothing to scroll. Five columns still
   clip up to ~700px (a small phone in landscape), so the cards hold until
   tablet width. */
const CARDS_QUERY = '(max-width: 767px)'

function TableCard({ table }: { table: DataPackageDetailTable }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:min-w-0 tw:font-semibold tw:break-words">{tableLink(table)}</span>
        {modeBadge(table)}
      </div>
      {table.description && <p className="tw:text-sm">{table.description}</p>}
      <p className="tw:text-xs tw:text-muted-foreground">
        {table.last_sync ? `Last sync ${syncedText(table)}` : 'Not synced yet'}
      </p>
      {docsDetails(table)}
    </div>
  )
}

function PackageTables({ tables }: { tables: DataPackageDetailTable[] }) {
  const narrow = useNarrow(CARDS_QUERY)
  return (
    <IndexBody<DataPackageDetailTable>
      columns={TABLE_COLUMNS}
      rows={tables}
      rowKey={(t) => t.id}
      state={tables.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      messages={{ loading: null, empty: 'No tables in this package yet.' }}
      view={narrow ? 'cards' : 'table'}
      card={(t) => <TableCard table={t} />}
    />
  )
}

export function mainSections(pkg: DataPackageDetail): DetailSection[] {
  const sections: DetailSection[] = []

  if (pkg.when_to_use.length > 0 || pkg.when_not_to_use.length > 0) {
    sections.push({
      id: 'pkg-use-skip',
      title: 'When to reach for it',
      body: (
        <>
          {pkg.when_to_use.length > 0 && (
            <div>
              <h4>Use it when</h4>
              <ul>
                {pkg.when_to_use.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            </div>
          )}
          {pkg.when_not_to_use.length > 0 && (
            <div>
              <h4>Skip it when</h4>
              <ul>
                {pkg.when_not_to_use.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      ),
    })
  }

  sections.push({
    id: 'pkg-tables',
    title: 'Tables in this package',
    body: <PackageTables tables={pkg.tables} />,
  })

  if (pkg.example_questions.length > 0) {
    sections.push({
      id: 'pkg-example-questions',
      title: 'Example questions you can ask',
      body: (
        <ul>
          {pkg.example_questions.map((q, i) => (
            <li key={i}>{q}</li>
          ))}
        </ul>
      ),
    })
  }

  return sections
}

function availabilityState(pkg: DataPackageDetail): {
  label: string
  color: 'gray-inverse' | 'green-inverse' | 'amber-inverse'
  text: ReactNode
} {
  if (!pkg.deliverable)
    return {
      label: 'Coming soon',
      color: 'gray-inverse',
      text: 'This package cannot be downloaded yet. It becomes available once an admin publishes it.',
    }
  if (pkg.effective_requirement === 'required')
    return {
      label: 'Automatic',
      color: 'green-inverse',
      text: (
        <>
          Set to Automatic for your groups, so <code>agnes pull</code> always keeps a local copy.
        </>
      ),
    }
  if (pkg.materialized)
    return {
      label: 'Downloaded locally',
      color: 'green-inverse',
      text: (
        <>
          <code>agnes pull</code> keeps these tables on your laptop.
        </>
      ),
    }
  return {
    label: 'Not downloaded',
    color: 'amber-inverse',
    text: 'You have access to this package. Download it to query the tables locally.',
  }
}

export function asideSections(pkg: DataPackageDetail, isAdmin: boolean): DetailSection[] {
  const sections: DetailSection[] = []

  if (pkg.long_description) {
    sections.push({
      id: 'pkg-about',
      title: 'About this package',
      body: <p>{pkg.long_description}</p>,
    })
  }

  const totalSize = formatBytes(pkg.total_size_bytes)
  const lastUpdated = latestSync(pkg.tables)
  const modes = queryModes(pkg.tables)
  sections.push({
    id: 'pkg-facts',
    title: 'At a glance',
    body: (
      <FactList
        facts={[
          { label: 'Tables', value: String(pkg.tables.length) },
          ...(totalSize ? [{ label: 'Local size', value: totalSize }] : []),
          ...(lastUpdated ? [{ label: 'Last updated', value: lastUpdated }] : []),
          ...(pkg.category ? [{ label: 'Category', value: pkg.category }] : []),
          ...(modes.length > 0 ? [{ label: 'Query modes', value: modes.join(' · ') }] : []),
        ]}
      />
    ),
  })

  if (pkg.owner_name) {
    sections.push({
      id: 'pkg-owner',
      title: 'Owner',
      body: (
        <>
          <p>{pkg.owner_name}</p>
          {pkg.owner_team && <p>{pkg.owner_team}</p>}
        </>
      ),
    })
  }

  const availability = availabilityState(pkg)
  sections.push({
    id: 'pkg-availability',
    title: 'Availability',
    badges: (
      <Badge variant="pill" color={availability.color}>
        {availability.label}
      </Badge>
    ),
    body: <p>{availability.text}</p>,
  })

  if (isAdmin) {
    sections.push({
      id: 'pkg-manage',
      title: 'Manage this package',
      body: <a href={`/admin/data-packages/${encodeURIComponent(pkg.id)}`}>Manage in Admin</a>,
    })
  }

  return sections
}
