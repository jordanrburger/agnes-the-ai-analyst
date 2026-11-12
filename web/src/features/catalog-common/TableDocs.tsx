import { FactList, Note, PromptList, formatAbsolute, type Fact } from '../../patterns'
import { formatBytes, formatRows } from './format'
import { shapeFacts, type TableShape } from './shape'

export interface TableSummary extends TableShape {
  query_mode: string
  rows?: number | null
  size_bytes?: number | null
  last_sync?: string | null
  gotchas: { key: boolean; body: string }[]
  sample_questions: string[]
}

export function tableFacts(table: TableSummary): Fact[] {
  const size = formatBytes(table.size_bytes)
  const rows = formatRows(table.rows)
  return [
    { label: 'Query mode', value: table.query_mode || 'local' },
    ...shapeFacts(table),
    ...(table.last_sync
      ? [{ label: 'Last sync', value: formatAbsolute(table.last_sync, { dateOnly: true }) }]
      : []),
    ...(rows ? [{ label: 'Rows', value: rows }] : []),
    ...(size ? [{ label: 'Size', value: size }] : []),
  ]
}

export function TableDocs({ table, canChat }: { table: TableSummary; canChat: boolean }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {table.gotchas
        .filter((g) => g.key)
        .map((g, i) => (
          <Note key={i} tone="warn">
            <b>Key gotcha: </b>
            {g.body}
          </Note>
        ))}
      <FactList facts={tableFacts(table)} />
      {table.gotchas.some((g) => !g.key) && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Good to know</h3>
          <ul className="tw:m-0">
            {table.gotchas
              .filter((g) => !g.key)
              .map((g, i) => (
                <li key={i}>{g.body}</li>
              ))}
          </ul>
        </div>
      )}
      {table.sample_questions.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Example questions you can ask</h3>
          <PromptList prompts={table.sample_questions} canChat={canChat} />
        </div>
      )}
    </div>
  )
}
