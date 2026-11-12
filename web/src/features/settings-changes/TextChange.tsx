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
  const heading = <span className="tw:font-semibold">{label}: </span>
  return (
    <div className="tw:flex tw:flex-col tw:gap-0.5 tw:text-sm">
      {pieces === null ? (
        <p className="tw:m-0">
          {heading}
          <ChangeValue value={after} />
        </p>
      ) : pieces.length === 0 ? (
        <p className="tw:m-0">
          {heading}
          <span className="tw:text-muted-foreground">Only blank lines or spacing changed.</span>
        </p>
      ) : (
        pieces.map((piece, n) => (
          <p key={n} className="tw:m-0 tw:whitespace-pre-wrap">
            {n === 0 && heading}
            {pieceContent(piece)}
          </p>
        ))
      )}
    </div>
  )
}
