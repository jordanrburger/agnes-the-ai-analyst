import { createContext, useContext, useEffect, useId, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

const DialogHostContext = createContext<HTMLElement | null>(null)

/** Opt-in: inside another dialog (a design-system Modal), confirmations
 *  render into its top-level node rather than in place. In place they would
 *  sit inside the modal's scrolling body, which clips their backdrop to that
 *  body instead of covering the screen. Without a host, nothing changes. */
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
}

export function DialogShell({ open, title, body, children, actions, onDismiss }: DialogShellProps) {
  const titleId = useId()
  const card = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!open) return
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    card.current?.querySelector<HTMLElement>('.modal-actions button')?.focus()
    return () => {
      if (opener?.isConnected) opener.focus()
    }
  }, [open])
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
        <div className="modal-actions">{actions}</div>
      </div>
    </div>
  )
  return host ? createPortal(node, host) : node
}
