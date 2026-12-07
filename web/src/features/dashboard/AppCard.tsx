import { MetricTile } from '../../patterns/MetricTile'
import type { AppCandidate } from './api'
import { tileView } from './tileView'

export function AppCard({
  candidate,
  pressed,
  busy,
  disabled,
  onToggle,
}: {
  candidate: AppCandidate
  pressed: boolean
  busy: boolean
  disabled: boolean
  onToggle: () => void
}) {
  const known = candidate.last_value ? tileView(candidate.last_value) : undefined
  const note = candidate.history ? `${candidate.description} Shows history.` : candidate.description
  return (
    <div className="metric-gallery__cell">
      <MetricTile
        label={candidate.label}
        state={known?.state.kind === 'ready' ? known.state : { kind: 'ready', value: '—', note }}
        updated={candidate.last_value?.refreshed_at}
        source={candidate.app_name}
        select={{ pressed, onToggle, busy, disabled: disabled && !pressed }}
      />
    </div>
  )
}
