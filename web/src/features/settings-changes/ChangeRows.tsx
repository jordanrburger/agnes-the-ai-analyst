import { ChangeValue } from './ChangeValue'
import type { SettingRow } from './api'
import { TextChange } from './TextChange'
import { isLongText } from './textPieces'

const listText = (items: readonly string[] | null | undefined) =>
  items && items.length > 0 ? items.join(', ') : ''

function ListChange({ row }: { row: SettingRow }) {
  const added = listText(row.added)
  const removed = listText(row.removed)
  return (
    <p className="tw:m-0 tw:text-sm">
      <span className="tw:font-semibold">{row.label}: </span>
      {added && <span>added {added}</span>}
      {added && removed && <span>; </span>}
      {removed && <span className="tw:text-muted-foreground">removed {removed}</span>}
      {!added && !removed && <span className="tw:text-muted-foreground">reordered</span>}
    </p>
  )
}

export function ChangeRows({ rows }: { rows: readonly SettingRow[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      {rows.map((row) =>
        row.added || row.removed ? (
          <ListChange key={row.field} row={row} />
        ) : isLongText(row.before, row.after) ? (
          <TextChange
            key={row.field}
            label={row.label}
            before={String(row.before)}
            after={String(row.after)}
          />
        ) : (
          <p key={row.field} className="tw:m-0 tw:text-sm tw:whitespace-pre-wrap">
            <span className="tw:font-semibold">{row.label}: </span>
            <ChangeValue value={row.before} struck />
            <span aria-hidden> → </span>
            <span className="tw:sr-only"> becomes </span>
            <ChangeValue value={row.after} />
          </p>
        ),
      )}
    </div>
  )
}
