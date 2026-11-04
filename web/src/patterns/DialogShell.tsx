import { FormGroup, Modal } from '@keboola/design'
import { useRef, type ReactNode } from 'react'

export function DialogHost({ children }: { host?: HTMLElement | null; children: ReactNode }) {
  return <>{children}</>
}

export function dialogOpener(): HTMLElement | null {
  const active = document.activeElement
  if (!(active instanceof HTMLElement)) return null
  const menu = active.closest('[role="menu"]')?.getAttribute('aria-labelledby')
  return (menu && document.getElementById(menu)) || active
}

export function useDialogOpenerFocus() {
  const opener = useRef<HTMLElement | null>(null)
  return {
    onOpenAutoFocus: () => {
      opener.current = dialogOpener()
    },
    onCloseAutoFocus: (event: Event) => {
      const target = opener.current
      opener.current = null
      if (!target?.isConnected) return
      event.preventDefault()
      target.focus()
    },
  }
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
  size?: 'small' | 'large' | 'wide'
  handOff?: (() => void) | null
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
  size = 'small',
  handOff,
}: DialogShellProps) {
  const content = useRef<HTMLDivElement | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const plainBody = typeof body === 'string' || typeof body === 'number'
  return (
    <Modal open={open} onOpenChange={(next) => !next && onDismiss()}>
      <Modal.Content
        size={size === 'wide' ? 'large' : size}
        className={
          size === 'wide'
            ? 'dialog-shell--large dialog-shell--wide'
            : size === 'large'
              ? 'dialog-shell--large'
              : undefined
        }
        ref={content}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          opener.current = dialogOpener()
          const field = initialFocusId ? document.getElementById(initialFocusId) : null
          ;(field ?? content.current?.querySelector<HTMLElement>('.modal-actions button'))?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          if (handOff) handOff()
          else if (opener.current?.isConnected) opener.current.focus()
          opener.current = null
        }}
      >
        <Modal.Header description={plainBody ? body : undefined}>{title}</Modal.Header>
        {(children || (body && !plainBody) || error) && (
          <Modal.Body>
            <div className="tw:flex tw:flex-col tw:gap-3">
              {body && !plainBody && <div className="tw:text-sm">{body}</div>}
              {children}
              {error && (
                <FormGroup>
                  <FormGroup.Error role="alert">{error}</FormGroup.Error>
                </FormGroup>
              )}
            </div>
          </Modal.Body>
        )}
        <Modal.Footer className="modal-actions">{actions}</Modal.Footer>
      </Modal.Content>
    </Modal>
  )
}
