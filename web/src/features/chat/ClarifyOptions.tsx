import { Badge, Checkbox, Kbd, RadioGroup, type QuestionOption } from '@keboola/design'
import { useState, type RefObject } from 'react'
import { ChoiceTextField } from '../../patterns'
import { OWN_ANSWER_PLACEHOLDER } from './ClarifyOwnAnswer'

const OWN = '__own_answer__'

const OptionLabel = ({ option, digit }: { option: QuestionOption; digit: number }) => (
  <span className="tw:inline-flex tw:items-center tw:gap-2">
    <Kbd aria-hidden>{digit}</Kbd>
    {option.label}
    {option.badge && (
      <Badge variant="pill" color="green-inverse">
        {option.badge}
      </Badge>
    )}
  </span>
)

export interface OwnAnswer {
  inputRef: RefObject<HTMLInputElement | null>
  value: string
  onChange: (value: string) => void
  onConfirm: () => void
  onActivate: () => void
}

const OwnLabel = ({
  own,
  digit,
  disabled,
}: {
  own: OwnAnswer
  digit: number
  disabled: boolean
}) => (
  <span className="tw:flex tw:w-full tw:items-center tw:gap-2">
    <Kbd aria-hidden>{digit}</Kbd>
    <ChoiceTextField
      ref={own.inputRef}
      value={own.value}
      label="Something else"
      placeholder={OWN_ANSWER_PLACEHOLDER}
      disabled={disabled}
      testId="clarify-own-answer"
      onChange={own.onChange}
      onEnter={own.onConfirm}
    />
  </span>
)

export const ClarifyOptions = ({
  question,
  options,
  multi,
  chosen,
  disabled,
  own,
  onPick,
}: {
  question: string
  options: readonly QuestionOption[]
  multi: boolean
  chosen: readonly string[]
  disabled: boolean
  own: OwnAnswer
  onPick: (id: string) => void
}) => {
  const typed = own.value.trim() !== ''
  const ownDigit = options.length + 1
  const [ownPicked, setOwnPicked] = useState(false)
  const focusOwn = () => own.inputRef.current?.focus()
  const pickOwn = () => {
    setOwnPicked(true)
    own.onActivate()
    focusOwn()
  }
  return multi ? (
    <div role="group" aria-label={question} className="tw:flex tw:flex-col tw:gap-3">
      {options.map((option, index) => (
        <Checkbox
          key={option.id}
          variant="boxed"
          checked={chosen.includes(option.id)}
          onCheckedChange={() => onPick(option.id)}
          description={option.description}
          disabled={disabled}
        >
          <OptionLabel option={option} digit={index + 1} />
        </Checkbox>
      ))}
      <Checkbox
        variant="boxed"
        aria-label="Something else"
        checked={typed}
        onCheckedChange={(on) => (on === true ? focusOwn() : own.onChange(''))}
        disabled={disabled}
      >
        <OwnLabel own={own} digit={ownDigit} disabled={disabled} />
      </Checkbox>
    </div>
  ) : (
    <RadioGroup
      variant="radio-block"
      orientation="vertical"
      aria-label={question}
      value={typed ? OWN : (chosen[0] ?? (ownPicked ? OWN : ''))}
      onValueChange={(value: string) => (value === OWN ? pickOwn() : onPick(value))}
      disabled={disabled}
    >
      {options.map((option, index) => (
        <RadioGroup.Item key={option.id} value={option.id} description={option.description}>
          <OptionLabel option={option} digit={index + 1} />
        </RadioGroup.Item>
      ))}
      <RadioGroup.Item value={OWN} aria-label="Something else">
        <OwnLabel own={own} digit={ownDigit} disabled={disabled} />
      </RadioGroup.Item>
    </RadioGroup>
  )
}
