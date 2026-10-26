import { FormGroup, Label, TextInput, Textarea } from '@keboola/design'

export interface ProposalFieldsProps {
  title: string
  statement: string
  disabled: boolean
  onTitleChange: (title: string) => void
  onStatementChange: (statement: string) => void
}

export function ProposalFields({
  title,
  statement,
  disabled,
  onTitleChange,
  onStatementChange,
}: ProposalFieldsProps) {
  return (
    <>
      <FormGroup>
        <Label htmlFor="imp-title">Title</Label>
        <TextInput
          id="imp-title"
          value={title}
          maxLength={200}
          disabled={disabled}
          onValueChange={onTitleChange}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="imp-statement">Statement</Label>
        <Textarea
          id="imp-statement"
          value={statement}
          onValueChange={onStatementChange}
          maxLength={4000}
          disabled={disabled}
        />
      </FormGroup>
    </>
  )
}
