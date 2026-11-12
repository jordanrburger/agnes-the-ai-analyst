import { MessageBubble, PromptInput } from '@keboola/design'
import { Box } from '@keboola/design/icons'
import { useEffect, useRef } from 'react'
import { Note, StateView } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { BuilderCards } from './BuilderCards'
import { PreviewBusyRow } from './PreviewBusyRow'
import { PreviewNoteLine } from './PreviewNoteLine'
import type { PreviewController } from './usePreviewSession'

export interface PreviewPaneProps {
  controller: PreviewController
  brand: string
  emptyText: string
  placeholder: string
  greeting: string
  note: string
  stale: boolean
  locked: string | null
  focusKey?: number
}

export function PreviewPane({
  controller,
  brand,
  emptyText,
  placeholder,
  greeting,
  note,
  stale,
  locked,
  focusKey = 0,
}: PreviewPaneProps) {
  const { state, draft, setDraft, send, stop, answerQuestion, decideApproval } = controller
  const box = useRef<HTMLTextAreaElement | null>(null)
  const log = useRef<HTMLDivElement | null>(null)
  const busy = state.phase !== null
  const parked = !!state.question || !!state.approval
  const empty = !greeting.trim() && state.msgs.length === 0 && !busy && !state.error && !parked

  useEffect(() => {
    if (focusKey > 0 && !box.current?.disabled) box.current?.focus()
  }, [focusKey])
  useEffect(() => {
    const node = log.current
    if (node) node.scrollTop = node.scrollHeight
  }, [state, greeting])

  return (
    <section className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col" aria-label="Preview">
      <div
        ref={log}
        role="log"
        aria-live="polite"
        className="tw:min-h-0 tw:flex-1 tw:overflow-auto tw:p-4"
      >
        <div className="tw:flex tw:min-h-full tw:flex-col tw:gap-3">
          {locked || empty ? (
            <StateView state="empty" icon={<Box aria-hidden />} message={locked ?? emptyText} />
          ) : (
            <>
              {greeting.trim() && (
                <MessageBubble variant="assistant">
                  <ProseBlock source={greeting} />
                </MessageBubble>
              )}
              {state.msgs.map((message, index) => (
                <MessageBubble
                  key={index}
                  variant={message.role}
                  status={message.pending ? 'sending' : undefined}
                >
                  {message.role === 'user' ? message.text : <ProseBlock source={message.text} />}
                </MessageBubble>
              ))}
              {busy && <PreviewBusyRow state={state} parked={parked} />}
              <BuilderCards
                question={state.question}
                approval={state.approval}
                brand={brand}
                onAnswer={answerQuestion}
                onDecide={decideApproval}
              />
              {state.error && (
                <Note tone="warn" role="alert">
                  {state.error}
                </Note>
              )}
            </>
          )}
        </div>
      </div>
      <div className="tw:flex tw:flex-col tw:gap-2 tw:px-4 tw:pb-4">
        {!locked && <PreviewNoteLine controller={controller} note={note} stale={stale} />}
        <PromptInput
          textareaRef={box}
          value={locked ? '' : draft}
          onValueChange={setDraft}
          onSend={send}
          onAbort={stop}
          status={busy ? 'streaming' : 'ready'}
          disabled={!!locked}
          placeholder={locked ?? placeholder}
          aria-label={placeholder}
          minRows={1}
          maxRows={6}
        />
      </div>
    </section>
  )
}
