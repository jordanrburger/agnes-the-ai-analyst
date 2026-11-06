import { Table } from '@keboola/design'
import { useEffect, type ReactNode } from 'react'
import { StateView } from './StateView'

export type ResultCell = unknown

export interface ResultTableProps {
  label: string
  columns: readonly string[]
  rows: readonly (readonly ResultCell[])[]
  caption?: ReactNode
  empty?: ReactNode
  changed?: (rowIndex: number, columnIndex: number) => boolean
  changedLabel?: string
  removedRow?: (rowIndex: number) => boolean
  removedColumn?: (columnIndex: number) => boolean
  removedLabel?: string
}

export function resultCellText(value: ResultCell): string {
  if (value === null || value === undefined) return 'null'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint')
    return String(value)
  return JSON.stringify(value)
}

function Cell({
  value,
  changed,
  changedLabel,
  removed,
}: {
  value: ResultCell
  changed: boolean
  changedLabel: string
  removed: boolean
}) {
  const text = resultCellText(value)
  const isNull = value === null || value === undefined
  return (
    <Table.Cell
      className="result-table__cell"
      data-null={isNull ? 'true' : undefined}
      data-removed={removed ? 'true' : undefined}
      data-changed={changed ? 'true' : undefined}
      title={isNull ? undefined : text}
    >
      {text}
      {changed && <span className="tw:sr-only"> ({changedLabel})</span>}
    </Table.Cell>
  )
}

export function ResultTable({
  label,
  columns,
  rows,
  caption,
  empty = 'No rows.',
  changed,
  changedLabel = 'changed',
  removedRow,
  removedColumn,
  removedLabel = 'removed',
}: ResultTableProps) {
  useEffect(() => {
    window.AgnesTableScrollCue?.scan()
  }, [columns, rows])
  return (
    <div className="result-table">
      {caption && <p className="result-table__caption">{caption}</p>}
      {rows.length === 0 ? (
        <StateView state="empty" message={empty} />
      ) : (
        <div className="data-table-wrap">
          <table className="data-table result-table__table" aria-label={label}>
            <thead>
              <tr>
                {columns.map((column, columnIndex) => (
                  <th
                    key={columnIndex}
                    scope="col"
                    data-removed={removedColumn?.(columnIndex) ? 'true' : undefined}
                  >
                    {column}
                    {removedColumn?.(columnIndex) && (
                      <span className="tw:sr-only"> ({removedLabel})</span>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <Table.Body>
              {rows.map((row, rowIndex) => {
                const removed = removedRow?.(rowIndex) ?? false
                return (
                  <Table.Row
                    key={rowIndex}
                    className="result-table__row"
                    data-removed={removed ? 'true' : undefined}
                    aria-label={removed ? removedLabel : undefined}
                  >
                    {columns.map((_column, columnIndex) => (
                      <Cell
                        key={columnIndex}
                        value={row[columnIndex]}
                        changed={changed?.(rowIndex, columnIndex) ?? false}
                        changedLabel={changedLabel}
                        removed={removedColumn?.(columnIndex) ?? false}
                      />
                    ))}
                  </Table.Row>
                )
              })}
            </Table.Body>
          </table>
        </div>
      )}
    </div>
  )
}
