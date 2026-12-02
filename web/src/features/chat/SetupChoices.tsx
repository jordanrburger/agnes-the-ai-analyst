import { Button } from '@keboola/design'
import { useEffect, useRef } from 'react'
import { choiceIndexOfKey, setupAnswer, type SetupChoice } from './setupAnswers'

const PAUSED_REASON = 'This conversation is read-only or paused.'

export function SetupChoices({
  choices,
  disabled,
  focus = true,
  onPick,
}: {
  choices: readonly SetupChoice[]
  disabled: boolean
  focus?: boolean
  onPick: (text: string) => void
}) {
  const group = useRef<HTMLDivElement>(null)
  const signature = choices.map((choice) => choice.key).join(',')
  useEffect(() => {
    if (focus && !disabled) group.current?.focus()
  }, [signature, disabled, focus])
  return (
    <div
      ref={group}
      tabIndex={-1}
      onKeyDown={(event) => {
        if (disabled || event.metaKey || event.ctrlKey || event.altKey) return
        const index = choiceIndexOfKey(event.key, choices.length)
        if (index === undefined) return
        event.preventDefault()
        onPick(setupAnswer(choices, index))
      }}
      role="group"
      aria-label="Answer with 1 to 4, or S to skip"
      className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:outline-none"
    >
      {choices.map((choice, index) => (
        <Button
          key={choice.key}
          type="button"
          size="small"
          variant={index === 0 ? 'primary' : 'secondary'}
          title={choice.label}
          aria-label={`${index + 1}: ${choice.label}`}
          aria-keyshortcuts={String(index + 1)}
          disabledReason={disabled ? PAUSED_REASON : undefined}
          onClick={() => onPick(setupAnswer(choices, index))}
        >
          {String(index + 1)}
        </Button>
      ))}
      <Button
        type="button"
        size="small"
        variant="secondary"
        aria-keyshortcuts="S"
        disabledReason={disabled ? PAUSED_REASON : undefined}
        onClick={() => onPick(setupAnswer(choices, null))}
      >
        S · Skip
      </Button>
    </div>
  )
}
