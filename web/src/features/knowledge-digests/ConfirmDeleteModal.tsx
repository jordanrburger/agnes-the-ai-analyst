import { useEffect } from 'react'

interface Props {
  open: boolean
  title: string
  deleting: boolean
  onClose: () => void
  onConfirm: () => void
}

export function ConfirmDeleteModal({ open, title, deleting, onClose, onConfirm }: Props) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])
  // Backdrop click dismisses, exactly as the legacy page's global handler does
  // (`if (e.target === el) el.classList.remove("is-open")`) — a click that lands
  // on the card itself must not close the modal.
  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      id="confirm-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div className="modal-card">
        <h3 id="confirm-title">Delete digest?</h3>
        <p
          className="sub"
          id="confirm-text"
        >{`Remove "${title}"? Any resource grants for it will also be removed.`}</p>
        <div className="modal-actions">
          <button
            type="button"
            className="btn btn-secondary"
            data-close-modal="confirm-modal"
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            id="confirm-ok-btn"
            disabled={deleting}
            onClick={onConfirm}
          >
            Delete
          </button>
        </div>
      </div>
    </div>
  )
}
