import { Button, FormGroup, Modal } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'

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

let seenBootstrap: string | null = null
let guardOn = false

export function unsavedChangesGuardOn(): boolean {
  if (typeof document === 'undefined') return false
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (text === seenBootstrap) return guardOn
  seenBootstrap = text
  try {
    const parsed = text
      ? (JSON.parse(text) as { switches?: { unsaved_changes_guard?: unknown } })
      : null
    guardOn = parsed?.switches?.unsaved_changes_guard === true
  } catch {
    guardOn = false
  }
  return guardOn
}

const NOT_TYPED = new Set([
  'search',
  'checkbox',
  'radio',
  'button',
  'submit',
  'reset',
  'file',
  'range',
  'color',
  'hidden',
])

function typedInto(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.closest('[role="search"], [role="searchbox"]')) return false
  if (target instanceof HTMLTextAreaElement) return true
  if (target instanceof HTMLInputElement) return !NOT_TYPED.has(target.type)
  return target.isContentEditable
}

interface SurfaceEvent {
  target: EventTarget | null
  currentTarget: EventTarget | null
}

function ownEvent(event: SurfaceEvent): boolean {
  return (
    event.currentTarget instanceof Node &&
    event.target instanceof Node &&
    event.currentTarget.contains(event.target)
  )
}

export interface DiscardGuard {
  asking: boolean
  touch: (event: SurfaceEvent) => void
  settle: (event: SurfaceEvent) => void
  dismiss: (close: () => void) => void
  prompt: ReactNode
}

export function useDiscardGuard({
  open,
  dirty = false,
}: {
  open: boolean
  dirty?: boolean
}): DiscardGuard {
  const on = unsavedChangesGuardOn()
  const [touched, setTouched] = useState(false)
  const [pending, setPending] = useState<{ close: () => void } | null>(null)
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    setTouched(false)
    setPending(null)
  }
  const unsaved = on && open && (dirty || touched)
  useEffect(() => {
    if (!unsaved) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [unsaved])
  return {
    asking: pending !== null,
    touch: (event) => {
      if (on && open && !touched && ownEvent(event) && typedInto(event.target)) setTouched(true)
    },
    settle: (event) => {
      if (touched && ownEvent(event)) setTouched(false)
    },
    dismiss: (close) => {
      if (unsaved) setPending({ close })
      else close()
    },
    prompt: pending ? (
      <DialogShell
        open
        title="Discard unsaved changes?"
        body="What you typed here will be lost."
        onDismiss={() => setPending(null)}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={() => setPending(null)}>
              Keep editing
            </Button>
            <Button
              type="button"
              variant="danger"
              onClick={() => {
                setPending(null)
                setTouched(false)
                pending.close()
              }}
            >
              Discard
            </Button>
          </>
        }
      />
    ) : null,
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
  dirty?: boolean
  onEscape?: () => boolean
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
  dirty,
  onEscape,
}: DialogShellProps) {
  const guard = useDiscardGuard({ open, dirty })
  const content = useRef<HTMLDivElement | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const plainBody = typeof body === 'string' || typeof body === 'number'
  return (
    <>
      <Modal open={open} onOpenChange={(next) => !next && guard.dismiss(onDismiss)}>
        <Modal.Content
          size={size === 'wide' ? 'large' : size}
          className={
            size === 'wide'
              ? 'dialog-shell dialog-shell--large dialog-shell--wide'
              : size === 'large'
                ? 'dialog-shell dialog-shell--large'
                : 'dialog-shell'
          }
          ref={content}
          onInputCapture={guard.touch}
          onEscapeKeyDown={(event) => {
            if (onEscape?.()) event.preventDefault()
          }}
          onSubmitCapture={guard.settle}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            opener.current = dialogOpener()
            const field = initialFocusId ? document.getElementById(initialFocusId) : null
            ;(
              field ??
              content.current?.querySelector<HTMLElement>('.modal-actions button') ??
              content.current?.querySelector<HTMLElement>('button')
            )?.focus()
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
          {actions != null && (
            <Modal.Footer className="modal-actions" onClickCapture={guard.settle}>
              {actions}
            </Modal.Footer>
          )}
        </Modal.Content>
      </Modal>
      {guard.prompt}
    </>
  )
}
