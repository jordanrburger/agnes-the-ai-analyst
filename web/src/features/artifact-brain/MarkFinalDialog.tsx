import { Button, Checkbox, FormGroup, Label, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { DESCRIPTION_MAX, type MarkFinalTarget } from './types'

export interface MarkFinalChoice {
  brain: boolean
  description: string
}

export function MarkFinalDialog({
  targets,
  pending,
  error,
  onConfirm,
  onCancel,
}: {
  targets: readonly MarkFinalTarget[]
  pending: boolean
  error: string | null
  onConfirm: (choice: MarkFinalChoice | null) => void
  onCancel: () => void
}) {
  const descriptionId = useId()
  const single = targets.length === 1 ? (targets[0] ?? null) : null
  const addable = targets.filter((t) => t.canAddToBrain).length
  const anyCanAdd = addable > 0
  const brainOffered = targets.some((t) => t.brainAvailable)
  const [brain, setBrain] = useState(true)
  const [description, setDescription] = useState(single?.summary ?? '')
  const title = single ? `Mark “${single.title}” as final` : `Mark ${targets.length} as final`
  return (
    <DialogShell
      open
      title={title}
      error={error ?? undefined}
      onDismiss={() => !pending && onCancel()}
      dirty={single !== null && description !== (single.summary ?? '')}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={pending} onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={pending}
            onClick={() =>
              onConfirm(brainOffered ? { brain: anyCanAdd && brain, description } : null)
            }
          >
            {pending ? 'Marking…' : 'Mark as final'}
          </Button>
        </>
      }
    >
      {!brainOffered ? null : anyCanAdd ? (
        <Checkbox
          checked={brain}
          disabled={pending}
          onCheckedChange={(on) => setBrain(on === true)}
        >
          Add to the Brain
        </Checkbox>
      ) : (
        <p className="tw:m-0 tw:text-sm">
          {single
            ? 'Ask the owner to add it to the Brain.'
            : 'Only the owners can add these to the Brain.'}
        </p>
      )}
      {brainOffered && !single && anyCanAdd && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {addable} of {targets.length} can be added to the Brain.
        </p>
      )}
      {brainOffered && single && anyCanAdd && brain && (
        <FormGroup>
          <Label htmlFor={descriptionId}>What the Brain shows about it</Label>
          <Textarea
            id={descriptionId}
            value={description}
            maxLength={DESCRIPTION_MAX}
            minRows={3}
            disabled={pending}
            onValueChange={setDescription}
          />
        </FormGroup>
      )}
      {single && brainOffered && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Reaches: {single.reach}</p>
      )}
    </DialogShell>
  )
}
