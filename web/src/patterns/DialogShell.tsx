import { FormGroup } from '@keboola/design'
import { createContext, useContext, useEffect, useId, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

const DialogHostContext = createContext<HTMLElement | null>(null)

export function DialogHost({ host, children }: { host: HTMLElement | null; children: ReactNode }) {
  return <DialogHostContext.Provider value={host}>{children}</DialogHostContext.Provider>
}

export interface DialogShellProps {
  open: boolean
  title: string
  body?: ReactNode
  children?: ReactNode
  actions: ReactNode
  onDismiss: () => void
  /** Id of the field to focus when the dialog opens (default: the first action button). */
  initialFocusId?: string
  error?: string
}

export function DialogShell({
  open,
  title,
  body,
  children,
  actions,
  onDismiss,
  initialFocusId,
  error,
}: DialogShellProps) {
  const titleId = useId()
  const card = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!open) return
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const field = initialFocusId ? document.getElementById(initialFocusId) : null
    ;(field ?? card.current?.querySelector<HTMLElement>('.modal-actions button'))?.focus()
    return () => {
      if (opener?.isConnected) opener.focus()
    }
  }, [open, initialFocusId])
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onDismiss()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onDismiss])
  const host = useContext(DialogHostContext)
  const node = (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => e.target === e.currentTarget && onDismiss()}
    >
      <div className="modal-card" ref={card}>
        <h3 id={titleId}>{title}</h3>
        {body && <p className="sub">{body}</p>}
        {children && <div className="tw:flex tw:flex-col tw:gap-3">{children}</div>}
        {error && (
          <FormGroup>
            <FormGroup.Error role="alert">{error}</FormGroup.Error>
          </FormGroup>
        )}
        <div className="modal-actions">{actions}</div>
      </div>
    </div>
  )
  return host ? createPortal(node, host) : node
}
