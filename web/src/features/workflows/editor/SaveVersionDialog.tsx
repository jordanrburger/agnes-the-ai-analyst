import { Button } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../../patterns/DialogShell'
import { useFormSections, type FormValues } from '../../../patterns/FormPage'
import { otherChangesText } from '../activationCopy'
import type { EditPreview } from '../types'
import { titleOf, type Titles } from './ops'

const NOTE_LIMIT = 500

const STEP_VERBS: Record<string, string> = {
  added: 'New step',
  removed: 'Removed step',
  changed: 'Changed step',
}

export function changeLines(changes: EditPreview['changes'], titles: Titles): string[] {
  const lines = changes.steps.map(
    (item) => `${STEP_VERBS[item.change] ?? 'Changed step'}: ${titleOf(titles, item.name)}`,
  )
  if (changes.other.length > 0) lines.push(otherChangesText(changes.other))
  return lines
}

export function SaveVersionDialog({
  base,
  changes,
  titles,
  canActivate,
  destinationChanged,
  saving,
  error,
  onCancel,
  onSave,
}: {
  base: number
  changes: EditPreview['changes']
  titles: Titles
  canActivate: boolean
  destinationChanged: boolean
  saving: boolean
  error?: string
  onCancel: () => void
  onSave: (note: string) => void
}) {
  const forms = useFormSections()
  const [note, setNote] = useState('')
  const lines = changeLines(changes, titles)
  const tooLong = Array.from(note.trim()).length > NOTE_LIMIT
  return (
    <DialogShell
      open
      title="Save as a new version"
      onDismiss={onCancel}
      dirty={note.trim() !== ''}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Keep editing
          </Button>
          <Button
            type="button"
            disabledReason={
              saving
                ? 'Saving the new version…'
                : tooLong
                  ? `Shorten the note to ${NOTE_LIMIT} characters.`
                  : undefined
            }
            onClick={() => onSave(note.trim())}
          >
            {saving ? 'Saving…' : 'Save as a new version'}
          </Button>
        </>
      }
    >
      <p>{`Saving adds a version after version ${base} with these changes:`}</p>
      <ul>
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {forms.body(
        {
          id: 'workflow-version-note',
          title: 'Version note',
          fields: [
            {
              kind: 'multiline',
              name: 'note',
              label: 'Version note (optional)',
              help: 'A short note kept with the version, such as why you changed it.',
              maxLength: NOTE_LIMIT,
              minRows: 2,
            },
          ],
          values: { note: '' },
          hideSubmit: true,
          onValuesChange: (values: FormValues) =>
            setNote(typeof values.note === 'string' ? values.note : ''),
          onSubmit: async () => {},
        },
        'workflow-version-note',
      )}
      <p>
        {canActivate
          ? 'Nothing runs until you activate the new version.'
          : 'Nothing runs until the owner activates the new version.'}
      </p>
      {destinationChanged ? (
        <p>
          {canActivate
            ? 'You changed where data goes, so you confirm the destination again when you activate it.'
            : 'You changed where data goes, so the owner confirms the destination again when activating it.'}
        </p>
      ) : null}
    </DialogShell>
  )
}
