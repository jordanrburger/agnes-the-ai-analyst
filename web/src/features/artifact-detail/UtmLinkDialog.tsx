import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { CopyValue, DialogShell, Note } from '../../patterns'
import { UTM_FIELDS, UTM_MAX, utmLinkProblem, utmLinkUrl, type UtmField } from './visits'

const LABELS: Record<UtmField, string> = {
  source: 'Source',
  medium: 'Medium',
  campaign: 'Campaign',
  content: 'Content',
  term: 'Term',
}

export interface UtmLinkDialogProps {
  open: boolean
  publicUrl: string
  onClose: () => void
}

export function UtmLinkDialog({ open, publicUrl, onClose }: UtmLinkDialogProps) {
  const prefix = useId()
  const [values, setValues] = useState<Partial<Record<UtmField, string>>>({})
  const problem = utmLinkProblem(values)
  return (
    <DialogShell
      open={open}
      title="Create tracked link"
      body="Add a label to the public link to see which channel each visit came through, like a newsletter or a post."
      initialFocusId={`${prefix}-source`}
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      {UTM_FIELDS.map((field) => (
        <FormGroup key={field}>
          <Label htmlFor={`${prefix}-${field}`}>{LABELS[field]}</Label>
          <TextInput
            id={`${prefix}-${field}`}
            value={values[field] ?? ''}
            maxLength={UTM_MAX}
            onValueChange={(value: string) =>
              setValues((current) => ({ ...current, [field]: value }))
            }
          />
          {field === 'content' && (
            <FormGroup.Help>
              Do not put an email address in the label; it is visible in the address.
            </FormGroup.Help>
          )}
        </FormGroup>
      ))}
      {problem ? (
        <Note tone="danger">{problem}</Note>
      ) : (
        <CopyValue label="Tracked link" value={utmLinkUrl(publicUrl, values)} />
      )}
    </DialogShell>
  )
}
