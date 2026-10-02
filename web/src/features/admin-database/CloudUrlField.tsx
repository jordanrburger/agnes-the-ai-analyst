import { FormGroup, Label } from '@keboola/design'

export interface CloudUrlFieldProps {
  id: string
  value: string
  onChange: (value: string) => void
}

export function CloudUrlField({ id, value, onChange }: CloudUrlFieldProps) {
  return (
    <FormGroup>
      <Label htmlFor={id}>Cloud Postgres connection URL</Label>
      <FormGroup.TextInput
        id={id}
        value={value}
        onValueChange={onChange}
        autoComplete="off"
        placeholder="postgresql://user:password@host:5432/dbname"
      />
    </FormGroup>
  )
}
