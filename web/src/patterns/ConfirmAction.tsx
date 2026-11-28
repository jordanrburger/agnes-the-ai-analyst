import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { DialogShell } from './DialogShell'

export interface ConfirmActionProps {
  open: boolean
  title: string
  body?: ReactNode
  children?: ReactNode
  confirmLabel: string
  cancelLabel?: string
  busyLabel?: string
  busy: boolean
  confirmDisabled?: boolean
  confirmDisabledReason?: string
  tone?: 'danger' | 'primary'
  onCancel: () => void
  onConfirm: () => void
  /** Id of the field to focus when the dialog opens (default: Cancel). */
  initialFocusId?: string
  error?: string
}

export function ConfirmAction({
  open,
  title,
  body,
  children,
  confirmLabel,
  cancelLabel = 'Cancel',
  busyLabel,
  busy,
  confirmDisabled = false,
  confirmDisabledReason,
  tone = 'danger',
  onCancel,
  onConfirm,
  initialFocusId,
  error,
}: ConfirmActionProps) {
  return (
    <DialogShell
      open={open}
      title={title}
      body={body}
      onDismiss={onCancel}
      initialFocusId={initialFocusId}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={tone === 'danger' ? 'danger' : 'primary'}
            disabled={busy || confirmDisabled}
            disabledReason={!busy && confirmDisabled ? confirmDisabledReason : undefined}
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
