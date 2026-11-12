import { AppLink, Timestamp, type Column } from '../../patterns'
import type { MemoryRow } from './api'
import { flagReasons, promotionMark } from './format'

function NoteCell({ row, replaced }: { row: MemoryRow; replaced?: MemoryRow }) {
  const flags = flagReasons(row)
  const mark = promotionMark(row)
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:text-sm tw:text-foreground">{row.content}</span>
      {row.reason && <span className="tw:text-xs tw:text-muted-foreground">{row.reason}</span>}
      {mark && <span className="tw:text-xs tw:text-muted-foreground">{mark}</span>}
      {row.organization_statement && (
        <span className="tw:text-xs tw:text-muted-foreground">
          Your organization already knows: {row.organization_statement.statement}
        </span>
      )}
      {replaced && (
        <span className="tw:text-xs tw:text-muted-foreground">Replaces: {replaced.content}</span>
      )}
      {flags.map((reason) => (
        <span key={reason} className="tw:text-xs tw:text-warning">
          {reason}
        </span>
      ))}
    </div>
  )
}

function SourceCell({ row }: { row: MemoryRow }) {
  const iso = row.activated_at ?? row.created_at
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:text-xs tw:text-muted-foreground">
      {iso && <Timestamp value={iso} />}
      {row.added_automatically && <span>Saved automatically</span>}
      {row.source_session_id && (
        <AppLink href={'/chat?session=' + encodeURIComponent(row.source_session_id)}>
          From a conversation
        </AppLink>
      )}
    </div>
  )
}

export function noteColumns(all: MemoryRow[]): Column<MemoryRow>[] {
  const byId = new Map(all.map((row) => [row.id, row]))
  return [
    {
      id: 'note',
      header: 'Note',
      cell: (row) => (
        <NoteCell row={row} replaced={row.replaces_id ? byId.get(row.replaces_id) : undefined} />
      ),
    },
    {
      id: 'source',
      header: 'Added',
      cell: (row) => <SourceCell row={row} />,
      col: { width: '11rem' },
    },
  ]
}

export function BudgetLine({ text }: { text: string }) {
  return <p className="tw:mt-2 tw:text-xs tw:text-muted-foreground">{text}</p>
}
