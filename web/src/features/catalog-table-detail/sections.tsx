import { Badge } from '@keboola/design'
import {
  CollapsibleList,
  FactList,
  IndexBody,
  ListSearch,
  LongList,
  Note,
  PromptList,
  RelatedList,
  type Column,
  type DetailSection,
  type PageHeaderFact,
  formatExact,
  formatTimestamp,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { shapeFacts } from '../catalog-common/shape'
import { formatBytes, formatRows } from './format'
import type { CatalogTableDetail, TableColumn } from './types'
import { formatNumber } from '../../patterns/numberFormat'
import { matchesAllTerms } from '../../patterns/quickFilter'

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

export function KeyGotchas({ table }: { table: CatalogTableDetail }) {
  const keys = table.gotchas.filter((g) => g.key)
  if (keys.length === 0) return null
  return (
    <Note tone="warn" heading={keys.length === 1 ? 'Key gotcha' : `${keys.length} key gotchas`}>
      {keys.length === 1 ? (
        keys[0]?.body
      ) : (
        <CollapsibleList
          search={{ text: (item) => item.words, noun: { one: 'gotcha', other: 'gotchas' } }}
          label="Key gotchas"
          initialCount={3}
          wrap
          items={keys.map((g, i) => ({ id: String(i), summary: g.body, words: [g.body] }))}
        />
      )}
    </Note>
  )
}

const COLUMNS_NOUN = { one: 'column', other: 'columns' }

export function mainSections(
  table: CatalogTableDetail,
  canChat: boolean,
  search: { term: string; setTerm: (term: string) => void },
): DetailSection[] {
  const sections: DetailSection[] = []
  const shape = shapeFacts(table)
  const otherGotchas = table.gotchas.filter((g) => !g.key)

  if (shape.length > 0) {
    sections.push({
      id: 'td-shape',
      frame: false,
      title: 'Shape of the data',
      body: <FactList facts={shape} layout="grid" />,
    })
  }

  if (table.columns.length > 0) {
    sections.push({
      id: 'td-columns',
      title: 'Columns',
      meta: `${formatNumber(table.columns.length)} columns`,
      actions:
        table.columns.length > 10 ? (
          <ListSearch
            count={table.columns.length}
            noun={COLUMNS_NOUN}
            value={search.term}
            onChange={search.setTerm}
          />
        ) : undefined,
      body: (
        <LongList
          rows={table.columns}
          term={search.term}
          noun={COLUMNS_NOUN}
          matches={(c, term) => matchesAllTerms(c.name ?? '', term)}
        >
          {(visible, state) => (
            <IndexBody<TableColumn>
              columns={COLUMN_COLUMNS}
              rows={visible}
              rowKey={(c) => `${table.columns.indexOf(c)}:${c.name ?? ''}`}
              state={state}
              tableClassName="ds-table"
              messages={{ loading: null, empty: null, nothingFound: 'No columns match.' }}
            />
          )}
        </LongList>
      ),
    })
  } else {
    sections.push({
      id: 'td-columns',
      frame: false,
      title: 'Columns',
      body: (
        <StateView
          state="empty"
          message="No column details yet. They appear once the table has been profiled after a sync."
        />
      ),
    })
  }

  if (table.things_to_know || otherGotchas.length > 0) {
    sections.push({
      id: 'td-things-to-know',
      frame: false,
      title: 'Good to know',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {table.things_to_know && <ProseBlock source={table.things_to_know} />}
          {otherGotchas.length > 0 && (
            <ul>
              {otherGotchas.map((g, i) => (
                <li key={i}>{g.body}</li>
              ))}
            </ul>
          )}
        </div>
      ),
    })
  }

  if (table.sample_questions.length > 0) {
    sections.push({
      id: 'td-sample-questions',
      frame: false,
      title: 'Example questions you can ask',
      body: <PromptList prompts={table.sample_questions} canChat={canChat} />,
    })
  }

  return sections
}

export function headerFacts(table: CatalogTableDetail): PageHeaderFact[] {
  const rows = formatRows(table.rows)
  const size = formatBytes(table.size_bytes)
  const noAccess = table.restriction?.state === 'no_access'
  return [
    ...(noAccess
      ? [{ label: 'Access', value: 'Documentation only', hint: table.restriction?.reason }]
      : []),
    ...(rows ? [{ label: 'Rows', value: rows }] : []),
    ...(size ? [{ label: 'Size', value: size }] : []),
    ...(table.last_sync
      ? [
          {
            label: 'Updated',
            value: formatTimestamp(table.last_sync),
            hint: formatExact(table.last_sync),
          },
        ]
      : []),
    { label: 'Query mode', value: table.query_mode },
  ]
}

export function asideSections(table: CatalogTableDetail): DetailSection[] {
  const sections: DetailSection[] = []

  if (table.parent_packages.length > 0) {
    sections.push({
      id: 'td-belongs-to',
      frame: false,
      title: 'Belongs to',
      body: (
        <RelatedList
          label="Belongs to"
          items={table.parent_packages.map((p) => ({
            href: `/catalog/p/${encodeURIComponent(p.slug)}`,
            label: p.name,
            kind: 'data',
            meta: 'Data package',
          }))}
        />
      ),
    })
  }

  if (table.pairs_well_with.length > 0) {
    sections.push({
      id: 'td-pairs-well-with',
      frame: false,
      title: 'Pairs well with',
      body: (
        <RelatedList
          label="Pairs well with"
          items={table.pairs_well_with.map((p) => ({
            href: `/catalog/t/${encodeURIComponent(p.id)}`,
            label: p.name,
            kind: 'table',
            meta: 'Table',
          }))}
        />
      ),
    })
  }

  const reference = [
    ...(headerFacts(table).length < 2 ? [{ label: 'Query mode', value: table.query_mode }] : []),
    ...(table.id !== (table.display_name || table.name)
      ? [{ label: 'Identifier', value: <code>{table.id}</code> }]
      : []),
  ]
  if (reference.length > 0)
    sections.push({
      id: 'td-reference',
      frame: false,
      title: 'Reference',
      body: <FactList facts={reference} />,
    })
  return sections
}
