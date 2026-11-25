import { RunCard } from '../agent-conversation/RunCard'
import type { RunCardView } from './useRunCards'

export const RunCardSlot = ({ view }: { view: RunCardView }) => (
  <div
    data-run-ids={view.entry.runIds.join(' ')}
    data-run-card={view.entry.type}
    data-pulsing={view.pulsing || undefined}
    data-reading
    className="run-card-slot"
  >
    <RunCard card={view.card} on={view.handlers} reveal={view.pulsing} />
  </div>
)
