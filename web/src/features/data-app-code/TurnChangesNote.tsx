import { Note, pluralize } from '../../patterns'
import type { TurnChanges } from './useTurnChanges'

export function TurnChangesNote({
  turn,
  canUndo,
  onReview,
}: {
  turn: TurnChanges
  canUndo: boolean
  onReview: () => void
}) {
  const { last, kept, undoing } = turn
  return (
    <>
      {kept.map((path) => (
        <Note key={path} tone="neutral">
          Kept {path}: it changed after Agnes&apos;s turn
        </Note>
      ))}
      {last ? (
        <Note
          tone="neutral"
          actions={
            undoing
              ? []
              : [
                  { label: 'Review changes', onClick: onReview },
                  ...(canUndo
                    ? [{ label: 'Undo', onClick: () => void turn.undo().catch(() => undefined) }]
                    : []),
                ]
          }
        >
          {undoing
            ? "Undoing Agnes's last turn"
            : `Agnes changed ${pluralize(last.files.length, 'file')} in her last turn`}
        </Note>
      ) : null}
    </>
  )
}
