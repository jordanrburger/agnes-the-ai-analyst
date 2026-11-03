import { ButtonInline, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { EditableRows, Note, type EditableColumn, type RowValues } from '../../patterns'
import {
  OPERATORS,
  OPERATOR_LABELS,
  draftFromJson,
  jsonFromDraft,
  type FilterDraft,
  type FilterRow,
  type Operator,
} from './whereFilters'

const OPERATOR_ITEMS = OPERATORS.map((value) => ({ value, label: OPERATOR_LABELS[value] }))

const isOperator = (value: string): value is Operator =>
  (OPERATORS as readonly string[]).includes(value)

interface KeyedRow {
  key: string
  values: FilterRow
}

let nextKey = 0
const freshKey = () => `filter-${nextKey++}`
const keyed = (rows: readonly FilterRow[]): KeyedRow[] =>
  rows.map((values) => ({ key: freshKey(), values }))

const COLUMNS: EditableColumn[] = [
  {
    kind: 'text',
    id: 'column',
    header: 'Column',
    placeholder: 'column',
    validate: (value) => (value.trim() ? undefined : 'Enter a column.'),
  },
  { kind: 'select', id: 'operator', header: 'Operator', options: OPERATOR_ITEMS },
  {
    kind: 'text',
    id: 'values',
    header: 'Values',
    placeholder: 'value(s), comma-separated',
    validate: (value) =>
      value.split(',').some((part) => part.trim()) ? undefined : 'Enter at least one value.',
  },
]

const rowOf = (values: RowValues): FilterRow => {
  const operator = values.operator ?? 'eq'
  return {
    column: values.column ?? '',
    operator: isOperator(operator) ? operator : 'eq',
    values: values.values ?? '',
  }
}

const canonical = (json: string) => {
  try {
    return json.trim() ? JSON.stringify(JSON.parse(json)) : ''
  } catch {
    return json
  }
}

const sameFilters = (a: string, b: string) => canonical(a) === canonical(b)

export interface WhereFiltersEditorProps {
  label: string
  value: string
  onChange: (json: string) => void
  help?: string
  placeholder?: string
}

export function WhereFiltersEditor({
  label,
  value,
  onChange,
  help,
  placeholder,
}: WhereFiltersEditorProps) {
  const id = useId()
  const [draft, setDraft] = useState<FilterDraft>(() => draftFromJson(value))
  const [seed, setSeed] = useState<KeyedRow[]>(() => keyed(draft.rows))
  const [raw, setRaw] = useState(() => draftFromJson(value).rawOnly)

  const update = (next: Pick<FilterDraft, 'rows' | 'range'>) => {
    setDraft({ ...next, rawOnly: false })
    const json = jsonFromDraft(next)
    if (!sameFilters(json, value)) onChange(json)
  }
  const toggleRaw = () => {
    if (raw) {
      const next = draftFromJson(value)
      setDraft(next)
      setSeed(keyed(next.rows))
      setRaw(next.rawOnly)
    } else setRaw(true)
  }

  return (
    <FormGroup>
      <Label htmlFor={raw ? id : undefined}>{label}</Label>
      {raw ? (
        <>
          {draft.rawOnly && value.trim() && (
            <Note tone="neutral">
              A filter has a value with a comma, no column or no values, an operator or key the
              structured editor doesn’t know, or the JSON is not a list of filters. Edit the JSON
              here so it is saved as written.
            </Note>
          )}
          <Textarea id={id} value={value} placeholder={placeholder} onValueChange={onChange} />
        </>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <EditableRows<KeyedRow>
            label={`${label} rows`}
            rows={seed}
            rowKey={(row) => row.key}
            rowLabel={(row) => row.values.column || 'new filter'}
            columns={COLUMNS}
            initial={(row) => ({ ...row.values })}
            empty="No filters: the whole table is exported."
            add={{
              label: 'Add filter',
              create: () => ({
                key: freshKey(),
                values: { column: '', operator: 'eq', values: '' },
              }),
            }}
            removable
            onChange={(entries) => update({ ...draft, rows: entries.map((e) => rowOf(e.values)) })}
          />
          <Label htmlFor={`${id}-range`}>Date range (optional)</Label>
          <div className="tw:flex tw:items-center tw:gap-2">
            <TextInput
              id={`${id}-range`}
              aria-label="Date range column"
              placeholder="date column"
              value={draft.range.column}
              onValueChange={(column) => update({ ...draft, range: { ...draft.range, column } })}
            />
            <TextInput
              aria-label="Date range from"
              placeholder="from (e.g. {{last_3_months}})"
              value={draft.range.from}
              onValueChange={(from) => update({ ...draft, range: { ...draft.range, from } })}
            />
            <TextInput
              aria-label="Date range to"
              placeholder="to (e.g. {{today}})"
              value={draft.range.to}
              onValueChange={(to) => update({ ...draft, range: { ...draft.range, to } })}
            />
          </div>
        </div>
      )}
      <div>
        <ButtonInline color="link" onClick={toggleRaw}>
          {raw ? 'Edit as filters' : 'Edit raw JSON'}
        </ButtonInline>
      </div>
      {help ? <FormGroup.Help>{help}</FormGroup.Help> : null}
    </FormGroup>
  )
}
