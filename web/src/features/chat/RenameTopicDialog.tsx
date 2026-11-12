import { Button, FormGroup, HelpBlock, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'

export const RenameTopicDialog = ({
  open,
  title,
  onRename,
  onClose,
}: {
  open: boolean
  title: string
  onRename: (title: string) => void
  onClose: () => void
}) => {
  const [value, setValue] = useState(title)
  const next = value.trim()
  return (
    <DialogShell
      open={open}
      title="Rename topic"
      onDismiss={onClose}
      initialFocusId="chat-topic-title"
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabledReason={
              !next ? 'Enter a name.' : next === title ? 'Enter a different name.' : undefined
            }
            onClick={() => {
              onRename(next)
              onClose()
            }}
          >
            Rename
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="chat-topic-title">Topic title</Label>
        <TextInput id="chat-topic-title" value={value} onValueChange={setValue} />
        <HelpBlock>This is the name shown under the agent in the sidebar.</HelpBlock>
      </FormGroup>
    </DialogShell>
  )
}
