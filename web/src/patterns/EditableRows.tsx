import {
  Alert,
  Button,
  Checkbox,
  Combobox,
  MultiCombobox,
  SearchInput,
  Table,
  TextInput,
} from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from './quickFilter'
import './patterns.css'
import { Segmented } from './Segmented'
import { QuietActions, type RowActionsProp } from './IndexBody'
import { StateView } from './StateView'
import { pluralize } from './pluralize'

export type RowValues = Readonly<Record<string, string>>

export interface EditableChoice {
  value: string
  label: string
  detail?: string
  group?: string
  groupIcon?: ReactNode
}

export interface PickerGroup {
  label: string
  icon?: ReactNode
  items: string[]
}

function pickerItems(options: readonly EditableChoice[]): (string | PickerGroup)[] {
  if (!options.some((option) => option.group)) return options.map((option) => option.value)
  const groups = new Map<string, PickerGroup>()
  for (const option of options) {
    const label = option.group ?? 'Other'
    const group = groups.get(label) ?? { label, icon: option.groupIcon, items: [] }
    group.items.push(option.value)
    groups.set(label, group)
  }
  return [...groups.values()]
}

type Validate = (value: string, values: RowValues, all: readonly RowValues[]) => string | undefined

interface EditableColumnBase {
  id: string
  header: string
  enabledWhen?: (values: RowValues) => boolean
}

export type EditableColumn =
  | (EditableColumnBase & { kind: 'choice'; options: EditableChoice[] })
  | (EditableColumnBase & {
      kind: 'select'
      options: readonly EditableChoice[] | ((values: RowValues) => readonly EditableChoice[])
      placeholder?: string
      validate?: Validate
    })
  | (EditableColumnBase & {
      kind: 'multi'
      options: readonly EditableChoice[]
      loading?: boolean
      placeholder?: string
      allowCreate?: boolean
      validate?: Validate
    })
  | (EditableColumnBase & { kind: 'toggle' })
  | (EditableColumnBase & { kind: 'text'; placeholder?: string; validate?: Validate })

const MULTI_SEPARATOR = '\n'

export function multiValues(value: string): string[] {
  return value
    .split(MULTI_SEPARATOR)
    .map((part) => part.trim())
    .filter(Boolean)
}

export function multiPicker(
  options: readonly EditableChoice[],
  { accepts }: { accepts?: (value: string) => boolean } = {},
) {
  const byValue = new Map(options.map((option) => [option.value, option]))
  const taken = new Set(
    options
      .flatMap((option) => [option.value, option.label, option.detail ?? ''])
      .filter(Boolean)
      .map((name) => name.toLowerCase()),
  )
  const label = (item: string) => byValue.get(item)?.label ?? item
  return {
    items: pickerItems(options),
    filter: (item: string, query: string) => {
      const option = byValue.get(item)
      return matchesAllTerms(
        option ? [option.label, option.detail ?? '', option.value] : item,
        query,
      )
    },
    canCreate: (query: string) =>
      !taken.has(query.trim().toLowerCase()) && (!accepts || accepts(query.trim())),
    queryToCreateValue: (query: string) => query.trim(),
    createSeparator: null,
    itemToStringLabel: label,
    itemToChipLabel: label,
    groupToLabel: (group: { items: readonly string[]; label?: string; icon?: ReactNode }) =>
      group.icon ? (
        <span className="tw:inline-flex tw:items-center tw:gap-1.5">
          {group.icon}
          {group.label}
        </span>
      ) : (
        group.label
      ),
    itemToLabel: (item: string) => {
      const option = byValue.get(item)
      return option?.detail ? (
        <span className="tw:flex tw:flex-col">
          <span>{option.label}</span>
          <span className="tw:text-xs tw:text-muted-foreground">{option.detail}</span>
        </span>
      ) : (
        label(item)
      )
    },
  }
}

const TOGGLE_ON = 'true'
const TOGGLE_OFF = 'false'

export interface EditableRowEntry<R> {
  row: R
  values: RowValues
}

export interface EditableRowsAdd<R> {
  label: string
  create: (entries: readonly EditableRowEntry<R>[]) => R
}

export interface EditableRowsProps<R> {
  label: string
  rows: readonly R[]
  rowKey: (row: R) => string
  rowLabel: (row: R) => string
  describe?: { header: string; cell: (row: R) => ReactNode }
  columns: EditableColumn[]
  initial: (row: R) => RowValues
  submitLabel?: string
  busyLabel?: string
  empty?: ReactNode
  add?: EditableRowsAdd<R>
  removable?: boolean
  rowActions?: RowActionsProp<R>
  onSubmit?: (entries: EditableRowEntry<R>[]) => Promise<unknown>
  onChange?: (entries: EditableRowEntry<R>[], invalid: number) => void
  onDirtyChange?: (dirty: boolean) => void
  disabled?: boolean
  search?: {
    value: string
    onChange: (value: string) => void
    searchText: (row: R, values: RowValues) => string | string[]
  }
}

