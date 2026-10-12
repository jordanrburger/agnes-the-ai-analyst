import { Button } from '@keboola/design'

export function NoMatchingSchedules({ onClear }: { onClear: () => void }) {
  return (
    <>
      <div className="big">No schedules match these filters</div>
      <div>
        <Button size="small" variant="secondary" onClick={onClear}>
          Clear filters
        </Button>
      </div>
    </>
  )
}
