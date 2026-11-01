import { AppLink, FactList, type Fact, useSectionSubheadingTag } from '../../patterns'
import { definitionOf, type MetricRow } from './types'

const list = (values: readonly string[] | undefined) =>
  values && values.length > 0 ? values.join(', ') : ''

function variantsOf(raw: unknown): Record<string, string> {
  let value = raw
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      return {}
    }
  }
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, string>)
    : {}
}

export function DefinitionSection({ row }: { row: MetricRow }) {
  const Subheading = useSectionSubheadingTag()
  const def = definitionOf(row)
  const variants = variantsOf(def.sql_variants)
  const tables =
    def.tables && def.tables.length > 0 ? def.tables : def.table_name ? [def.table_name] : []
  const facts: Fact[] = [
    { label: 'Type', value: def.type ?? '' },
    { label: 'Unit', value: def.unit ?? '' },
    { label: 'Grain', value: def.grain ?? '' },
    { label: tables.length > 1 ? 'Tables' : 'Table', value: tables.join(', ') },
    { label: 'Time column', value: def.time_column ?? '' },
    { label: 'Dimensions', value: list(def.dimensions) },
    { label: 'Synonyms', value: list(def.synonyms) },
    { label: 'Domain', value: row.domain ?? '' },
    { label: 'Source', value: row.source ?? '' },
    {
      label: 'Declared by',
      value: row.model ? (
        <AppLink href={row.model.href}>{row.model.title}</AppLink>
      ) : (
        'Defined directly'
      ),
    },
  ].filter((fact) => fact.value !== '')
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {def.description_text && <p>{def.description_text}</p>}
      <FactList facts={facts} />
      {def.notes && def.notes.length > 0 && (
        <ul>
          {def.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      {def.expression && (
        <>
          <Subheading className="tw:text-sm section-subheading">Expression</Subheading>
          <pre className="tw:m-0 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
            {def.expression}
          </pre>
        </>
      )}
      {def.sql && (
        <>
          <Subheading className="tw:text-sm section-subheading">Canonical SQL</Subheading>
          <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
            {def.sql}
          </pre>
        </>
      )}
      {Object.keys(variants).length > 0 && (
        <>
          <Subheading className="tw:text-sm section-subheading">Variants</Subheading>
          {Object.entries(variants).map(([variant, sql]) => (
            <div key={variant} className="tw:flex tw:flex-col tw:gap-1">
              <code>{variant}</code>
              <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
                {sql}
              </pre>
            </div>
          ))}
        </>
      )}
      {def.filters && def.filters.length > 0 && (
        <>
          <Subheading className="tw:text-sm section-subheading">Filters</Subheading>
          <ul>
            {def.filters.map((filter) => (
              <li key={filter}>
                <code>{filter}</code>
              </li>
            ))}
          </ul>
        </>
      )}
      {def.validation && Object.keys(def.validation).length > 0 && (
        <p>
          <strong>Validation:</strong> <code>{JSON.stringify(def.validation)}</code>
        </p>
      )}
    </div>
  )
}
