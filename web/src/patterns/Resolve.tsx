import { Button, Textarea } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import './Resolve.css'

export const RESOLVE_LEAVE_MS = 260

export interface ResolveRowProps {
  leaving?: boolean
  children: ReactNode
}

export function ResolveRow({ leaving = false, children }: ResolveRowProps) {
  return (
    <div
      className="resolve-row"
      data-leaving={leaving || undefined}
      aria-hidden={leaving || undefined}
    >
      <div className="resolve-row__inner">{children}</div>
    </div>
  )
}

export interface InlineAnswerProps {
  label: string
  placeholder?: string
  sendLabel?: string
  busy?: boolean
  onSend: (text: string) => void
  onCancel: () => void
}

export function InlineAnswer({
  label,
  placeholder = 'Type your answer…',
  sendLabel = 'Send',
  busy = false,
  onSend,
  onCancel,
}: InlineAnswerProps) {
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => box.current?.focus(), [])
  const ready = text.trim().length > 0 && !busy
  const send = () => {
    if (ready) onSend(text.trim())
  }
  return (
    <form
      className="inline-answer"
      onSubmit={(event) => {
        event.preventDefault()
        send()
      }}
    >
      <Textarea
        ref={box}
        aria-label={label}
        placeholder={placeholder}
        value={text}
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            event.stopPropagation()
            onCancel()
          }
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault()
            send()
          }
        }}
      />
      <div className="inline-answer__actions">
        <Button type="button" variant="invisible" size="small" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" size="small" disabled={!ready}>
          {busy ? 'Sending…' : sendLabel}
        </Button>
      </div>
    </form>
  )
}
