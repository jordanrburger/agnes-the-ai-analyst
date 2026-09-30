import { Button } from '@keboola/design'
import { useEffect, useId, type ReactNode } from 'react'

export interface ConfirmActionProps {
  open: boolean
  title: string
  body?: ReactNode
  confirmLabel: string
  busyLabel?: string
  busy: boolean
  tone?: 'danger' | 'primary'
  onCancel: () => void
  onConfirm: () => void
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
  confirmLabel,
  busyLabel,
  busy,
  tone = 'danger',
  onCancel,
  onConfirm,
}: ConfirmActionProps) {
  const titleId = useId()
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onCancel])
  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div className="modal-card">
        <h3 id={titleId}>{title}</h3>
        {body && <p className="sub">{body}</p>}
        <div className="modal-actions">
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={tone === 'danger' ? 'danger' : 'primary'}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy && busyLabel ? busyLabel : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}
