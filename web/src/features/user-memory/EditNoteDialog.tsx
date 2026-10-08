import { Textarea } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'

export interface EditNoteDialogProps {
  initial: string
  busy: boolean
  onCancel: () => void
  onSave: (content: string) => void
}

export function EditNoteDialog({ initial, busy, onCancel, onSave }: EditNoteDialogProps) {
  const [draft, setDraft] = useState(initial)
  const text = draft.trim()
  return (
    <ConfirmAction
      open
      title="Edit note"
      tone="primary"
      confirmLabel="Save changes"
      busyLabel="Saving…"
      busy={busy}
      confirmDisabled={text === '' || text === initial.trim()}
      onCancel={onCancel}
      onConfirm={() => onSave(text)}
    >
      <Textarea
        aria-label="Note text"
        value={draft}
        onValueChange={setDraft}
        minRows={3}
        maxRows={10}
      />
    </ConfirmAction>
  )
}
