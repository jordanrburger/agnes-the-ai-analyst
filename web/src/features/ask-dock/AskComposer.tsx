import { PromptInput } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChatStarterChips, useLookNext } from '../../patterns'
import { composerShellClass } from '../../patterns/Composer'
import { AiBeam } from '../../patterns/motion'
import { useToastClearance } from '../../patterns/toast'
import { isBusy, type AskThread } from './useAskThread'

export function AskComposer({
  thread,
  onAsk,
  label,
  ideas = [],
  above,
  context,
  footer,
  disabled = false,
  focusKey = 0,
  queue = false,
}: {
  thread: AskThread
  onAsk: (question: string) => boolean | void | Promise<boolean>
  label: string
  ideas?: readonly string[]
  above?: ReactNode
  context?: ReactNode
  footer?: ReactNode
  disabled?: boolean
  focusKey?: number
  queue?: boolean
}) {
  const next = useLookNext()
  const [draft, setDraft] = useState('')
  const [focused, setFocused] = useState(false)
  const input = useRef<HTMLTextAreaElement | null>(null)
  const shell = useRef<HTMLDivElement | null>(null)
  useToastClearance(shell)
  useEffect(() => {
    if (focusKey > 0) input.current?.focus()
  }, [focusKey])
  const busy = isBusy(thread.answer)
  const send = (question: string) => {
    const text = question.trim()
    if (!text || disabled || (busy && !queue)) return
    const result = onAsk(text)
    if (result instanceof Promise)
      void result.then((sent) => {
        if (sent) setDraft((now) => (now.trim() === text ? '' : now))
      })
    else if (result !== false) setDraft('')
  }
  return (
    <div className="ask-composer" ref={shell}>
      {!thread.answer && !thread.resuming && !disabled && ideas.length > 0 && (
        <ChatStarterChips items={ideas.map((idea) => ({ id: idea, label: idea }))} onPick={send} />
      )}
      {above}
      <AiBeam active={busy} ready={!busy && (focused || draft.length > 0)} radius={26}>
        <PromptInput
          sendIcon={next ? 'arrow-up' : undefined}
          value={draft}
          onValueChange={setDraft}
          onSend={send}
          onAbort={thread.stop}
          variant="inline"
          shellClassName={composerShellClass}
          onFocusChange={setFocused}
          textareaRef={input}
          status={busy ? 'streaming' : 'ready'}
          allowSendWhileBusy={queue}
          disabled={disabled}
          blurOnEscape
          maxRows={4}
          attachments={context}
          placeholder={label}
          aria-label={label}
        />
      </AiBeam>
      {footer}
    </div>
  )
}
