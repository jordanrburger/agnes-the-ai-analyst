import { PromptInput } from '@keboola/design'

export interface ComposerProps {
  value: string
  onValueChange: (value: string) => void
  onSend: (text: string) => void
  onStop: () => void
  streaming: boolean
  busy: boolean
  readOnly: boolean
  history: string[]
}

export const Composer = ({
  value,
  onValueChange,
  onSend,
  onStop,
  streaming,
  busy,
  readOnly,
  history,
}: ComposerProps) => (
  <div className="tw:mx-auto tw:w-full tw:max-w-4xl tw:px-4 tw:pb-4">
    <PromptInput
      value={value}
      onValueChange={onValueChange}
      onSend={(text) => {
        if (!text.trim()) return
        onSend(text)
        onValueChange('')
      }}
      onAbort={onStop}
      status={streaming ? 'streaming' : 'ready'}
      busy={busy}
      disabled={readOnly}
      blurOnEscape
      canSubmitEmpty={false}
      history={history}
      placeholder={readOnly ? 'This conversation is read-only' : 'Ask a question…'}
      aria-label="Message"
      autoFocus
    />
  </div>
)
