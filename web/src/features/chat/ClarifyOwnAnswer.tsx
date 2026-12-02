import { Kbd, TextInput } from '@keboola/design'
import type { KeyboardEvent, RefObject } from 'react'

export const OWN_ANSWER_PLACEHOLDER = 'Something else… (or just start typing)'

export const ClarifyOwnAnswer = ({
  inputRef,
  digit,
  value,
  disabled,
  onChange,
  onConfirm,
  placeholder = OWN_ANSWER_PLACEHOLDER,
  testId = 'clarify-own-answer',
}: {
  inputRef: RefObject<HTMLInputElement | null>
  digit: number
  value: string
  disabled: boolean
  onChange: (value: string) => void
  onConfirm: () => void
  placeholder?: string
  testId?: string
}) => (
  <div className="tw:flex tw:items-center tw:gap-3">
    <Kbd aria-hidden>{digit}</Kbd>
    <div className="tw:flex-1">
      <TextInput
        ref={inputRef}
        value={value}
        onValueChange={onChange}
        placeholder={placeholder}
        aria-label="Something else"
        disabled={disabled}
        testId={testId}
        onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
          if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
          event.preventDefault()
          onConfirm()
        }}
      />
    </div>
  </div>
)
