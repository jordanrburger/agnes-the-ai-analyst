import { useEffect, useRef, useState } from 'react'
import { Composer, type ComposerHandle } from './Composer'
import './AskPalette.css'

export interface AskPaletteProps {
  open: boolean
  onClose: () => void
  onSubmit: (text: string) => void
  fullChatHref?: string
}

export function AskPalette({ open, onClose, onSubmit, fullChatHref = '/chat' }: AskPaletteProps) {
  const dialog = useRef<HTMLDialogElement | null>(null)
  const composer = useRef<ComposerHandle | null>(null)
  const [value, setValue] = useState('')
  const [sending, setSending] = useState(false)

  useEffect(() => {
    const el = dialog.current
    if (!el) return
    if (open && !el.open) {
      el.showModal()
      composer.current?.focus()
    }
    if (!open && el.open) el.close()
  }, [open])

  return (
    <dialog
      ref={dialog}
      className="ask-palette"
      aria-label="Ask Agnes"
      onClose={onClose}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div className="ask-palette__panel">
        <Composer
          ref={composer}
          size="large"
          label="Ask Agnes"
          placeholder="Ask Agnes anything…"
          value={value}
          onChange={setValue}
          busy={sending}
          onSubmit={(text) => {
            setSending(true)
            onSubmit(text)
          }}
          footer={
            <div className="ask-palette__foot">
              <span className="ask-palette__keys">
                <kbd>↵</kbd> send <span aria-hidden>·</span> <kbd>⇧</kbd>
                <kbd>↵</kbd> new line <span aria-hidden>·</span> <kbd>Esc</kbd> close
              </span>
              <a className="ask-palette__full" href={fullChatHref}>
                Open full chat
              </a>
            </div>
          }
        />
      </div>
    </dialog>
  )
}
