import { runReadingOn } from '../../patterns/runReading'
import { RunCard } from '../agent-conversation/RunCard'
import type { RunCardView } from './useRunCards'

export const RunCardSlot = ({ view }: { view: RunCardView }) => {
  const reading = runReadingOn()
  return (
    <div
      data-run-ids={view.entry.runIds.join(' ')}
      data-run-card={view.entry.type}
      data-pulsing={view.pulsing || undefined}
      data-reading={reading || undefined}
      className="run-card-slot"
      style={
        view.pulsing && !reading
          ? { outline: '2px solid currentColor', outlineOffset: 4 }
          : undefined
      }
    >
      <RunCard card={view.card} on={view.handlers} reveal={view.pulsing} />
    </div>
  )
}
