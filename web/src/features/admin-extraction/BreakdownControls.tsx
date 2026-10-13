import { FormGroup, Label, Select, type SelectItem } from '@keboola/design'

interface Props {
  connections: SelectItem[]
  connection: string | null
  since: string
  until: string
  onChange: (patch: { connection?: string; since?: string; until?: string }) => void
}

export function BreakdownControls({ connections, connection, since, until, onChange }: Props) {
  return (
    <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-3">
      <FormGroup>
        <Label htmlFor="extraction-connection">Connection</Label>
        <Select
          id="extraction-connection"
          aria-label="Connection"
          sizing="small"
          items={connections}
          value={connection ?? undefined}
          onValueChange={(value) => onChange({ connection: value })}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="extraction-since">Since</Label>
        <FormGroup.TextInput
          id="extraction-since"
          type="date"
          value={since}
          onValueChange={(value) => onChange({ since: value })}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="extraction-until">Until</Label>
        <FormGroup.TextInput
          id="extraction-until"
          type="date"
          value={until}
          onValueChange={(value) => onChange({ until: value })}
        />
      </FormGroup>
    </div>
  )
}
