import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { ConfirmAction, CopyValue, DialogShell } from '../../patterns'

export type ViewerDialog =
  | { kind: 'rename' }
  | { kind: 'password' }
  | { kind: 'confirm'; action: ConfirmKind }
  | { kind: 'passage-link'; url: string }
  | null

export type ConfirmKind = 'trash' | 'restore' | 'purge' | 'rotate' | 'clear-password' | 'discard'

const CONFIRM: Record<
  ConfirmKind,
  { title: string; body: string; label: string; busy: string; tone: 'danger' | 'primary' }
> = {
  trash: {
    title: 'Move to trash?',
    body: 'It stops being reachable at its link until restored.',
    label: 'Move to trash',
    busy: 'Moving…',
    tone: 'danger',
  },
  restore: {
    title: 'Restore this artifact?',
    body: 'It becomes reachable at its link again.',
    label: 'Restore',
    busy: 'Restoring…',
    tone: 'primary',
  },
  purge: {
    title: 'Purge permanently?',
    body: 'Every version, blob and comment is deleted. This cannot be undone.',
    label: 'Purge permanently',
    busy: 'Purging…',
    tone: 'danger',
  },
  rotate: {
    title: 'Reset the link?',
    body: 'The old link stops working immediately. Anyone who needs the new one has to be told.',
    label: 'Reset link',
    busy: 'Resetting…',
    tone: 'danger',
  },
  discard: {
    title: 'Discard your unpublished changes?',
    body: 'Your edits in the editor are deleted. Published versions are not affected.',
    label: 'Discard',
    busy: 'Discarding…',
    tone: 'danger',
  },
  'clear-password': {
    title: 'Clear the password?',
    body: 'The link becomes readable without one.',
    label: 'Clear password',
    busy: 'Clearing…',
    tone: 'danger',
  },
}

export function ConfirmDialog({
  action,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  action: ConfirmKind
  busy: boolean
  error?: string
  onCancel: () => void
  onConfirm: () => void
}) {
  const c = CONFIRM[action]
  return (
    <ConfirmAction
      open
      title={c.title}
      body={c.body}
      confirmLabel={c.label}
      busyLabel={c.busy}
      busy={busy}
      tone={c.tone}
      error={error}
      onCancel={onCancel}
      onConfirm={onConfirm}
    />
  )
}

export function TextDialog({
  title,
  label,
  initial = '',
  password = false,
  submitLabel,
  busy,
  error,
  onCancel,
  onSubmit,
}: {
  title: string
  label: string
  initial?: string
  password?: boolean
  submitLabel: string
  busy: boolean
  error?: string
  onCancel: () => void
  onSubmit: (value: string) => void
}) {
  const id = useId()
  const [value, setValue] = useState(initial)
  const ready = value.trim() !== '' && value.trim() !== initial.trim()
  return (
    <DialogShell
      open
      title={title}
      initialFocusId={id}
      error={error}
      onDismiss={busy ? () => undefined : onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={
              ready ? undefined : value.trim() ? 'Nothing changed yet.' : 'Type a value first.'
            }
            onClick={() => onSubmit(password ? value : value.trim())}
          >
            {busy ? 'Saving…' : submitLabel}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={id}>{label}</Label>
        <TextInput
          id={id}
          type={password ? 'password' : 'text'}
          autoComplete={password ? 'new-password' : 'off'}
          value={value}
          onValueChange={setValue}
        />
      </FormGroup>
    </DialogShell>
  )
}

export function PassageLinkDialog({ url, onClose }: { url: string; onClose: () => void }) {
  return (
    <DialogShell
      open
      title="Copy the link yourself"
      body="Your browser blocked the clipboard, so the link to the selected passage is here to copy."
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <CopyValue label="Link to the passage" value={url} copiedLabel="Link copied" />
    </DialogShell>
  )
}
