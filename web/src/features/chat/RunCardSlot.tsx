import type { ApiClient } from '../../api/client'
import { RunCard } from '../agent-conversation/RunCard'
import type { RunCardView } from './useRunCards'

export const RunCardSlot = ({ view, api }: { view: RunCardView; api?: ApiClient }) => (
  <div
    data-run-ids={view.entry.runIds.join(' ')}
    data-run-card={view.entry.type}
    data-pulsing={view.pulsing || undefined}
    data-reading
    className="run-card-slot"
  >
    <RunCard api={api} card={view.card} on={view.handlers} reveal={view.pulsing} />
  </div>
)
