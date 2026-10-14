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
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <Select
        aria-label="Connection"
        sizing="small"
        className="tw:min-w-56"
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
