import { TextInput } from '@keboola/design'

export interface CloudUrlFieldProps {
  id: string
  value: string
  onChange: (value: string) => void
}

export function CloudUrlField({ id, value, onChange }: CloudUrlFieldProps) {
  return (
    <div className="db-migrate-url-field">
      <label htmlFor={id}>Cloud Postgres connection URL</label>
      <TextInput
        id={id}
        value={value}
        onValueChange={onChange}
        placeholder="postgresql://user:password@host:5432/dbname"
      />
    </div>
  )
}
