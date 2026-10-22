import { PromptInput } from '@keboola/design'
import { useEffect, useRef, type RefObject } from 'react'
import { PAUSED_PLACEHOLDER } from './errorCopy'

export interface ComposerProps {
  value: string
  onValueChange: (value: string) => void
  onSend: (text: string) => void
  onStop: () => void
  onFocus: () => void
  onEscape: () => void
  textareaRef: RefObject<HTMLTextAreaElement | null>
  streaming: boolean
  busy: boolean
  readOnly: boolean
  paused: boolean
  history: string[]
}

const placeholderFor = (readOnly: boolean, paused: boolean) => {
  if (readOnly) return 'This conversation is read-only'
  return paused ? PAUSED_PLACEHOLDER : 'Ask a question…'
}

export const Composer = ({
  value,
  onValueChange,
  onSend,
  onStop,
  onFocus,
  onEscape,
  textareaRef,
  streaming,
  busy,
  readOnly,
  paused,
  history,
}: ComposerProps) => {
  const focus = useRef(onFocus)
  useEffect(() => {
    focus.current = onFocus
  })
  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    const listener = () => focus.current()
    el.addEventListener('focus', listener)
    return () => el.removeEventListener('focus', listener)
  }, [textareaRef])
  return (
    <div className="tw:mx-auto tw:w-full tw:max-w-4xl tw:px-4 tw:pb-4">
      <PromptInput
        value={value}
        onValueChange={onValueChange}
        onSend={(text) => {
          if (!text.trim() || paused) return
          onSend(text)
          onValueChange('')
        }}
        onAbort={onStop}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onEscape()
        }}
        textareaRef={textareaRef}
        status={streaming ? 'streaming' : 'ready'}
        busy={busy}
        disabled={readOnly || paused}
        blurOnEscape
        canSubmitEmpty={false}
        history={history}
        placeholder={placeholderFor(readOnly, paused)}
        aria-label="Message"
        autoFocus
      />
    </div>
  )
}
