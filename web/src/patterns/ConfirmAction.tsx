import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { DialogShell } from './DialogShell'

export interface ConfirmActionProps {
  open: boolean
  title: string
  body?: ReactNode
  children?: ReactNode
  confirmLabel: string
  busyLabel?: string
  busy: boolean
  confirmDisabled?: boolean
  tone?: 'danger' | 'primary'
  onCancel: () => void
  onConfirm: () => void
  /** Id of the field to focus when the dialog opens (default: Cancel). */
  initialFocusId?: string
}

/** `ConfirmDeleteModal` generalised: `modal-backdrop`/`is-open`, `role="dialog"`,
    `modal-card`, `modal-actions` — the same markup every admin confirm dialog
    in the Jinja app already renders. Stays mounted regardless of `open` (only
    the `is-open` class toggles), so a caller can keep a request racing against
    a dismissed dialog without the dialog itself disappearing from the DOM. */
export function ConfirmAction({
  open,
  title,
  body,
  children,
  confirmLabel,
  busyLabel,
  busy,
  confirmDisabled = false,
  tone = 'danger',
  onCancel,
  onConfirm,
  initialFocusId,
}: ConfirmActionProps) {
  return (
    <DialogShell
      open={open}
      title={title}
      body={body}
      onDismiss={onCancel}
      initialFocusId={initialFocusId}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={tone === 'danger' ? 'danger' : 'primary'}
            disabled={busy || confirmDisabled}
            onClick={onConfirm}
          >
            {busy && busyLabel ? busyLabel : confirmLabel}
          </Button>
        </>
      }
    >
      {children}
    </DialogShell>
  )
}
