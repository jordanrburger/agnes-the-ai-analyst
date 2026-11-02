import { formatDuration, turnTitle, type TranscriptTurn } from './transcript'

export interface TranscriptTimelineProps {
  turns: readonly TranscriptTurn[]
  onPick: (turn: TranscriptTurn) => void
}

const segmentLabel = (turn: TranscriptTurn) =>
  [
    turnTitle(turn),
    turn.wallMs > 0 ? formatDuration(turn.wallMs) : null,
    turn.errorCount ? `${turn.errorCount} ${turn.errorCount === 1 ? 'error' : 'errors'}` : null,
  ]
    .filter(Boolean)
    .join(' · ')

export function TranscriptTimeline({ turns, onPick }: TranscriptTimelineProps) {
  if (turns.length < 2) return null
  const timed = turns.some((t) => t.wallMs > 0)
  return (
    <div className="transcript__timeline" role="group" aria-label="Turns">
      {turns.map((turn) => (
        <button
          key={turn.key}
          type="button"
          className="transcript__timeline-seg"
          data-error={turn.errorCount > 0 ? 'true' : undefined}
          style={{ flexGrow: timed ? Math.max(turn.wallMs, 1) : 1 }}
          title={segmentLabel(turn)}
          aria-label={segmentLabel(turn)}
          onClick={() => onPick(turn)}
        />
      ))}
    </div>
  )
}
