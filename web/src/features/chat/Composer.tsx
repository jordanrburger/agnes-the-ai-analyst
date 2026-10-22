import { PromptInput } from '@keboola/design'
import type { RefObject } from 'react'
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
  waitingOn: 'approval' | 'question' | null
  history: string[]
}

const placeholderFor = (
  readOnly: boolean,
  paused: boolean,
  waitingOn: ComposerProps['waitingOn'],
) => {
  if (readOnly) return 'This conversation is read-only'
  if (paused) return PAUSED_PLACEHOLDER
  if (waitingOn === 'question') return 'Pick an answer above…'
  if (waitingOn === 'approval') return 'Pick an option above…'
  return 'Ask a question…'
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
  waitingOn,
  history,
}: ComposerProps) => (
  <div
    className="tw:mx-auto tw:w-full tw:max-w-4xl tw:px-4 tw:pb-4"
    onFocus={onFocus}
    onKeyDownCapture={(event) => {
      if (event.key === 'Escape') onEscape()
    }}
  >
    <PromptInput
      value={value}
      onValueChange={onValueChange}
      onSend={(text) => {
        if (!text.trim() || paused) return
        onSend(text)
        onValueChange('')
      }}
      onAbort={onStop}
      textareaRef={textareaRef}
      status={streaming ? 'streaming' : 'ready'}
      busy={busy}
      disabled={readOnly || paused}
      blurOnEscape
      canSubmitEmpty={false}
      history={history}
      placeholder={placeholderFor(readOnly, paused, waitingOn)}
      aria-label="Message"
      autoFocus
    />
  </div>
)
