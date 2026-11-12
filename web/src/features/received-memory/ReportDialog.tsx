import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { ReceivedItem } from './api'

const NOTE_MAX = 2000

export interface ReportDialogProps {
  item: ReceivedItem | null
  busy: boolean
  onSubmit: (item: ReceivedItem, note: string) => void
  onDismiss: () => void
}

export function ReportDialog({ item, busy, onSubmit, onDismiss }: ReportDialogProps) {
  const [note, setNote] = useState('')

  useEffect(() => {
    setNote('')
  }, [item?.id])

  return (
    <DialogShell
      open={item !== null}
      title="Report a problem"
      onDismiss={onDismiss}
      initialFocusId="memory-report-note"
      actions={
        <>
          <Button type="button" variant="invisible" disabled={busy} onClick={onDismiss}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy}
            disabledReason={
              item === null
                ? 'Nothing to report.'
                : note.trim() === ''
                  ? 'Say what is wrong.'
                  : undefined
            }
            onClick={() => item && onSubmit(item, note.trim())}
          >
            Send to a reviewer
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="memory-report-note">What is wrong or missing in “{item?.title}”</Label>
        <Textarea
          id="memory-report-note"
          value={note}
          onValueChange={setNote}
          maxLength={NOTE_MAX}
          disabled={busy}
        />
      </FormGroup>
    </DialogShell>
  )
}
