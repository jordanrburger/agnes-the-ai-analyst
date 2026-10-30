import { FormGroup, Label, TextInput } from '@keboola/design'

export function RenameField({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <>
      <FormGroup>
        <Label htmlFor="chat-rename">Conversation name</Label>
        <TextInput
          id="chat-rename"
          value={value}
          onValueChange={onChange}
          placeholder="Conversation name"
          autoComplete="off"
        />
      </FormGroup>
    </>
  )
}
