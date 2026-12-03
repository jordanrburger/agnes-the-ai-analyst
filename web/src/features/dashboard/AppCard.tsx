import { MetricTile } from '../../patterns/MetricTile'
import type { AppCandidate } from './api'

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
  return (
    <div className="metric-gallery__cell">
      <MetricTile
        label={candidate.label}
        state={{ kind: 'ready', value: '—', note: candidate.history ? `${candidate.description} Shows history.` : candidate.description }}
        source={candidate.app_name}
        select={{ pressed, onToggle, busy, disabled: disabled && !pressed }}
      />
    </div>
  )
}
