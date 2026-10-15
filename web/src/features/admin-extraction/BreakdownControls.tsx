import { Select, type SelectItem } from '@keboola/design'
import { DateRangeFilter } from '../../patterns'

interface Props {
  connections: SelectItem[]
  connection: string | null
  since: string
  until: string
  onChange: (patch: { connection?: string; since?: string; until?: string }) => void
}

export function BreakdownControls({ connections, connection, since, until, onChange }: Props) {
  return (
    <div className="tw:grid tw:w-full tw:grid-cols-[1fr_auto] tw:items-center tw:gap-2 tw:sm:w-80">
      <Select
        aria-label="Connection"
        className="tw:min-w-0 tw:whitespace-nowrap"
        placeholder={connections.length ? 'Choose a connection…' : 'No connections'}
        disabled={connections.length === 0}
        items={connections}
        value={connection ?? undefined}
        onValueChange={(value) => onChange({ connection: value })}
      />
      <DateRangeFilter value={{ since, until }} onChange={onChange} />
    </div>
  )
}
