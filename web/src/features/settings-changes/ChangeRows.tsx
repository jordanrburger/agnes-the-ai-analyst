import type { SettingRow } from './api'

const PREVIEW_CHARS = 200

const clip = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—'
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > PREVIEW_CHARS ? `${text.slice(0, PREVIEW_CHARS).trimEnd()}…` : text
}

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
        ) : (
          <p key={row.field} className="tw:m-0 tw:text-sm tw:whitespace-pre-wrap">
            <span className="tw:font-semibold">{row.label}: </span>
            <span className="tw:text-muted-foreground tw:line-through">{clip(row.before)}</span>
            <span aria-hidden> → </span>
            <span className="tw:sr-only"> becomes </span>
            <span>{clip(row.after)}</span>
          </p>
        ),
      )}
    </div>
  )
}