type CellErrors = Record<string, Record<string, string>>

function isEnabled(column: EditableColumn, values: RowValues): boolean {
  return column.enabledWhen?.(values) ?? true
}

function optionsOf(
  column: Extract<EditableColumn, { kind: 'select' }>,
  values: RowValues,
): readonly EditableChoice[] {
  return typeof column.options === 'function' ? column.options(values) : column.options
}

function cellValue(column: EditableColumn, values: RowValues, typed: RowValues): string {
  if (!isEnabled(column, values)) return ''
  const value = typed[column.id] ?? ''
  if (column.kind === 'toggle') return value === TOGGLE_ON ? TOGGLE_ON : TOGGLE_OFF
  if (column.kind === 'select')
    return optionsOf(column, values).some((option) => option.value === value) ? value : ''
  return value
}

interface NormalisedRow {
  values: RowValues
  off: ReadonlySet<string>
}

function settled(columns: EditableColumn[], start: RowValues, typed: RowValues): RowValues {
  let values = start
  for (const column of columns)
    values = { ...values, [column.id]: cellValue(column, values, typed) }
  return values
}

function sameCells(columns: EditableColumn[], a: RowValues, b: RowValues): boolean {
  return columns.every((column) => (a[column.id] ?? '') === (b[column.id] ?? ''))
}

function normalised(columns: EditableColumn[], typed: RowValues): NormalisedRow {
  const visited = new Set<string>()
  let values = typed
  for (;;) {
    const next = settled(columns, values, typed)
    if (sameCells(columns, next, values)) return { values: next, off: new Set() }
    const key = JSON.stringify(columns.map((column) => next[column.id] ?? ''))
    values = next
    if (visited.has(key)) break
    visited.add(key)
  }
  const off = new Set<string>()
  for (let changed = true; changed;) {
    changed = false
    for (const column of columns) {
      if (off.has(column.id) || cellValue(column, values, typed) === (values[column.id] ?? ''))
        continue
      values = { ...values, [column.id]: '' }
      off.add(column.id)
      changed = true
    }
  }
  return { values, off }
}

function cellEnabled(column: EditableColumn, row: NormalisedRow): boolean {
  return !row.off.has(column.id) && isEnabled(column, row.values)
}

function errorsOf<R>(
  columns: EditableColumn[],
  entries: EditableRowEntry<R>[],
  rowKey: (row: R) => string,
): CellErrors {
  const rows = entries.map(({ row, values }) => ({ row, ...normalised(columns, values) }))
  const all = rows.map((entry) => entry.values)
  const errors: CellErrors = {}
  for (const entry of rows) {
    const { row, values } = entry
    for (const column of columns) {
      if (column.kind === 'choice' || column.kind === 'toggle') continue
      if (!column.validate || !cellEnabled(column, entry)) continue
      const error = column.validate(values[column.id] ?? '', values, all)
      if (error) errors[rowKey(row)] = { ...errors[rowKey(row)], [column.id]: error }
    }
  }
  return errors
}

