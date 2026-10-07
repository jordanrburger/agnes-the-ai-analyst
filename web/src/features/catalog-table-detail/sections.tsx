import { Badge } from '@keboola/design'
import { FactList, IndexBody, type Column, type DetailSection, type Fact } from '../../patterns'
import { dateOnly, formatBytes, formatRows } from './format'
import type { CatalogTableDetail, TableColumn } from './types'

const COLUMN_COLUMNS: Column<TableColumn>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (c) => (
      <>
        <code>{c.name}</code>
        {c.masked && (
          <Badge color="gray-inverse" title="masked by an access policy">
            masked
          </Badge>
        )}
      </>
    ),
  },
  { id: 'type', header: 'Type', cell: (c) => c.type || '—' },
  { id: 'nullable', header: 'Nullable', cell: (c) => (c.nullable ? 'nullable' : 'not null') },
]

function RelatedLinks({ items }: { items: { href: string; label: string; kind: string }[] }) {
  return (
    <ul>
      {items.map((item) => (
        <li key={item.href}>
          <a href={item.href}>
            <span>{item.label}</span> <span>{item.kind}</span>
          </a>
        </li>
      ))}
    </ul>
  )
}

function SampleQuestions({ questions, canChat }: { questions: string[]; canChat: boolean }) {
  return (
    <ul>
      {questions.map((q, i) => (
        <li key={i}>
          {canChat ? (
            <a href={`/chat?q=${encodeURIComponent(q)}`}>
              <span>{q}</span>
              <span aria-hidden="true">Start</span>
            </a>
          ) : (
            <span>
              <span>{q}</span>
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

export function mainSections(table: CatalogTableDetail, canChat: boolean): DetailSection[] {
  const sections: DetailSection[] = []

  if (table.columns.length > 0) {
    sections.push({
      id: 'td-columns',
      title: 'Columns',
      body: (
        <IndexBody<TableColumn>
          columns={COLUMN_COLUMNS}
          rows={table.columns}
          rowKey={(c) => c.name ?? ''}
          state="ready"
          tableClassName="ds-table"
          messages={{ loading: null, empty: null }}
        />
      ),
    })
  }

  if (table.things_to_know) {
    sections.push({
      id: 'td-things-to-know',
      title: 'Good to know',
      body: <p style={{ whiteSpace: 'pre-wrap' }}>{table.things_to_know}</p>,
    })
  }

  if (table.sample_questions.length > 0) {
    sections.push({
      id: 'td-sample-questions',
      title: 'Example questions you can ask',
      body: <SampleQuestions questions={table.sample_questions} canChat={canChat} />,
    })
  }

  return sections
}

function glanceFacts(table: CatalogTableDetail): Fact[] {
  const rows = formatRows(table.rows)
  const size = formatBytes(table.size_bytes)
  const lastSync = dateOnly(table.last_sync)
  return [
    { label: 'Identifier', value: <code>{table.id}</code> },
    { label: 'Query mode', value: table.query_mode },
    ...(rows ? [{ label: 'Rows', value: rows }] : []),
    ...(size ? [{ label: 'Size', value: size }] : []),
    ...(lastSync ? [{ label: 'Last sync', value: lastSync }] : []),
  ]
}

export function asideSections(table: CatalogTableDetail): DetailSection[] {
  const sections: DetailSection[] = [
    { id: 'td-glance', title: 'At a glance', body: <FactList facts={glanceFacts(table)} /> },
  ]

  if (table.parent_packages.length > 0) {
    sections.push({
      id: 'td-belongs-to',
      title: 'Belongs to',
      body: (
        <RelatedLinks
          items={table.parent_packages.map((p) => ({
            href: `/catalog/p/${encodeURIComponent(p.slug)}`,
            label: p.name,
            kind: 'Data package',
          }))}
        />
      ),
    })
  }

  if (table.pairs_well_with.length > 0) {
    sections.push({
      id: 'td-pairs-well-with',
      title: 'Pairs well with',
      body: (
        <RelatedLinks
          items={table.pairs_well_with.map((p) => ({
            href: `/catalog/t/${encodeURIComponent(p.id)}`,
            label: p.name,
            kind: 'Table',
          }))}
        />
      ),
    })
  }

  return sections
}
