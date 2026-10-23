import { RunCard } from '../agent-conversation/RunCard'
import type { RunCardView } from './useRunCards'

export const RunCardSlot = ({ view }: { view: RunCardView }) => (
  <div
    data-run-ids={view.entry.runIds.join(' ')}
    data-run-card={view.entry.type}
    style={view.pulsing ? { outline: '2px solid currentColor', outlineOffset: 4 } : undefined}
  >
    <RunCard card={view.card} on={view.handlers} />
  </div>
)
