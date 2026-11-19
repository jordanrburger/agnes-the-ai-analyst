import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChatStarterChips } from '../../patterns'
import { Composer, type ComposerHandle } from '../../patterns/Composer'
import { isBusy, type AskThread } from './useAskThread'

export function AskComposer({
  thread,
  onAsk,
  label,
  ideas = [],
  above,
  footer,
  disabled = false,
  focusKey = 0,
}: {
  thread: AskThread
  onAsk: (question: string) => boolean | void | Promise<boolean>
  label: string
  ideas?: readonly string[]
  above?: ReactNode
  footer?: ReactNode
  disabled?: boolean
  focusKey?: number
}) {
  const [draft, setDraft] = useState('')
  const box = useRef<ComposerHandle | null>(null)
  useEffect(() => {
    if (focusKey > 0) box.current?.focus()
  }, [focusKey])
  const busy = isBusy(thread.answer)
  const send = (question: string) => {
    const text = question.trim()
    if (!text || disabled || busy) return
    const result = onAsk(text)
    if (result instanceof Promise)
      void result.then((sent) => {
        if (sent) setDraft((now) => (now.trim() === text ? '' : now))
      })
    else if (result !== false) setDraft('')
  }
  return (
    <div className="ask-composer">
      {!thread.answer && !thread.resuming && !disabled && ideas.length > 0 && (
        <ChatStarterChips items={ideas.map((idea) => ({ id: idea, label: idea }))} onPick={send} />
      )}
      <Composer
        ref={box}
        label={label}
        placeholder={label}
        value={draft}
        onChange={setDraft}
        onSubmit={send}
        busy={busy}
        onStop={thread.stop}
        disabled={disabled}
        above={above}
        footer={footer}
        maxRows={4}
      />
    </div>
  )
}