function submitted<R>(columns: EditableColumn[], entries: EditableRowEntry<R>[]) {
  return entries.map(({ row, values }) => ({ row, values: normalised(columns, values).values }))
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
  add,
  removable = false,
  rowActions,
  onSubmit,
  onChange,
  onDirtyChange,
  disabled = false,
  search,
}: EditableRowsProps<R>) {
  const idPrefix = useId()
  const [edits, setEdits] = useState<Readonly<Record<string, RowValues>>>({})
  const [added, setAdded] = useState<readonly R[]>([])
  const [removed, setRemoved] = useState<ReadonlySet<string>>(new Set())
  const [errors, setErrors] = useState<CellErrors | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [shownRows, setShownRows] = useState(rows)
  if (shownRows !== rows) {
    setShownRows(rows)
    setEdits({})
    setAdded([])
    setRemoved(new Set())
    setErrors(null)
    setSubmitError(null)
  }
  const entries = [...rows, ...added]
    .filter((row) => !removed.has(rowKey(row)))
    .map((row) => ({ row, values: edits[rowKey(row)] ?? initial(row) }))
  const dirty =
    added.length > 0 ||
    removed.size > 0 ||
    entries.some(({ row, values }) => {
      const start = initial(row)
      return columns.some((column) => (values[column.id] ?? '') !== (start[column.id] ?? ''))
    })
  useReportDirty(dirty, onDirtyChange)
  const live = submitted(columns, entries)
  const liveErrors = errorCount(errorsOf(columns, entries, rowKey))
  const report = useRef(onChange)
  report.current = onChange
  const liveKey = JSON.stringify(live.map((entry) => [rowKey(entry.row), entry.values]))
  useEffect(() => {
    report.current?.(live, liveErrors)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveKey, liveErrors])
  const locked = busy || disabled
  const addButton = add && (
    <div>
      <Button
        type="button"
        variant="secondary"
        size="small"
        disabled={locked}
        onClick={() => {
          setAdded((prev) => [...prev, add.create(entries)])
          setSubmitError(null)
        }}
      >
        {add.label}
      </Button>
    </div>
  )
  if (entries.length === 0 && !dirty)
    return add ? (
      <div className="editable-rows">
        <div className="editable-rows__empty">{empty}</div>
        {addButton}
      </div>
    ) : (
      <div className="editable-rows__empty">{empty}</div>
    )
  const shown = onSubmit
    ? errors && errorsOf(columns, entries, rowKey)
    : errorsOf(columns, entries, rowKey)
  const setCell = (row: R, values: RowValues, column: string, value: string) => {
    setEdits((prev) => ({ ...prev, [rowKey(row)]: { ...values, [column]: value } }))
    setSubmitError(null)
  }
  const remove = (row: R) => {
    const key = rowKey(row)
    setAdded((prev) => prev.filter((other) => rowKey(other) !== key))
    setEdits((prev) =>
      Object.fromEntries(Object.entries(prev).filter(([edited]) => edited !== key)),
    )
    if (rows.some((other) => rowKey(other) === key)) setRemoved((prev) => new Set(prev).add(key))
    setSubmitError(null)
  }
  const submit = async () => {
    const found = errorsOf(columns, entries, rowKey)
    setErrors(found)
    setSubmitError(null)
    if (errorCount(found) > 0) return
    if (!onSubmit) return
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
      {search && (entries.length > QUICK_FILTER_THRESHOLD || search.value.trim()) && (
        <SearchInput
          type="search"
          disableDebounce
          aria-label={`Find ${label.toLowerCase()}`}
          placeholder="Find a row"
          value={search.value}
          onValueChange={search.onChange}
        />
      )}
      {search &&
        entries.length > 0 &&
        !entries.some(({ row, values }) =>
          matchesAllTerms(search.searchText(row, values), search.value),
        ) && (
          <StateView
            state="nothing_found"
            message="No rows match. Clear the search to see every row."
            action={
              <Button variant="secondary" onClick={() => search.onChange('')}>
                Clear search
              </Button>
            }
          />
        )}
      {entries.length === 0 ? (
        <div className="editable-rows__empty">{empty}</div>
      ) : (
        <div className="data-table-wrap">
          <table className="data-table" aria-label={label}>
            <thead>
              <tr>
                {describe && <th>{describe.header}</th>}
                {columns.map((column) => (
                  <th key={column.id}>{column.header}</th>
                ))}
                {rowActions && <th>Actions</th>}
                {removable && (
                  <th>
                    <span className="tw:sr-only">Remove</span>
                  </th>
                )}
              </tr>
            </thead>
            <Table.Body>
              {entries
                .filter(
                  ({ row, values }) =>
                    !search || matchesAllTerms(search.searchText(row, values), search.value),
                )
                .map(({ row, values }) => {
                  const cells = normalised(columns, values)
                  const key = rowKey(row)
                  const name = rowLabel(row)
                  return (
                    <Table.Row key={key}>
                      {describe && (
                        <Table.Cell data-label={describe.header} data-kind="describe">
                          {describe.cell(row)}
                        </Table.Cell>
                      )}
                      {columns.map((column) => {
                        const enabled = cellEnabled(column, cells)
                        const value = cells.values[column.id] ?? ''
                        const cellLabel = `${column.header} for ${name}`
                        const cellDisabled = !enabled || locked
                        if (column.kind === 'choice')
                          return (
                            <Table.Cell
                              key={column.id}
                              data-label={column.header}
                              data-kind={column.kind}
                              data-off={enabled ? undefined : true}
                            >
                              <Segmented
                                type="single"
                                size="small"
                                aria-label={cellLabel}
                                value={value}
                                disabled={cellDisabled}
                                onValueChange={(next) => {
                                  if (next) setCell(row, values, column.id, next)
                                }}
                              >
                                {column.options.map((option) => (
                                  <Segmented.Item key={option.value} value={option.value}>
                                    {option.label}
                                  </Segmented.Item>
                                ))}
                              </Segmented>
                            </Table.Cell>
                          )
                        if (column.kind === 'toggle')
                          return (
                            <Table.Cell
                              key={column.id}
                              data-label={column.header}
                              data-kind={column.kind}
                              data-off={enabled ? undefined : true}
                            >
                              <Checkbox
                                aria-label={cellLabel}
                                checked={enabled && value === TOGGLE_ON}
                                disabled={cellDisabled}
                                onCheckedChange={(next) =>
                                  setCell(
                                    row,
                                    values,
                                    column.id,
                                    next === true ? TOGGLE_ON : TOGGLE_OFF,
                                  )
                                }
                              />
                            </Table.Cell>
                          )
                        const error = shown?.[key]?.[column.id]
                        const errorId = `${idPrefix}-${key}-${column.id}-error`
                        const errorText = error && (
                          <span id={errorId} className="editable-rows__error">
                            {error}
                          </span>
                        )
                        if (column.kind === 'multi') {
                          return (
                            <Table.Cell
                              key={column.id}
                              data-label={column.header}
                              data-kind={column.kind}
                              data-off={enabled ? undefined : true}
                            >
                              <MultiCombobox<string>
                                {...multiPicker(column.options)}
                                aria-label={cellLabel}
                                aria-invalid={error ? true : undefined}
                                aria-describedby={error ? errorId : undefined}
                                state={error ? 'error' : 'default'}
                                placeholder={column.placeholder}
                                value={enabled ? multiValues(value) : []}
                                disabled={cellDisabled}
                                isLoading={column.loading}
                                allowCreate={column.allowCreate && !column.loading}
                                onValueChange={(next) =>
                                  setCell(row, values, column.id, next.join(MULTI_SEPARATOR))
                                }
                              />
                              {errorText}
                            </Table.Cell>
                          )
                        }
                        if (column.kind === 'select') {
                          const options = optionsOf(column, cells.values)
                          return (
                            <Table.Cell
                              key={column.id}
                              data-label={column.header}
                              data-kind={column.kind}
                              data-off={enabled ? undefined : true}
                            >
                              <Combobox<EditableChoice>
                                aria-label={cellLabel}
                                aria-invalid={error ? true : undefined}
                                aria-describedby={error ? errorId : undefined}
                                state={error ? 'error' : 'default'}
                                placeholder={column.placeholder}
                                items={options}
                                value={
                                  enabled
                                    ? (options.find((option) => option.value === value) ?? null)
                                    : null
                                }
                                allowClear={false}
                                disabled={cellDisabled}
                                filter={(option, query) => matchesAllTerms(option.label, query)}
                                itemToStringLabel={(option) => option.label}
                                isItemEqualToValue={(a, b) => a.value === b.value}
                                onValueChange={(next) => {
                                  if (next) setCell(row, values, column.id, next.value)
                                }}
                              />
                              {errorText}
                            </Table.Cell>
                          )
                        }
                        return (
                          <Table.Cell
                            key={column.id}
                            data-label={column.header}
                            data-kind={column.kind}
                            data-off={enabled ? undefined : true}
                          >
                            <TextInput
                              aria-label={cellLabel}
                              aria-invalid={error ? true : undefined}
                              aria-describedby={error ? errorId : undefined}
                              state={error ? 'error' : 'default'}
                              placeholder={column.placeholder}
                              value={enabled ? value : ''}
                              disabled={cellDisabled}
                              onValueChange={(next) => setCell(row, values, column.id, next)}
                            />
                            {errorText}
                          </Table.Cell>
                        )
                      })}
                      {rowActions && (
                        <Table.Cell data-kind="actions">
                          {typeof rowActions === 'function' ? (
                            rowActions(row)
                          ) : (
                            <QuietActions spec={rowActions} row={row} view="table" />
                          )}
                        </Table.Cell>
                      )}
                      {removable && (
                        <Table.Cell data-kind="remove">
                          <Button
                            type="button"
                            variant="danger"
                            size="small"
                            aria-label={`Remove ${name}`}
                            disabled={locked}
                            onClick={() => remove(row)}
                          >
                            Remove
                          </Button>
                        </Table.Cell>
                      )}
                    </Table.Row>
                  )
                })}
            </Table.Body>
          </table>
        </div>
      )}
      {addButton}
      {onSubmit && invalid > 0 && (
        <Alert variant="error">{`Fix ${pluralize(invalid, 'field')} before saving.`}</Alert>
      )}
      {submitError && <Alert variant="error">{submitError}</Alert>}
      {onSubmit && (
        <div className="form-page__actions">
          <Button type="button" disabled={locked} onClick={() => void submit()}>
            {busy && busyLabel ? busyLabel : submitLabel}
          </Button>
        </div>
      )}
    </div>
  )
}
