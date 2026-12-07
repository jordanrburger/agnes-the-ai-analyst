import { ActivityList, SidePanel, StateView } from '../../patterns'
import type { SetDetail } from './api'
import { runActivityItems } from './setView'

const LISTED_RUNS = 20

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
        <div className="tw:flex tw:flex-col tw:gap-3">
          <ActivityList
            search={{
              debt: 'Lists the newest runs of a set; the runs endpoint has no search, and older runs are only in the CLI.',
            }}
            label="Runs"
            layout="compact"
            items={runActivityItems(set.runs, new Date(), selectedRunId, onPick)}
          />
          {set.runs.length >= LISTED_RUNS && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Older runs are listed with <code>agnes brain-score runs list</code>.
            </p>
          )}
        </div>
      )}
    </SidePanel>
  )
}
