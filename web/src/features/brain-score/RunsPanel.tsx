import { ActivityList, SidePanel, StateView } from '../../patterns'
import type { SetDetail } from './api'
import { runActivityItems } from './setView'

export interface RunsPanelProps {
  set: SetDetail
  selectedRunId?: string
  onPick: (runId: string) => void
  onClose: () => void
}

export function RunsPanel({ set, selectedRunId, onPick, onClose }: RunsPanelProps) {
  return (
    <SidePanel open onOpenChange={(next) => !next && onClose()} title="Runs">
      {set.runs.length === 0 ? (
        <StateView state="empty" message="No runs yet" />
      ) : (
        <ActivityList
          label="Runs"
          layout="compact"
          items={runActivityItems(set.runs, new Date(), selectedRunId, onPick)}
        />
      )}
    </SidePanel>
  )
}
