import { Segmented } from '../../patterns'
import type { LaneMode } from './runLanes'

export function LaneSwitch({
  mode,
  onPick,
  unsupported,
}: {
  mode: LaneMode
  onPick: (mode: LaneMode) => void
  unsupported: boolean
}) {
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <span className="tw:text-xs tw:text-muted-foreground" aria-hidden>
        Lanes
      </span>
      <Segmented
        type="single"
        size="small"
        aria-label="Lanes"
        value={mode}
        onValueChange={(next: string) => next && onPick(next as LaneMode)}
      >
        <Segmented.Item value="who">By who</Segmented.Item>
        <Segmented.Item value="kind">By kind</Segmented.Item>
        <Segmented.Item value="none">No lanes</Segmented.Item>
      </Segmented>
      {unsupported && (
        <span className="tw:text-xs tw:text-muted-foreground">
          Lanes are not drawn for workflows with loops or branches yet.
        </span>
      )}
    </div>
  )
}
