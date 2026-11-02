import { Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { ResultTable } from './ResultTable'
import { csvCaption, detectCsv, type CsvTable } from './transcript'

export interface JsonTreeProps {
  value: unknown
  label: string
  name?: string
  depth?: number
}

const csvField = (name: string | undefined, value: unknown): CsvTable | null =>
  typeof value === 'string' && name !== undefined && /csv/i.test(name) ? detectCsv(value) : null

const entriesOf = (value: object): [string, unknown][] =>
  Array.isArray(value)
    ? value.map((item: unknown, i): [string, unknown] => [String(i), item])
    : Object.entries(value)

export function JsonTree({ value, label, name, depth = 0 }: JsonTreeProps) {
  const key =
    name !== undefined ? (
      <span className="transcript__tree-key">{JSON.stringify(name)}: </span>
    ) : null
  const csv = csvField(name, value)
  if (csv) {
    return (
      <div className="transcript__tree-line">
        {key}
        <ResultTable
          label={`${label} ${name}`}
          columns={csv.header}
          rows={csv.rows}
          caption={csvCaption(csv)}
        />
      </div>
    )
  }
  if (value === null || typeof value !== 'object') {
    return (
      <div className="transcript__tree-line">
        {key}
        <span
          className={
            typeof value === 'string' ? 'transcript__tree-string' : 'transcript__tree-literal'
          }
        >
          {JSON.stringify(value) ?? String(value)}
        </span>
      </div>
    )
  }
  const isArray = Array.isArray(value)
  const entries = entriesOf(value)
  return (
    <Collapsible defaultOpen={depth < 2} className="transcript__tree-line">
      {key}
      <Collapsible.Trigger className="transcript__tree-toggle">
        <ChevronRight className="transcript__chevron" aria-hidden />
        {isArray ? `[ ${entries.length} items ]` : `{ ${entries.length} keys }`}
      </Collapsible.Trigger>
      <Collapsible.Content className="transcript__tree-children">
        {entries.map(([k, v]) => (
          <JsonTree
            key={k}
            value={v}
            label={label}
            name={isArray ? undefined : k}
            depth={depth + 1}
          />
        ))}
      </Collapsible.Content>
    </Collapsible>
  )
}
