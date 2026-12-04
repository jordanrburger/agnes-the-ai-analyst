import { XIcon } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { useBrand } from '../brand'
import { ASK_CONTEXT_NOUN, type AskContext } from './askContext'
import { Composer, type ComposerHandle } from './Composer'
import './AskPalette.css'

export interface AskPaletteProps {
  open: boolean
  onClose: () => void
  onSubmit: (text: string) => void
  fullChatHref?: string
  context?: AskContext | null
  onClearContext?: () => void
  initialValue?: string
}

function ContextChip({ context, onClear }: { context: AskContext; onClear?: () => void }) {
  const noun = ASK_CONTEXT_NOUN[context.kind]
  return (
    <div className="ask-palette__context">
      <span className="ask-palette__context-chip" title={context.label}>
        <span className="ask-palette__context-kind">{`This ${noun}:`}</span>
        <span className="ask-palette__context-name">{context.label}</span>
        {onClear ? (
          <button
            type="button"
            className="ask-palette__context-clear"
            aria-label={`Ask without this ${noun}`}
            onClick={onClear}
          >
            <XIcon aria-hidden size={12} />
          </button>
        ) : null}
      </span>
    </div>
  )
}

export function AskPalette({
  open,
  onClose,
  onSubmit,
  fullChatHref = '/chat',
  context = null,
  onClearContext,
  initialValue,
}: AskPaletteProps) {
  const brand = useBrand()
  const dialog = useRef<HTMLDialogElement | null>(null)
  const composer = useRef<ComposerHandle | null>(null)
  const [value, setValue] = useState('')
  const [sending, setSending] = useState(false)

  useEffect(() => {
    const el = dialog.current
    if (!el) return
    if (open && !el.open) {
      setSending(false)
      if (initialValue) setValue(initialValue)
      el.showModal()
      composer.current?.focus()
    }
    if (!open && el.open) el.close()
  }, [open, initialValue])

  return (
    <dialog
      ref={dialog}
      className="ask-palette"
      aria-label={`Ask ${brand.full}`}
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
          label={`Ask ${brand.full}`}
          placeholder={`Ask ${brand.full} anything…`}
          value={value}
          onChange={setValue}
          busy={sending}
          above={context ? <ContextChip context={context} onClear={onClearContext} /> : undefined}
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
