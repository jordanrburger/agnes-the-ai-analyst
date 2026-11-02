import { ButtonInline, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useId, useState } from 'react'
import { IconButton, Note } from '../../patterns'
import {
  OPERATORS,
  OPERATOR_LABELS,
  draftFromJson,
  jsonFromDraft,
  type FilterDraft,
  type FilterRow,
  type Operator,
} from './whereFilters'

const OPERATOR_WIDTH = { width: 210, flexShrink: 0 }

const OPERATOR_ITEMS = OPERATORS.map((value) => ({ value, label: OPERATOR_LABELS[value] }))

const isOperator = (value: string): value is Operator =>
  (OPERATORS as readonly string[]).includes(value)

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
  const [raw, setRaw] = useState(() => draftFromJson(value).rawOnly)

  const update = (next: Pick<FilterDraft, 'rows' | 'range'>) => {
    setDraft({ ...next, rawOnly: false })
    onChange(jsonFromDraft(next))
  }
  const setRow = (index: number, change: Partial<FilterRow>) =>
    update({
      ...draft,
      rows: draft.rows.map((row, i) => (i === index ? { ...row, ...change } : row)),
    })
  const toggleRaw = () => {
    if (raw) {
      const next = draftFromJson(value)
      setDraft(next)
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
              A filter has a value with a comma, no column or no values, or the JSON is not a list
              of filters, which the structured editor can’t show. Edit the JSON here.
            </Note>
          )}
          <Textarea id={id} value={value} placeholder={placeholder} onValueChange={onChange} />
        </>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {draft.rows.map((row, index) => (
            <div key={index} className="tw:flex tw:items-center tw:gap-2">
              <div className="tw:flex-1">
                <TextInput
                  aria-label={`Filter ${index + 1} column`}
                  placeholder="column"
                  value={row.column}
                  onValueChange={(column) => setRow(index, { column })}
                />
              </div>
              <div style={OPERATOR_WIDTH}>
                <Select
                  aria-label={`Filter ${index + 1} operator`}
                  items={OPERATOR_ITEMS}
                  value={row.operator}
                  onValueChange={(operator) => {
                    if (isOperator(operator)) setRow(index, { operator })
                  }}
                />
              </div>
              <div className="tw:flex-1">
                <TextInput
                  aria-label={`Filter ${index + 1} values`}
                  placeholder="value(s), comma-separated"
                  value={row.values}
                  onValueChange={(values) => setRow(index, { values })}
                />
              </div>
              <IconButton
                variant="invisible"
                size="icon"
                label={`Remove filter ${index + 1}`}
                onClick={() => update({ ...draft, rows: draft.rows.filter((_, i) => i !== index) })}
              >
                <X aria-hidden size={14} />
              </IconButton>
            </div>
          ))}
          <div>
            <ButtonInline
              color="link"
              onClick={() =>
                update({
                  ...draft,
                  rows: [...draft.rows, { column: '', operator: 'eq', values: '' }],
                })
              }
            >
              Add filter
            </ButtonInline>
          </div>
          <div className="tw:flex tw:items-center tw:gap-2">
            <TextInput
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
