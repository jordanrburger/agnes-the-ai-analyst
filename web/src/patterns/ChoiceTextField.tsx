import type { KeyboardEvent, Ref } from 'react'
import './ChoiceTextField.css'

export interface ChoiceTextFieldProps {
  ref?: Ref<HTMLInputElement>
  value: string
  label: string
  placeholder: string
  disabled?: boolean
  testId?: string
  onChange: (value: string) => void
  onEnter?: () => void
  onFocus?: () => void
}

export function ChoiceTextField({
  ref,
  value,
  label,
  placeholder,
  disabled = false,
  testId,
  onChange,
  onEnter,
  onFocus,
}: ChoiceTextFieldProps) {
  return (
    <input
      ref={ref}
      type="text"
      className="choice-text-field"
      value={value}
      aria-label={label}
      placeholder={placeholder}
      disabled={disabled}
      data-testid={testId}
      autoComplete="off"
      onFocus={onFocus}
      onChange={(event) => onChange(event.target.value)}
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
        if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
        event.preventDefault()
        onEnter?.()
      }}
    />
  )
}
