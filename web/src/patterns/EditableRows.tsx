import { Alert, Button, Table, TextInput, ToggleGroup } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import './patterns.css'

export type RowValues = Readonly<Record<string, string>>

export interface EditableChoice {
  value: string
  label: string
}

interface EditableColumnBase {
  id: string
  header: string
  enabledWhen?: (values: RowValues) => boolean
}

export type EditableColumn =
  | (EditableColumnBase & { kind: 'choice'; options: EditableChoice[] })
  | (EditableColumnBase & {
      kind: 'text'
      placeholder?: string
      validate?: (value: string, values: RowValues, all: readonly RowValues[]) => string | undefined
    })

export interface EditableRowEntry<R> {
  row: R
  values: RowValues
}

export interface EditableRowsProps<R> {
  label: string
  rows: readonly R[]
  rowKey: (row: R) => string
  rowLabel: (row: R) => string
  describe: { header: string; cell: (row: R) => ReactNode }
  columns: EditableColumn[]
  initial: (row: R) => RowValues
  submitLabel: string
  busyLabel?: string
  empty?: ReactNode
  onSubmit: (entries: EditableRowEntry<R>[]) => Promise<unknown>
  onDirtyChange?: (dirty: boolean) => void
  disabled?: boolean
}

type CellErrors = Record<string, Record<string, string>>

function isEnabled(column: EditableColumn, values: RowValues): boolean {
  return column.enabledWhen?.(values) ?? true
}

function errorsOf<R>(
  columns: EditableColumn[],
  entries: EditableRowEntry<R>[],
  rowKey: (row: R) => string,
): CellErrors {
  const all = entries.map((entry) => entry.values)
  const errors: CellErrors = {}
  for (const { row, values } of entries) {
    for (const column of columns) {
      if (column.kind !== 'text' || !column.validate || !isEnabled(column, values)) continue
      const error = column.validate(values[column.id] ?? '', values, all)
      if (error) errors[rowKey(row)] = { ...errors[rowKey(row)], [column.id]: error }
    }
  }
  return errors
}

function submitted<R>(columns: EditableColumn[], entries: EditableRowEntry<R>[]) {
  return entries.map(({ row, values }) => ({
    row,
    values: {
      ...values,
      ...Object.fromEntries(
        columns.map((column) => [
          column.id,
          isEnabled(column, values) ? (values[column.id] ?? '') : '',
        ]),
      ),
    },
  }))
}

function useReportDirty(dirty: boolean, onDirtyChange: ((dirty: boolean) => void) | undefined) {
  const report = useRef(onDirtyChange)
  report.current = onDirtyChange
  useEffect(() => {
    report.current?.(dirty)
  }, [dirty])
  useEffect(() => () => report.current?.(false), [])
}

function errorCount(errors: CellErrors): number {
  return Object.values(errors).reduce((sum, row) => sum + Object.keys(row).length, 0)
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : 'Saving failed.'
}

export function EditableRows<R>({
  label,
  rows,
  rowKey,
  rowLabel,
  describe,
  columns,
  initial,
  submitLabel,
  busyLabel,
  empty,
  onSubmit,
  onDirtyChange,
  disabled = false,
}: EditableRowsProps<R>) {
  const idPrefix = useId()
  const [edits, setEdits] = useState<Readonly<Record<string, RowValues>>>({})
  const [errors, setErrors] = useState<CellErrors | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [shownRows, setShownRows] = useState(rows)
  if (shownRows !== rows) {
    setShownRows(rows)
    setEdits({})
    setErrors(null)
    setSubmitError(null)
  }
  const entries = rows.map((row) => ({ row, values: edits[rowKey(row)] ?? initial(row) }))
  const dirty = entries.some(({ row, values }) => {
    const start = initial(row)
    return columns.some((column) => (values[column.id] ?? '') !== (start[column.id] ?? ''))
  })
  useReportDirty(dirty, onDirtyChange)
  if (rows.length === 0) return <div className="editable-rows__empty">{empty}</div>
  const shown = errors && errorsOf(columns, entries, rowKey)
  const setCell = (row: R, values: RowValues, column: string, value: string) => {
    setEdits((prev) => ({ ...prev, [rowKey(row)]: { ...values, [column]: value } }))
    setSubmitError(null)
  }
  const submit = async () => {
    const found = errorsOf(columns, entries, rowKey)
    setErrors(found)
    setSubmitError(null)
    if (errorCount(found) > 0) return
    setBusy(true)
    try {
      await onSubmit(submitted(columns, entries))
      setErrors(null)
    } catch (error) {
      setSubmitError(message(error))
    } finally {
      setBusy(false)
    }
  }
  const invalid = shown ? errorCount(shown) : 0
  return (
    <div className="editable-rows">
      <div className="data-table-wrap">
        <table className="data-table" aria-label={label}>
          <thead>
            <tr>
              <th>{describe.header}</th>
              {columns.map((column) => (
                <th key={column.id}>{column.header}</th>
              ))}
            </tr>
          </thead>
          <Table.Body>
            {entries.map(({ row, values }) => {
              const key = rowKey(row)
              const name = rowLabel(row)
              return (
                <Table.Row key={key}>
                  <Table.Cell>{describe.cell(row)}</Table.Cell>
                  {columns.map((column) => {
                    const enabled = isEnabled(column, values)
                    const value = values[column.id] ?? ''
                    const cellLabel = `${column.header} for ${name}`
                    if (column.kind === 'choice')
                      return (
                        <Table.Cell key={column.id}>
                          <ToggleGroup
                            type="single"
                            size="small"
                            aria-label={cellLabel}
                            value={value}
                            disabled={!enabled || busy || disabled}
                            onValueChange={(next) => {
                              if (next) setCell(row, values, column.id, next)
                            }}
                          >
                            {column.options.map((option) => (
                              <ToggleGroup.Item key={option.value} value={option.value}>
                                {option.label}
                              </ToggleGroup.Item>
                            ))}
                          </ToggleGroup>
                        </Table.Cell>
                      )
                    const error = shown?.[key]?.[column.id]
                    const errorId = `${idPrefix}-${key}-${column.id}-error`
                    return (
                      <Table.Cell key={column.id}>
                        <TextInput
                          sizing="small"
                          aria-label={cellLabel}
                          aria-invalid={error ? true : undefined}
                          aria-describedby={error ? errorId : undefined}
                          state={error ? 'error' : 'default'}
                          placeholder={column.placeholder}
                          value={enabled ? value : ''}
                          disabled={!enabled || busy || disabled}
                          onValueChange={(next) => setCell(row, values, column.id, next)}
                        />
                        {error && (
                          <span id={errorId} className="editable-rows__error">
                            {error}
                          </span>
                        )}
                      </Table.Cell>
                    )
                  })}
                </Table.Row>
              )
            })}
          </Table.Body>
        </table>
      </div>
      {invalid > 0 && (
        <Alert variant="error">
          {invalid === 1 ? 'Fix 1 field before saving.' : `Fix ${invalid} fields before saving.`}
        </Alert>
      )}
      {submitError && <Alert variant="error">{submitError}</Alert>}
      <div className="form-page__actions">
        <Button type="button" disabled={busy || disabled} onClick={() => void submit()}>
          {busy && busyLabel ? busyLabel : submitLabel}
        </Button>
      </div>
    </div>
  )
}
