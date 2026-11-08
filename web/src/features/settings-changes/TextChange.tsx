import type { ReactNode } from 'react'
import { DIFF_ADDED_STYLE, DIFF_REMOVED_STYLE, type DiffLine } from '../../patterns/lineDiff'
import { ChangeValue } from './ChangeValue'
import { type TextPiece, textChanges } from './textPieces'

const marked = (part: DiffLine, key: number): ReactNode => {
  if (part.kind === 'same') return part.text
  return part.kind === 'added' ? (
    <ins key={key} style={DIFF_ADDED_STYLE}>
      {part.text}
    </ins>
  ) : (
    <del key={key} style={DIFF_REMOVED_STYLE}>
      {part.text}
    </del>
  )
}

const pieceContent = (piece: TextPiece): ReactNode => {
  if (piece.kind === 'gap') return <span className="tw:text-muted-foreground">…</span>
  if (piece.kind === 'edited') return piece.parts.map(marked)
  return marked(piece, 0)
}

export function TextChange({
  label,
  before,
  after,
}: {
  label: string
  before: string
  after: string
}) {
  const pieces = textChanges(before, after)
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
      <span className="tw:font-semibold">{label}:</span>
      {pieces === null ? (
        <ChangeValue value={after} />
      ) : pieces.length === 0 ? (
        <span className="tw:text-muted-foreground">Only blank lines or spacing changed.</span>
      ) : (
        pieces.map((piece, n) => (
          <p key={n} className="tw:m-0 tw:whitespace-pre-wrap">
            {pieceContent(piece)}
          </p>
        ))
      )}
    </div>
  )
}
