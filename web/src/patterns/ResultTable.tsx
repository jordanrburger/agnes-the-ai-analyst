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
}: {
  value: ResultCell
  changed: boolean
  changedLabel: string
}) {
  const text = resultCellText(value)
  const isNull = value === null || value === undefined
  return (
    <Table.Cell
      className="result-table__cell"
      data-null={isNull ? 'true' : undefined}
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
                  <th key={columnIndex} scope="col">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <Table.Body>
              {rows.map((row, rowIndex) => (
                <Table.Row key={rowIndex}>
                  {columns.map((_column, columnIndex) => (
                    <Cell
                      key={columnIndex}
                      value={row[columnIndex]}
                      changed={changed?.(rowIndex, columnIndex) ?? false}
                      changedLabel={changedLabel}
                    />
                  ))}
                </Table.Row>
              ))}
            </Table.Body>
          </table>
        </div>
      )}
    </div>
  )
}
