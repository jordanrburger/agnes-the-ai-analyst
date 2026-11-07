import { Question, type QuestionAnswers, type QuestionStep } from '@keboola/design'
import { useRef, useState, type KeyboardEvent } from 'react'
import { KeyHints } from '../../patterns'
import { cardArmed, focusCard } from './quickFocus'
import { quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

type Selections = QuestionAnswers['selections']
type Typed = QuestionAnswers['customAnswers']

const toggled = (ids: readonly string[], id: string, multi: boolean) =>
  !multi ? [id] : ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id]

export const QuickQuestionBlock = ({
  steps,
  sending,
  onSubmit,
  onSkipAll,
}: {
  steps: readonly [QuestionStep, ...QuestionStep[]]
  sending: boolean
  onSubmit: (answers: QuestionAnswers) => void
  onSkipAll: () => void
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [current, setCurrent] = useState(1)
  const [selections, setSelections] = useState<Selections>({})
  const [typed, setTyped] = useState<Typed>({})
  useQuickCardFocus(ref, current)
  const step = steps[current - 1] ?? steps[0]
  const last = current >= steps.length
  const chosen = selections[current] ?? []
  const own = typed[current] ?? ''
  const answered = chosen.length > 0 || own.trim() !== ''

  const advance = (next: Selections = selections) => {
    if (last) onSubmit({ selections: next, customAnswers: typed })
    else setCurrent(current + 1)
  }
  const select = (ids: readonly string[]) => {
    const next = { ...selections, [current]: ids }
    setSelections(next)
    if (!step.multiSelect && ids.length > 0) advance(next)
  }
  const pick = (id: string) => {
    setSelections({ ...selections, [current]: toggled(chosen, id, step.multiSelect === true) })
    if (!step.multiSelect) setTyped({ ...typed, [current]: '' })
  }

  const onKeyDownCapture = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    if (key === null || sending) return
    const card = event.currentTarget
    if (key.kind === 'escape') {
      event.preventDefault()
      event.stopPropagation()
      if (key.fromField) focusCard(card, false)
      else onSkipAll()
      return
    }
    if (!cardArmed(card)) {
      event.preventDefault()
      event.stopPropagation()
      return
    }
    if (key.kind === 'digit') {
      const option = step.options[key.digit - 1]
      if (!option) return
      event.preventDefault()
      event.stopPropagation()
      pick(option.id)
      return
    }
    if (event.target !== card.querySelector('[data-testid="question-root"]') || !answered) return
    event.preventDefault()
    event.stopPropagation()
    advance()
  }

  return (
    <div
      ref={ref}
      data-quick-card=""
      aria-keyshortcuts="1 2 3 4 5 6 7 8 9 Enter Escape"
      onKeyDownCapture={onKeyDownCapture}
      className="tw:flex tw:flex-col tw:gap-1"
    >
      <Question
        key={current}
        question={step.question}
        header={step.header}
        options={step.options}
        multiSelect={step.multiSelect}
        showCustomAnswer={step.showCustomAnswer}
        customAnswerPlaceholder={step.customAnswerPlaceholder}
        selectedOptionIds={chosen}
        onSelectionChange={select}
        customAnswer={own}
        onCustomAnswerChange={(value) => setTyped({ ...typed, [current]: value })}
        onCustomAnswerConfirm={() => {
          if (answered) advance()
        }}
        currentStep={current}
        totalSteps={steps.length}
        showSkip={!last}
        onSkip={() => setCurrent(Math.min(current + 1, steps.length))}
        onPrevious={() => setCurrent(Math.max(current - 1, 1))}
        onNext={() => advance()}
        onClose={onSkipAll}
        isSubmitting={sending}
      />
      <KeyHints
        hints={[
          { keys: ['↵'], label: last ? 'send' : 'next' },
          { keys: ['Esc'], label: 'skip, you choose' },
        ]}
      />
    </div>
  )
}
