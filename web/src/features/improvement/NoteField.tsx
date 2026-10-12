import { FormGroup, Label, Textarea } from '@keboola/design'

export function NoteField({
  id,
  label,
  value,
  onChange,
  disabled,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <Textarea
        id={id}
        value={value}
        onValueChange={onChange}
        maxLength={2000}
        disabled={disabled}
      />
    </FormGroup>
  )
}
